"""Camada de dados do dashboard: todas as leituras do app passam por aqui (spec.md §8, issue #24).

Regras:
- Lê só ``gold`` e ``ops`` (e o catálogo ``pg_proc`` para a faixa padrão do ranking). Nunca
  ``bronze``/``silver``: a role ``radar_app`` nem tem acesso (spec.md §13.2).
- Conexão por ``config.ler_db_url_app()`` (``SUPABASE_DB_URL_APP``), em transação ``READ ONLY``.
- Toda consulta é parametrizada (``%(nome)s``); nenhum valor vindo da tela entra no texto do SQL.
- Toda função pública tem ``st.cache_data(ttl=3600)``: a gold muda no máximo uma vez por dia.
- A regra do ranking fica em ``gold.fn_ranking`` e os pesos em ``gold.pesos_ranking``
  (AGENTS.md regra 8): o app só lê o resultado.
- Colunas ``numeric`` chegam como ``float`` (para pandas e plotly); valor ausente chega como
  ``None``/``NaN``, nunca como zero.

As páginas (#25–#31) usam estas funções e não escrevem SQL próprio.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass

import pandas as pd
import psycopg
import streamlit as st
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool

from src import config, db
from src.app.mapa import orientar_geometria_d3

log = logging.getLogger(__name__)

TTL_CACHE_SEGUNDOS = 3600
TIMEOUT_CONEXAO_SEGUNDOS = 10
MAXIMO_CONEXOES = 4  # o app é de poucos acessos, e o pipeline usa o mesmo banco
SEGUNDOS_CONEXAO_PARADA = 300
LIMITE_EXECUCOES_PADRAO = 20
VERTICAL_PADRAO = "academia"

# recorte_tipo/recorte de gold.ranking_expansao (spec.md §3.4)
RECORTE_BRASIL = ("brasil", "BR")


@dataclass(frozen=True)
class Termometro:
    """``sinais``: as 3 linhas de ``gold.termometro_sinal`` (selic, ipca_12m, dolar, nessa ordem).
    ``veredito``: a linha de ``gold.termometro_veredito`` como dict, ou ``None`` se a gold está vazia."""

    sinais: pd.DataFrame
    veredito: dict | None


# --- Conexão e execução -------------------------------------------------------------------


def configurar_conexao(conn: psycopg.Connection) -> None:
    """Toda conexão do dashboard: transações READ ONLY e ``numeric`` → ``float``."""
    conn.read_only = True
    conn.adapters.register_loader("numeric", FloatLoader)


@st.cache_resource(show_spinner=False)
def abrir_pool() -> ConnectionPool:
    """Conexões com ``SUPABASE_DB_URL_APP``, reusadas por todas as sessões (issue #150).

    Cada conexão nova custa o handshake TLS com o pooler do Supabase; com o cache frio, a Início faz 8
    consultas. O pool nasce vazio, abre conforme a necessidade e fecha o que fica parado, para não prender
    vagas do plano gratuito. ``check`` testa a conexão antes de entregá-la: a que caiu é trocada por uma
    nova sem erro na tela.
    """
    return ConnectionPool(
        config.ler_db_url_app(),
        kwargs={"connect_timeout": TIMEOUT_CONEXAO_SEGUNDOS},
        configure=configurar_conexao,
        check=ConnectionPool.check_connection,
        min_size=0,
        max_size=MAXIMO_CONEXOES,
        max_idle=SEGUNDOS_CONEXAO_PARADA,
        timeout=TIMEOUT_CONEXAO_SEGUNDOS,
        open=True,
        name="app",
    )


def executar_consulta(sql: str, params: Mapping[str, object] | None = None) -> pd.DataFrame:
    """Roda uma consulta parametrizada e devolve um DataFrame (vazio, com as colunas, se não há linhas)."""
    with abrir_pool().connection() as conn:
        cur = conn.execute(sql, params)
        colunas = [c.name for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=colunas)


def montar_registro(df: pd.DataFrame) -> dict | None:
    """Primeira linha do DataFrame como dict (``NaN`` vira ``None``), ou ``None`` se vazio."""
    if df.empty:
        return None
    linha = df.iloc[0].to_dict()
    return {chave: (None if _ausente(valor) else valor) for chave, valor in linha.items()}


def _ausente(valor) -> bool:
    try:
        return bool(pd.isna(valor))
    except (TypeError, ValueError):  # listas, dicts: não são escalares
        return False


def definir_recorte(uf: str | None, regiao: str | None) -> tuple[str, str]:
    """``(recorte_tipo, recorte)`` de ``gold.ranking_expansao`` para o filtro da tela.

    UF ganha da região (a lista de UFs já vem restrita à região); sem os dois, Brasil.
    """
    if uf:
        return ("uf", uf)
    if regiao:
        return ("regiao", regiao)
    return RECORTE_BRASIL


# --- Ranking ------------------------------------------------------------------------------

# As mesmas colunas nos dois caminhos (tabela materializada ou fn_ranking), com os valores
# brutos, o ano e a fonte de cada indicador para a tela explicar a nota (R7). Se mudar uma, mude a outra
# (o teste test_ranking_e_fn_ranking_tem_as_mesmas_colunas confere).
SQL_RANKING = """
SELECT
    r.posicao, r.municipio_id, r.nome, r.uf_sigla, r.regiao_sigla, r.score,
    r.pctl_populacao, r.pctl_pib_pc, r.pctl_cresc_pop, r.pctl_dinamismo,
    r.contrib_populacao, r.contrib_pib_pc, r.contrib_cresc_pop, r.contrib_dinamismo,
    i.populacao, i.ano_populacao, i.cagr_pop_pct, i.janela_pop,
    i.pib_per_capita, i.ano_pib, i.cresc_real_pib_pc_pct, i.janela_pib,
    i.fonte_populacao, i.fonte_pib
FROM gold.ranking_expansao AS r
JOIN gold.indicadores_municipio AS i ON i.municipio_id = r.municipio_id
WHERE r.recorte_tipo = %(recorte_tipo)s
  AND r.recorte = %(recorte)s
ORDER BY r.posicao
"""

SQL_FN_RANKING = """
SELECT
    r.posicao, r.municipio_id, r.nome, r.uf_sigla, r.regiao_sigla, r.score,
    r.pctl_populacao, r.pctl_pib_pc, r.pctl_cresc_pop, r.pctl_dinamismo,
    r.contrib_populacao, r.contrib_pib_pc, r.contrib_cresc_pop, r.contrib_dinamismo,
    i.populacao, i.ano_populacao, i.cagr_pop_pct, i.janela_pop,
    i.pib_per_capita, i.ano_pib, i.cresc_real_pib_pc_pct, i.janela_pib,
    i.fonte_populacao, i.fonte_pib
FROM gold.fn_ranking(
         p_uf      => %(uf)s::text,
         p_regiao  => %(regiao)s::text,
         p_pop_min => %(pop_min)s::int,
         p_pop_max => %(pop_max)s::int,
         p_pesos   => %(pesos)s::jsonb
     ) AS r
JOIN gold.indicadores_municipio AS i ON i.municipio_id = r.municipio_id
ORDER BY r.posicao
"""

# DEFAULTs de gold.fn_ranking: 'NULL::text, NULL::text, <pop_min>, <pop_max>, ''academia''::text, NULL::jsonb'.
# Mesma leitura da checagem ranking_recortes_elegiveis (gold_01_bloqueantes.sql): a faixa padrão
# existe num lugar só, a assinatura da função.
SQL_FAIXA_PADRAO = """
SELECT split_part(d, ', ', 3)::int AS pop_min,
       split_part(d, ', ', 4)::int AS pop_max
FROM (SELECT pg_get_expr(proargdefaults, 0) AS d
      FROM pg_proc
      WHERE oid = 'gold.fn_ranking(text, text, int, int, text, jsonb)'::regprocedure) AS f
"""

SQL_SEM_DADOS = """
SELECT municipio_id, nome, uf_sigla, regiao_sigla, populacao, ano_populacao, motivo_exclusao
FROM gold.indicadores_municipio
WHERE dados_suficientes IS NOT TRUE
  AND (%(uf)s::text IS NULL OR uf_sigla = %(uf)s::text)
  AND (%(regiao)s::text IS NULL OR regiao_sigla = %(regiao)s::text)
  AND (populacao IS NULL OR populacao BETWEEN %(pop_min)s::int AND %(pop_max)s::int)
ORDER BY populacao DESC NULLS LAST, nome, municipio_id
"""

SQL_PESOS = """
SELECT criterio, peso
FROM gold.pesos_ranking
WHERE vertical = %(vertical)s
ORDER BY peso DESC, criterio
"""

SQL_POSICOES_MUNICIPIO = """
SELECT r.recorte_tipo, r.recorte, r.posicao, r.score,
       (SELECT count(*) FROM gold.ranking_expansao AS t
        WHERE t.recorte_tipo = r.recorte_tipo AND t.recorte = r.recorte) AS total_recorte
FROM gold.ranking_expansao AS r
WHERE r.municipio_id = %(municipio_id)s
ORDER BY array_position(ARRAY['uf', 'regiao', 'brasil'], r.recorte_tipo)
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_faixa_padrao() -> tuple[int, int]:
    """``(pop_min, pop_max)`` padrão do ranking, lidos dos DEFAULTs de ``gold.fn_ranking``."""
    df = executar_consulta(SQL_FAIXA_PADRAO)
    return int(df.at[0, "pop_min"]), int(df.at[0, "pop_max"])


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_ranking(recorte_tipo: str, recorte: str) -> pd.DataFrame:
    """Ranking materializado (faixa padrão) de um recorte, em ordem de posição.

    ``recorte_tipo``/``recorte``: ``("brasil", "BR")``, ``("regiao", "SE")`` ou ``("uf", "MG")``
    (use ``definir_recorte``). Recorte sem elegíveis devolve DataFrame vazio.
    """
    return executar_consulta(SQL_RANKING, {"recorte_tipo": recorte_tipo, "recorte": recorte})


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def calcular_ranking(
    uf: str | None = None,
    regiao: str | None = None,
    pop_min: int | None = None,
    pop_max: int | None = None,
    pesos: Mapping[str, float] | None = None,
) -> pd.DataFrame:
    """Ranking do filtro da tela (spec.md §8): mesmas colunas de ``ler_ranking``.

    Faixa padrão (ou ``None``) → lê ``gold.ranking_expansao`` (já calculado). Outra faixa →
    chama ``gold.fn_ranking``. Os dois caminhos usam a mesma regra (a função).

    ``pesos`` (``{criterio: peso 0–1}``, R11): pesos personalizados → sempre ``gold.fn_ranking`` com
    ``p_pesos``, mesmo na faixa padrão (a tabela materializada só vale para os pesos da tabela). O JSON
    segue como parâmetro; a função valida (4 critérios, 0–1, soma 1) e lança erro se inválido.
    ``None`` → comportamento padrão. O cache faz o hash do conteúdo do dict.
    """
    padrao_min, padrao_max = ler_faixa_padrao()
    pop_min = padrao_min if pop_min is None else int(pop_min)
    pop_max = padrao_max if pop_max is None else int(pop_max)
    if pesos is None and (pop_min, pop_max) == (padrao_min, padrao_max):
        return ler_ranking(*definir_recorte(uf, regiao))
    pesos_json = None if pesos is None else json.dumps({c: float(p) for c, p in pesos.items()}, sort_keys=True)
    return executar_consulta(
        SQL_FN_RANKING,
        {"uf": uf, "regiao": regiao, "pop_min": pop_min, "pop_max": pop_max, "pesos": pesos_json},
    )


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_sem_dados(
    uf: str | None = None,
    regiao: str | None = None,
    pop_min: int | None = None,
    pop_max: int | None = None,
) -> pd.DataFrame:
    """Lista "sem dados suficientes" do filtro (PRD §7.1, casos de borda), com ``motivo_exclusao``.

    Municípios do recorte com ``dados_suficientes`` falso ou nulo e população na faixa. Quem não
    tem população entra sempre: sem o número não dá para dizer que está fora da faixa.
    """
    padrao_min, padrao_max = ler_faixa_padrao()
    params = {
        "uf": uf,
        "regiao": regiao,
        "pop_min": padrao_min if pop_min is None else int(pop_min),
        "pop_max": padrao_max if pop_max is None else int(pop_max),
    }
    return executar_consulta(SQL_SEM_DADOS, params)


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_pesos(vertical: str = VERTICAL_PADRAO) -> pd.DataFrame:
    """``criterio``, ``peso`` (0–1) de ``gold.pesos_ranking``, do maior para o menor peso.

    Os textos de cada critério estão em ``src/criterios.py``; os números vêm só daqui.
    """
    return executar_consulta(SQL_PESOS, {"vertical": vertical})


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_posicoes_municipio(municipio_id: str) -> pd.DataFrame:
    """Posição e score do município em cada recorte do ranking materializado (UF, região, Brasil).

    Sem linhas: o município não é elegível na faixa padrão (ver ``motivo_exclusao``).
    """
    return executar_consulta(SQL_POSICOES_MUNICIPIO, {"municipio_id": municipio_id})


# --- Indicadores municipais ---------------------------------------------------------------

SQL_RECORTES = """
SELECT regiao_sigla, regiao_nome, uf_sigla
FROM gold.indicadores_municipio
WHERE uf_sigla IS NOT NULL AND regiao_sigla IS NOT NULL
GROUP BY regiao_sigla, regiao_nome, uf_sigla
ORDER BY min(left(municipio_id, 1)), uf_sigla
"""

SQL_INDICADORES = """
SELECT municipio_id, nome, uf_sigla, regiao_sigla, regiao_nome,
       populacao, ano_populacao, cagr_pop_pct, janela_pop,
       pib_mil_reais, pib_per_capita, ano_pib, cresc_real_pib_pc_pct, janela_pib,
       pib_pc_uf, acima_media_uf, pib_pc_alto, dados_suficientes, motivo_exclusao,
       fonte_populacao, fonte_pib, atualizado_em
FROM gold.indicadores_municipio
WHERE (%(uf)s::text IS NULL OR uf_sigla = %(uf)s::text)
  AND (%(regiao)s::text IS NULL OR regiao_sigla = %(regiao)s::text)
  AND (%(pop_min)s::int IS NULL OR populacao >= %(pop_min)s::int)
  AND (%(pop_max)s::int IS NULL OR populacao <= %(pop_max)s::int)
ORDER BY populacao DESC NULLS LAST, nome, municipio_id
"""

SQL_REGIAO_PIB_ALTO = """
SELECT regiao_nome, municipios, municipios_pib_pc_alto, pct_pib_pc_alto
FROM gold.vw_regiao_pib_alto
ORDER BY pct_pib_pc_alto DESC NULLS LAST, regiao_nome
"""

# Menor PIB per capita marcado como alto: o corte efetivo do P75 nacional (a regra fica na gold).
SQL_CORTE_PIB_PC_ALTO = """
SELECT min(pib_per_capita) FILTER (WHERE pib_pc_alto) AS corte_pib_per_capita,
       max(ano_pib) AS ano_pib,
       max(fonte_pib) AS fonte_pib
FROM gold.indicadores_municipio
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_recortes() -> pd.DataFrame:
    """Regiões e UFs para os filtros: ``regiao_sigla``, ``regiao_nome``, ``uf_sigla``.

    Vem da gold (o app não lê as dimensões da camada silver). Regiões na ordem do IBGE (N, NE, SE, S, CO),
    UFs em ordem alfabética dentro de cada região.
    """
    return executar_consulta(SQL_RECORTES)


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_indicadores(
    uf: str | None = None,
    regiao: str | None = None,
    pop_min: int | None = None,
    pop_max: int | None = None,
) -> pd.DataFrame:
    """``gold.indicadores_municipio`` do recorte, da maior para a menor população.

    ``pop_min``/``pop_max`` ``None`` = sem limite. Com limite, município sem população fica de fora
    (para vê-lo, use ``ler_sem_dados`` ou chame sem faixa).
    """
    params = {
        "uf": uf,
        "regiao": regiao,
        "pop_min": None if pop_min is None else int(pop_min),
        "pop_max": None if pop_max is None else int(pop_max),
    }
    return executar_consulta(SQL_INDICADORES, params)


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_regiao_pib_alto() -> pd.DataFrame:
    """M5: ``gold.vw_regiao_pib_alto``, da maior para a menor % de municípios com PIB pc alto."""
    return executar_consulta(SQL_REGIAO_PIB_ALTO)


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_corte_pib_pc_alto() -> dict | None:
    """``corte_pib_per_capita`` (R$, menor valor marcado como alto), ``ano_pib`` e ``fonte_pib``."""
    return montar_registro(executar_consulta(SQL_CORTE_PIB_PC_ALTO))


# --- Cenário macro ------------------------------------------------------------------------

SQL_CONTEXTO_MACRO = """
SELECT mes, selic_meta, dolar_fim_mes, dolar_media, ipca_mensal, ipca_12m
FROM gold.contexto_macro
WHERE %(meses)s::int IS NULL
   OR mes > (SELECT max(mes) FROM gold.contexto_macro) - make_interval(months => %(meses)s::int)
ORDER BY mes
"""

SQL_TERMOMETRO_SINAIS = """
SELECT indicador, data_referencia, valor_atual, data_base, valor_base, variacao,
       unidade_variacao, sinal, regra
FROM gold.termometro_sinal
ORDER BY array_position(ARRAY['selic', 'ipca_12m', 'dolar'], indicador), indicador
"""

SQL_TERMOMETRO_VEREDITO = """
SELECT data_referencia, favoraveis, desfavoraveis, veredito, calculado_em
FROM gold.termometro_veredito
ORDER BY data_referencia DESC
LIMIT 1
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_contexto_macro(meses: int | None = 24) -> pd.DataFrame:
    """Últimos ``meses`` meses de ``gold.contexto_macro`` (contando o mais recente), em ordem de mês.

    ``meses=None`` devolve todo o histórico. Mês sem valor numa coluna vem nulo (ex.: IPCA do mês
    corrente antes da divulgação), nunca zero.
    """
    return executar_consulta(SQL_CONTEXTO_MACRO, {"meses": None if meses is None else int(meses)})


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_termometro() -> Termometro:
    """Os 3 sinais e o veredito do termômetro (spec.md §5.6). Sinal sem dado vem com ``sinal`` nulo."""
    sinais = executar_consulta(SQL_TERMOMETRO_SINAIS)
    veredito = montar_registro(executar_consulta(SQL_TERMOMETRO_VEREDITO))
    return Termometro(sinais=sinais, veredito=veredito)


# --- Operação (ops) -----------------------------------------------------------------------

# Execução ``rodando`` além de db.MINUTOS_EXECUCAO_TRAVADA morreu no meio (issue #84, spec.md §11). A idade é
# medida aqui, na consulta, e não na tela: com o cache de 1 h, a tela poderia julgar travada uma execução
# que já terminou.
# O modo sem_coleta (issue #142) fica fora: ele refaz as contas, mas não traz dado novo das fontes.
SQL_FRESCOR = """
SELECT (SELECT max(finalizado_em) FROM ops.execucao
        WHERE status = 'sucesso' AND modo <> 'sem_coleta') AS ultimo_sucesso_em,
       u.status AS ultima_status,
       u.iniciado_em AS ultima_iniciado_em,
       u.finalizado_em AS ultima_finalizado_em
FROM (SELECT 1) AS um
LEFT JOIN LATERAL (
    SELECT CASE status WHEN 'rodando' THEN 'falha' ELSE status END AS status, iniciado_em, finalizado_em
    FROM ops.execucao
    WHERE (status <> 'rodando' OR iniciado_em < now() - make_interval(mins => %(minutos_travada)s::int))
      AND modo <> 'sem_coleta'
    ORDER BY iniciado_em DESC
    LIMIT 1
) AS u ON true
"""

SQL_EXECUCOES = """
SELECT execucao_id, iniciado_em, finalizado_em,
       extract(epoch FROM finalizado_em - iniciado_em)::float AS duracao_s,
       gatilho, escopo, modo, erro,
       CASE WHEN status = 'rodando' AND iniciado_em < now() - make_interval(mins => %(minutos_travada)s::int)
            THEN 'travada' ELSE status END AS status
FROM ops.execucao
ORDER BY iniciado_em DESC
LIMIT %(limite)s::int
"""

SQL_ETAPAS = """
SELECT id, camada, tabela, status, linhas_inseridas, linhas_atualizadas, linhas_descartadas,
       nulos, duracao_ms, detalhe, registrado_em
FROM ops.execucao_etapa
WHERE execucao_id = %(execucao_id)s::uuid
ORDER BY array_position(ARRAY['bronze', 'silver', 'gold'], camada), registrado_em, id
"""

SQL_CHECAGENS = """
SELECT id, camada, checagem, bloqueante, passou, detalhe, registrado_em
FROM ops.checagem_qualidade
WHERE execucao_id = %(execucao_id)s::uuid
ORDER BY passou, bloqueante DESC, array_position(ARRAY['bronze', 'silver', 'gold'], camada), checagem, id
"""

SQL_TAMANHO_BANCO = "SELECT pg_database_size(current_database()) AS bytes"


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_frescor() -> dict:
    """Base do banner de frescor (PRD R9; spec.md §8, §11).

    ``ultimo_sucesso_em``: ``max(finalizado_em)`` das execuções ``sucesso`` (a data dos dados
    exibidos). ``ultima_status``/``ultima_iniciado_em``/``ultima_finalizado_em``: a execução mais
    recente que já terminou (``rodando`` é ignorada; a travada conta como ``falha``). Tudo ``None`` se ``ops.execucao`` está vazia.
    """
    return montar_registro(executar_consulta(SQL_FRESCOR, {"minutos_travada": db.MINUTOS_EXECUCAO_TRAVADA})) or {
        "ultimo_sucesso_em": None,
        "ultima_status": None,
        "ultima_iniciado_em": None,
        "ultima_finalizado_em": None,
    }


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_execucoes(limite: int = LIMITE_EXECUCOES_PADRAO) -> pd.DataFrame:
    """Últimas ``limite`` execuções de ``ops.execucao``, da mais recente para a mais antiga.

    ``status`` é o de ``ops.execucao``, mais ``travada`` (``rodando`` que morreu no meio).
    """
    parametros = {"limite": int(limite), "minutos_travada": db.MINUTOS_EXECUCAO_TRAVADA}
    return executar_consulta(SQL_EXECUCOES, parametros)


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_etapas(execucao_id: str) -> pd.DataFrame:
    """Etapas (``ops.execucao_etapa``) de uma execução: linhas, nulos e falhas por camada e tabela."""
    return executar_consulta(SQL_ETAPAS, {"execucao_id": str(execucao_id)})


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_checagens(execucao_id: str) -> pd.DataFrame:
    """Checagens (``ops.checagem_qualidade``) de uma execução: reprovadas e bloqueantes primeiro."""
    return executar_consulta(SQL_CHECAGENS, {"execucao_id": str(execucao_id)})


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_tamanho_banco() -> int:
    """Tamanho do banco em bytes (``pg_database_size``), para comparar com o limite do Supabase free."""
    return int(executar_consulta(SQL_TAMANHO_BANCO).at[0, "bytes"])


# --- Fonte dos indicadores macro (issue #65) -----------------------------------------------

SQL_FONTES_MACRO = """
SELECT indicador, fonte, codigo, rotulo
FROM gold.vw_fonte_indicador_macro
ORDER BY indicador
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_fontes_macro() -> dict[str, str]:
    """``{indicador: rotulo}`` de ``gold.vw_fonte_indicador_macro`` (ex.: ``{"selic_meta": "BCB/SGS 432"}``).

    Chaves = nomes do catálogo de indicadores (``selic_meta``, ``dolar``, ``ipca_mensal``, ``ipca_12m``).
    Os códigos vêm do banco; o app não guarda código de série. View vazia → dict vazio.
    """
    df = executar_consulta(SQL_FONTES_MACRO)
    if df.empty:
        return {}
    return dict(zip(df["indicador"], df["rotulo"]))


# --- Ficha do município: séries e percentis (issue #39) --------------------------------------

SQL_SERIE_MUNICIPIO = """
SELECT ano, populacao, origem_populacao, base_populacao,
       pib_mil_reais, pib_per_capita, pib_pc_uf
FROM gold.serie_municipio
WHERE municipio_id = %(municipio_id)s
ORDER BY ano
"""

SQL_PERCENTIS_MUNICIPIO = """
SELECT recorte_tipo, recorte, pctl_populacao, pctl_pib_pc, pctl_cresc_pop, pctl_dinamismo
FROM gold.ranking_expansao
WHERE municipio_id = %(municipio_id)s
ORDER BY array_position(ARRAY['uf', 'regiao', 'brasil'], recorte_tipo)
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_serie_municipio(municipio_id: str) -> pd.DataFrame:
    """Série anual do município (``gold.serie_municipio``), do ano mais antigo ao mais recente.

    ``origem_populacao`` = ``estimativa``/``censo``/``interpolada``; ``base_populacao`` marca a quebra
    metodológica das estimativas (spec §5.2, ADR-4); ``pib_pc_uf`` = média ponderada da UF no ano.
    Município sem série → DataFrame vazio (sem linhas); valor ausente chega como ``None``/``NaN``.
    """
    return executar_consulta(SQL_SERIE_MUNICIPIO, {"municipio_id": municipio_id})


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_percentis_municipio(municipio_id: str) -> pd.DataFrame:
    """Percentil (0–100) do município em cada critério, no ranking da faixa padrão, por recorte
    (UF, região, Brasil). Sem linhas: o município não é elegível na faixa padrão."""
    return executar_consulta(SQL_PERCENTIS_MUNICIPIO, {"municipio_id": municipio_id})


# --- Malha municipal para o mapa (issue #38, PRD R13) --------------------------------------

SQL_MALHA = """
SELECT municipio_id, nome, uf_sigla, regiao_sigla, geometria
FROM gold.malha_municipio
WHERE (%(uf)s::text IS NULL OR uf_sigla = %(uf)s::text)
  AND (%(regiao)s::text IS NULL OR regiao_sigla = %(regiao)s::text)
ORDER BY municipio_id
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_malha(uf: str | None = None, regiao: str | None = None) -> pd.DataFrame:
    """``gold.malha_municipio`` do recorte: ``municipio_id``, ``nome``, ``uf_sigla``, ``regiao_sigla`` e
    ``geometria`` (dict GeoJSON). ``uf``/``regiao`` ``None`` = sem filtro (Brasil: ~5,6 mil polígonos).
    Município sem malha não aparece; tabela vazia (malha ainda não carregada) → DataFrame vazio.

    Os polígonos já saem na convenção do d3 (issue #105). A orientação fica aqui, dentro do cache, para ser
    feita uma vez por recorte, e não a cada movimento de um slider de peso (issue #148).
    """
    malha = executar_consulta(SQL_MALHA, {"uf": uf, "regiao": regiao})
    if not malha.empty:
        malha["geometria"] = malha["geometria"].map(orientar_geometria_d3)
    return malha


# --- Resumo por IA (issue #40, PRD R15) ----------------------------------------------------

SQL_RESUMO_IA = """
SELECT texto, modelo, prompt_versao, entrada, gerado_em
FROM gold.resumo_ia
WHERE recorte_tipo = %(recorte_tipo)s AND recorte = %(recorte)s
"""


@st.cache_data(ttl=TTL_CACHE_SEGUNDOS, show_spinner=False)
def ler_resumo_ia(recorte_tipo: str, recorte: str) -> dict | None:
    """Resumo gerado por IA de um recorte da faixa padrão (``gold.resumo_ia``), ou ``None``.

    Colunas: ``texto``, ``modelo``, ``prompt_versao``, ``entrada`` (o JSON que a IA recebeu) e
    ``gerado_em``. ``None`` se o recorte não tem resumo (sem chave de API no pipeline, sem elegíveis,
    número reprovado na validação) ou se a tabela ainda não existe (DDL por aplicar): o resumo é um
    complemento e nunca derruba a página.
    """
    try:
        df = executar_consulta(SQL_RESUMO_IA, {"recorte_tipo": recorte_tipo, "recorte": recorte})
    except psycopg.errors.UndefinedTable:
        log.warning("gold.resumo_ia ainda não existe: aplique a DDL (runner --ddl)")
        return None
    return montar_registro(df)
