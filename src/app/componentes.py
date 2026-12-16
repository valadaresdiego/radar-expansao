"""Peças comuns a todas as páginas do dashboard (spec.md §8, issue #24).

- Filtros globais na sidebar (região, UF, faixa de população), mantidos entre páginas.
- Banner de frescor dos dados (PRD R9).
- Formatadores pt-BR (``1.234,5``; percentual com 1 casa) e legenda "Fonte · ano" (R7).
- ``estilizar_tabela`` e ``renderizar_tabela``: tabela que ordena número como número e mostra pt-BR (issue #80).
- Textos dos 4 critérios do ranking e dos sinais do termômetro, num lugar só.

Uso em cada página::

    import raiz  # noqa: F401  (põe a raiz do repositório no sys.path)
    import streamlit as st
    from src.app import componentes, dados

    st.set_page_config(page_title="Ranking · Radar Expansão", layout="wide")
    filtros = componentes.iniciar_pagina()
    ranking = dados.calcular_ranking(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max)

Nenhum peso do ranking fica aqui: os números vêm de ``dados.ler_pesos()`` (``gold.pesos_ranking``).
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg
import streamlit as st
from pandas.io.formats.style import Styler

from src.app import dados
from src.config import ErroConfiguracao

log = logging.getLogger(__name__)

# --- Textos de domínio ----------------------------------------------------------------------


@dataclass(frozen=True)
class Criterio:
    """Texto legível de um critério do ranking. O peso NÃO fica aqui: vem de ``gold.pesos_ranking``."""

    nome: str
    indicador: str
    indicador_curto: str  # o indicador em poucas palavras, para o "principal motivo" (issue #83)
    descricao: str
    coluna_nota: str  # percentil 0–100 em gold.ranking_expansao / fn_ranking
    coluna_contribuicao: str  # nota × peso


# Chaves = gold.pesos_ranking.criterio. Ordem = ordem de exibição (PRD §7.2).
CRITERIOS: dict[str, Criterio] = {
    "populacao": Criterio(
        nome="Tamanho de mercado",
        indicador="População estimada mais recente",
        indicador_curto="número de habitantes",
        descricao="Mais gente por perto significa mais alunos potenciais para cada unidade.",
        coluna_nota="pctl_populacao",
        coluna_contribuicao="contrib_populacao",
    ),
    "pib_per_capita": Criterio(
        nome="Poder de compra",
        indicador="PIB per capita do último ano disponível",
        indicador_curto="PIB per capita",
        descricao="Renda maior sustenta a mensalidade de uma rede de posicionamento intermediário.",
        coluna_nota="pctl_pib_pc",
        coluna_contribuicao="contrib_pib_pc",
    ),
    "crescimento_pop": Criterio(
        nome="Crescimento populacional",
        indicador="Crescimento anual da população desde o último Censo",
        indicador_curto="ritmo anual desde o último Censo",
        descricao="Cidade que cresce traz demanda nova e menos concorrência estabelecida.",
        coluna_nota="pctl_cresc_pop",
        coluna_contribuicao="contrib_cresc_pop",
    ),
    "dinamismo": Criterio(
        nome="Dinamismo econômico",
        indicador="Crescimento real do PIB per capita (descontada a inflação) nos últimos 3 anos",
        indicador_curto="crescimento real do PIB per capita",
        descricao="Separa as cidades que estão enriquecendo das ricas, mas estagnadas.",
        coluna_nota="pctl_dinamismo",
        coluna_contribuicao="contrib_dinamismo",
    ),
}

# gold.termometro_sinal.indicador → título do cartão (PRD §8)
TITULOS_SINAL = {
    "selic": "Selic meta",
    "ipca_12m": "IPCA acumulado em 12 meses",
    "dolar": "Dólar (câmbio livre)",
}

# gold.termometro_sinal.sinal → rótulo (NULL = sem dado)
ROTULOS_SINAL = {
    "favoravel": "Favorável",
    "neutro": "Neutro",
    "desfavoravel": "Desfavorável",
    None: "Sem dado",
}

# gold.termometro_veredito.veredito → cor nomeada do Streamlit (st.badge, :cor[texto])
CORES_VEREDITO = {
    "Expandir agora": "green",
    "Expandir com cautela": "orange",
    "Esperar": "red",
}

MENSAGEM_FILTRO_VAZIO = (
    "Nenhum município nesta faixa. Amplie a faixa de população ou escolha outra UF ou região na barra lateral."
)


def identificar_criterio_principal(linha: Mapping) -> str | None:
    """Chave do critério com a maior contribuição na linha do ranking ("principal motivo").

    Empate: o primeiro na ordem de ``CRITERIOS``. Sem nenhuma contribuição: ``None``.
    """
    melhor, maior = None, None
    for chave, criterio in CRITERIOS.items():
        valor = linha.get(criterio.coluna_contribuicao)
        if eh_ausente(valor):
            continue
        if maior is None or valor > maior:
            melhor, maior = chave, valor
    return melhor


def rotular_motivo(chave: str) -> str:
    """"Poder de compra (PIB per capita)": o critério e o indicador que puxou a nota (issue #83).

    Texto da coluna "Principal motivo" do Ranking (tela e CSV); a Início usa os mesmos campos.
    """
    criterio = CRITERIOS[chave]
    return f"{criterio.nome} ({criterio.indicador_curto})"


# --- Formatadores pt-BR ---------------------------------------------------------------------

TRACO = "—"  # valor ausente na tela: nunca zero (AGENTS.md "Nunca")
FUSO_BRASILIA = ZoneInfo("America/Sao_Paulo")


def eh_ausente(valor) -> bool:
    """``None``, ``NaN``, ``NaT`` e ``pd.NA`` contam como ausentes."""
    if valor is None:
        return True
    try:
        return bool(pd.isna(valor))
    except (TypeError, ValueError):
        return False


def formatar_numero(valor, casas: int = 0, com_sinal: bool = False) -> str:
    """``1234.5`` → ``"1.234,5"`` (com ``casas=1``). Ausente → ``"—"``. ``-0,0`` vira ``0,0``."""
    if eh_ausente(valor):
        return TRACO
    numero = round(float(valor), casas)
    if numero == 0:
        numero = 0.0  # tira o sinal de -0.0
    texto = f"{numero:{'+' if com_sinal and numero != 0 else ''},.{casas}f}"
    return texto.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def formatar_percentual(valor, casas: int = 1, com_sinal: bool = False) -> str:
    """Valor já em pontos percentuais: ``12.34`` → ``"12,3%"``. Ausente → ``"—"``."""
    texto = formatar_numero(valor, casas, com_sinal)
    return texto if texto == TRACO else f"{texto}%"


def formatar_peso(peso) -> str:
    """Peso de ``gold.pesos_ranking`` (0–1) em percentual, com as casas necessárias (até 2, pois o
    peso é ``numeric(5,4)``): ``0.2`` → ``"20%"``; ``0.125`` → ``"12,5%"``; ``0.0001`` → ``"0,01%"``."""
    if eh_ausente(peso):
        return TRACO
    percentual = round(float(peso) * 100, 2)
    casas = next(n for n in (0, 1, 2) if round(percentual, n) == percentual)
    return formatar_percentual(percentual, casas)


def formatar_moeda(valor, casas: int = 0) -> str:
    """``45123.4`` → ``"R$ 45.123"``. Ausente → ``"—"``."""
    texto = formatar_numero(valor, casas)
    return texto if texto == TRACO else f"R$ {texto}"


def formatar_nota(valor) -> str:
    """Nota ou percentil de 0 a 100 com 1 casa: ``78.34`` → ``"78,3"``. Ausente → ``"—"``."""
    return formatar_numero(valor, 1)


def formatar_ano(valor) -> str:
    """``2025`` → ``"2025"`` (ano não leva separador de milhar). Ausente → ``"—"``."""
    return TRACO if eh_ausente(valor) else str(int(valor))


def estilizar_tabela(tabela: pd.DataFrame, formatos: Mapping[str, Callable[[object], str]]) -> Styler:
    """Tabela para o ``st.dataframe`` que ordena número como número e mostra o texto pt-BR (issue #80).

    Cada coluna de ``formatos`` vai ao navegador como ``float`` (o clique no cabeçalho ordena pelo
    valor) e aparece como o texto do formatador, via ``Styler.format``: ``"1.000"``, ``"R$ 31.418"``,
    ``"+1,56%"``. Ausente continua ``NaN`` no dado, nunca zero, e aparece como ``—`` (mostre com
    ``renderizar_tabela``). As demais colunas seguem como vieram. Coluna com texto em vez de número
    levanta erro: formate só na exibição.

    Não combine com ``st.column_config.NumberColumn(format=...)`` nessas colunas: com ``format`` o
    Streamlit ignora o texto do ``Styler``. O resultado aceita ``.apply`` (destaque de linhas).
    """
    dados = tabela.copy()
    for coluna in formatos:
        dados[coluna] = pd.to_numeric(dados[coluna]).astype("float64")
    return dados.style.format(dict(formatos))


def renderizar_tabela(tabela: Styler, hide_index: bool = True) -> None:
    """``st.dataframe`` de uma tabela de ``estilizar_tabela``, com ``—`` nas células ausentes.

    A grade ignora o texto do ``Styler`` em célula vazia e escreve "None"; o ``placeholder`` troca por
    ``—``. Ele existe a partir do Streamlit 1.52 (``requirements.txt``); numa versão anterior a
    tabela funciona igual, só com "None" no ausente.
    """
    opcoes = {"placeholder": TRACO} if "placeholder" in inspect.signature(st.dataframe).parameters else {}
    st.dataframe(tabela, hide_index=hide_index, width="stretch", **opcoes)


def formatar_data(valor) -> str:
    """``date``/``datetime`` → ``"03/12/2026"`` (instantes com fuso são convertidos para Brasília)."""
    if eh_ausente(valor):
        return TRACO
    if isinstance(valor, datetime):
        valor = converter_para_brasilia(valor)
    return valor.strftime("%d/%m/%Y")


def formatar_data_hora(valor) -> str:
    """Instante → ``"03/12/2026 às 09:15"`` no horário de Brasília."""
    if eh_ausente(valor):
        return TRACO
    return converter_para_brasilia(valor).strftime("%d/%m/%Y às %H:%M")


def converter_para_brasilia(instante: datetime) -> datetime:
    """``timestamptz`` (UTC) → horário de Brasília. Sem fuso, assume UTC (convenção do banco)."""
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(FUSO_BRASILIA)


def formatar_faixa_populacao(pop_min: int, pop_max: int) -> str:
    """``(100000, 500000)`` → ``"100 mil a 500 mil habitantes"``."""
    return f"{formatar_numero(pop_min / 1000)} mil a {formatar_numero(pop_max / 1000)} mil habitantes"


def _area_com_sinal(anel: list) -> float:
    """Fórmula do laço em (lon, lat): > 0 anti-horário, < 0 horário."""
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise(anel)) / 2


def _orientar_poligono(poligono: list) -> list:
    """Anel externo (o primeiro) horário; buracos anti-horários."""
    return [
        anel if (_area_com_sinal(anel) < 0) == (i == 0) else anel[::-1]
        for i, anel in enumerate(poligono)
    ]


def orientar_geometria_d3(geometria: dict) -> dict:
    """Cópia de um ``Polygon``/``MultiPolygon`` GeoJSON na convenção de anéis do d3-geo (issue #105).

    O IBGE entrega RFC 7946 (anel externo anti-horário). O ``go.Choropleth`` do Plotly desenha com
    o d3-geo, que quer o externo **horário**: com o anti-horário, cada município vira "o globo inteiro
    menos o município" e pinta o mapa todo. Idempotente; não altera a geometria recebida (que pode
    estar no cache do ``st.cache_data``). Outros tipos voltam como vieram.
    """
    if geometria.get("type") == "Polygon":
        return {"type": "Polygon", "coordinates": _orientar_poligono(geometria["coordinates"])}
    if geometria.get("type") == "MultiPolygon":
        return {
            "type": "MultiPolygon",
            "coordinates": [_orientar_poligono(p) for p in geometria["coordinates"]],
        }
    return geometria


def legenda_fonte(fonte: str | None, ano=None) -> str:
    """Legenda "Fonte · ano" de um indicador (R7): ``"Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023"``."""
    partes = [f"Fonte: {fonte}" if fonte else "Fonte não informada"]
    if not eh_ausente(ano):
        try:
            partes.append(f"ano {int(ano)}")  # 2023, numpy.int64 ou 2023.0 (coluna com nulos)
        except (TypeError, ValueError):
            partes.append(f"ano {ano}")
    return " · ".join(partes)


def renderizar_legenda_fonte(fonte: str | None, ano=None) -> None:
    st.caption(legenda_fonte(fonte, ano))


# --- Filtros globais -----------------------------------------------------------------------

UF_PADRAO = "MG"  # PRD §7.1: recorte padrão do cliente piloto
OPCAO_TODAS = "Todas"  # valor do selectbox; na chave persistente e em Filtros, "Todas" é None
PASSO_POPULACAO_MIL = 10

# Chaves "persistentes" do session_state: não pertencem a nenhum widget, então o Streamlit não as
# apaga ao trocar de página (ele limpa o estado de widgets que a página nova ainda não desenhou).
CHAVE_REGIAO = "filtro_regiao"
CHAVE_UF = "filtro_uf"
CHAVE_POP_MIN = "filtro_pop_min"
CHAVE_POP_MAX = "filtro_pop_max"
CHAVES_FILTRO = (CHAVE_REGIAO, CHAVE_UF, CHAVE_POP_MIN, CHAVE_POP_MAX)
CHAVES_POPULACAO = (CHAVE_POP_MIN, CHAVE_POP_MAX)


@dataclass(frozen=True)
class Filtros:
    """Seleção atual. ``None`` em ``regiao``/``uf`` = "Todas". População em habitantes."""

    regiao: str | None
    uf: str | None
    pop_min: int
    pop_max: int
    faixa_padrao: bool

    @property
    def recorte(self) -> tuple[str, str]:
        """``(recorte_tipo, recorte)`` de ``gold.ranking_expansao``."""
        return dados.definir_recorte(self.uf, self.regiao)


def chave_widget(chave: str) -> str:
    return f"_widget_{chave}"


def listar_regioes(recortes: pd.DataFrame) -> dict[str, str]:
    """``{sigla: nome}`` na ordem de ``dados.ler_recortes()`` (ordem do IBGE)."""
    regioes: dict[str, str] = {}
    for sigla, nome in zip(recortes["regiao_sigla"], recortes["regiao_nome"]):
        regioes.setdefault(sigla, nome)
    return regioes


def listar_ufs(recortes: pd.DataFrame, regiao: str | None) -> list[str]:
    """Siglas das UFs da região (todas, se ``regiao`` é ``None``), em ordem alfabética."""
    linhas = recortes if regiao is None else recortes[recortes["regiao_sigla"] == regiao]
    return sorted(set(linhas["uf_sigla"]))


def ordenar_faixa(pop_min: int, pop_max: int) -> tuple[int, int]:
    """Garante mínimo ≤ máximo (inverte se o usuário digitou ao contrário)."""
    return (pop_min, pop_max) if pop_min <= pop_max else (pop_max, pop_min)


def inicializar_estado(estado: MutableMapping, faixa_padrao: tuple[int, int]) -> None:
    """Valores padrão dos filtros na primeira visita: região Todas, UF MG, faixa padrão do ranking."""
    estado.setdefault(CHAVE_REGIAO, None)
    estado.setdefault(CHAVE_UF, UF_PADRAO)
    estado.setdefault(CHAVE_POP_MIN, faixa_padrao[0])
    estado.setdefault(CHAVE_POP_MAX, faixa_padrao[1])


def restaurar_padrao(estado: MutableMapping, faixa_padrao: tuple[int, int]) -> None:
    for chave in CHAVES_FILTRO:
        estado.pop(chave, None)
    inicializar_estado(estado, faixa_padrao)


def validar_estado(estado: MutableMapping, recortes: pd.DataFrame) -> None:
    """Corrige seleções impossíveis: região que não existe → Todas; UF fora da região → Todas."""
    if estado[CHAVE_REGIAO] not in listar_regioes(recortes):
        estado[CHAVE_REGIAO] = None
    if estado[CHAVE_UF] not in listar_ufs(recortes, estado[CHAVE_REGIAO]):
        estado[CHAVE_UF] = None
    estado[CHAVE_POP_MIN], estado[CHAVE_POP_MAX] = ordenar_faixa(
        int(estado[CHAVE_POP_MIN]), int(estado[CHAVE_POP_MAX])
    )


def montar_filtros(estado: Mapping, faixa_padrao: tuple[int, int]) -> Filtros:
    pop_min, pop_max = int(estado[CHAVE_POP_MIN]), int(estado[CHAVE_POP_MAX])
    return Filtros(
        regiao=estado[CHAVE_REGIAO],
        uf=estado[CHAVE_UF],
        pop_min=pop_min,
        pop_max=pop_max,
        faixa_padrao=(pop_min, pop_max) == tuple(faixa_padrao),
    )


def converter_para_widget(chave: str, valor):
    """Valor persistente → valor do widget (população em mil; ``None`` vira ``"Todas"``)."""
    if chave in CHAVES_POPULACAO:
        return int(valor) // 1000
    return OPCAO_TODAS if valor is None else valor


def converter_do_widget(chave: str, valor):
    """Valor do widget → valor persistente (população em habitantes; ``"Todas"`` vira ``None``)."""
    if chave in CHAVES_POPULACAO:
        return int(valor) * 1000
    return None if valor == OPCAO_TODAS else valor


def _guardar_widget(chave: str) -> None:
    """Callback dos widgets: copia o valor do widget para a chave persistente."""
    st.session_state[chave] = converter_do_widget(chave, st.session_state[chave_widget(chave)])


def renderizar_filtros() -> Filtros:
    """Desenha os filtros na sidebar e devolve a seleção. Mesma seleção em todas as páginas."""
    faixa_padrao = dados.ler_faixa_padrao()
    recortes = dados.ler_recortes()
    estado = st.session_state
    inicializar_estado(estado, faixa_padrao)
    validar_estado(estado, recortes)

    regioes = listar_regioes(recortes)
    ufs = listar_ufs(recortes, estado[CHAVE_REGIAO])

    # Widget recebe o valor da chave persistente antes de ser desenhado (sem "index"/"value").
    for chave in CHAVES_FILTRO:
        estado[chave_widget(chave)] = converter_para_widget(chave, estado[chave])

    with st.sidebar:
        st.header("Filtros")
        st.selectbox(
            "Região",
            options=[OPCAO_TODAS, *regioes],
            format_func=lambda sigla: regioes.get(sigla, sigla),
            key=chave_widget(CHAVE_REGIAO),
            on_change=_guardar_widget,
            args=(CHAVE_REGIAO,),
        )
        st.selectbox(
            "UF",
            options=[OPCAO_TODAS, *ufs],
            key=chave_widget(CHAVE_UF),
            on_change=_guardar_widget,
            args=(CHAVE_UF,),
            help="A lista mostra só as UFs da região escolhida.",
        )
        st.number_input(
            "População mínima (mil habitantes)",
            min_value=0,
            step=PASSO_POPULACAO_MIL,
            key=chave_widget(CHAVE_POP_MIN),
            on_change=_guardar_widget,
            args=(CHAVE_POP_MIN,),
        )
        st.number_input(
            "População máxima (mil habitantes)",
            min_value=0,
            step=PASSO_POPULACAO_MIL,
            key=chave_widget(CHAVE_POP_MAX),
            on_change=_guardar_widget,
            args=(CHAVE_POP_MAX,),
        )
        st.caption(f"Faixa padrão do ranking: {formatar_faixa_populacao(*faixa_padrao)}.")
        st.button("Restaurar filtros padrão", on_click=restaurar_padrao, args=(st.session_state, faixa_padrao))

    return montar_filtros(estado, faixa_padrao)


# --- Banner de frescor ----------------------------------------------------------------------

DIAS_FRESCOR = 7  # PRD R9: alerta quando a última atualização bem-sucedida tem mais de 7 dias


@dataclass(frozen=True)
class AvisoFrescor:
    """``nivel``: ``ok`` (legenda discreta), ``alerta`` (amarelo, dados velhos ou ausentes) ou ``falha``."""

    nivel: str
    mensagem: str


def avaliar_frescor(frescor: Mapping, agora: datetime | None = None) -> list[AvisoFrescor]:
    """Mensagens do banner a partir de ``dados.ler_frescor()`` (spec.md §8; PRD R9, casos de borda).

    - Sem execução ``sucesso``: alerta.
    - Último sucesso há mais de ``DIAS_FRESCOR`` dias: alerta amarelo com a data dos dados.
    - Última execução terminada com ``falha``: aviso com a data dos dados exibidos.
    - Senão: ``ok`` com a data da última atualização.
    """
    agora = agora or datetime.now(UTC)
    sucesso_em = frescor.get("ultimo_sucesso_em")
    sucesso_em = None if eh_ausente(sucesso_em) else sucesso_em
    avisos: list[AvisoFrescor] = []

    if frescor.get("ultima_status") == "falha":
        quando = frescor.get("ultima_finalizado_em")
        if eh_ausente(quando):
            quando = frescor.get("ultima_iniciado_em")
        dados_de = formatar_data_hora(sucesso_em) if sucesso_em else "antes da primeira carga completa"
        avisos.append(
            AvisoFrescor(
                "falha",
                f"A última atualização ({formatar_data_hora(quando)}) falhou. "
                f"Os números exibidos são da atualização de {dados_de}.",
            )
        )

    if sucesso_em is None:
        avisos.append(
            AvisoFrescor("alerta", "Ainda não há atualização bem-sucedida do pipeline: os dados podem estar incompletos.")
        )
    elif agora - sucesso_em > timedelta(days=DIAS_FRESCOR):
        dias = (agora - sucesso_em).days
        avisos.append(
            AvisoFrescor(
                "alerta",
                f"Dados desatualizados: a última atualização bem-sucedida foi em {formatar_data_hora(sucesso_em)}, "
                f"há {dias} dias (o esperado é no máximo {DIAS_FRESCOR}).",
            )
        )
    elif not avisos:
        avisos.append(AvisoFrescor("ok", f"Dados atualizados em {formatar_data_hora(sucesso_em)} (horário de Brasília)."))
    return avisos


def renderizar_banner_frescor() -> None:
    """Banner no topo da página: legenda discreta se está tudo em dia; caixa amarela se não."""
    for aviso in avaliar_frescor(dados.ler_frescor()):
        if aviso.nivel == "ok":
            st.caption(f":material/schedule: {aviso.mensagem}")
        elif aviso.nivel == "falha":
            st.warning(aviso.mensagem, icon=":material/error:")
        else:
            st.warning(aviso.mensagem, icon=":material/warning:")


# --- Montagem da página ---------------------------------------------------------------------

MENSAGEM_ERRO_BANCO = "Não foi possível ler os dados agora. Tente de novo em alguns minutos."


def iniciar_pagina() -> Filtros:
    """Filtros na sidebar + banner de frescor. Chame logo depois de ``st.set_page_config``.

    Sem banco (ou sem ``SUPABASE_DB_URL_APP``), mostra um erro amigável e para a página; o detalhe
    vai para o log, nunca para a tela.
    """
    try:
        filtros = renderizar_filtros()
        renderizar_banner_frescor()
    except (psycopg.Error, ErroConfiguracao):
        log.exception("Falha ao ler os dados do dashboard")
        st.error(MENSAGEM_ERRO_BANCO, icon=":material/cloud_off:")
        st.stop()
    return filtros


def renderizar_filtro_vazio() -> None:
    """Mensagem padrão quando o filtro não retorna município (PRD casos de borda; spec.md §8)."""
    st.info(MENSAGEM_FILTRO_VAZIO, icon=":material/filter_alt_off:")
