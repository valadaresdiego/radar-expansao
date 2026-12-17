"""Camada de dados do dashboard, src/app/dados.py (issue #24, spec.md §8, §13.2).

Duas partes:
- Sem banco: cada função monta uma consulta parametrizada (o valor da tela nunca entra no texto do
  SQL), lê só gold/ops e escolhe entre ranking_expansao e fn_ranking pela faixa.
- Com banco (TEST_DB_URL): todas as consultas rodam como radar_app sobre uma gold sintética, numa
  transação desfeita no fim.
"""

import json
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import psycopg
import pytest
import streamlit as st
from psycopg.types.numeric import FloatLoader

from src import db
from src.app import dados

PASTA_APP = Path(dados.__file__).resolve().parent
FAIXA_PADRAO = pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def consultas(monkeypatch):
    """Substitui ``executar_consulta``: guarda (sql, params) e devolve a faixa padrão ou um DataFrame vazio."""
    chamadas: list[tuple[str, dict | None]] = []

    def executar(sql, params=None):
        chamadas.append((sql, params))
        if sql == dados.SQL_FAIXA_PADRAO:
            return FAIXA_PADRAO.copy()
        return pd.DataFrame()

    monkeypatch.setattr(dados, "executar_consulta", executar)
    return chamadas


def sqls_do_modulo() -> dict[str, str]:
    return {nome: valor for nome, valor in vars(dados).items() if nome.startswith("SQL_")}


# --- Sem banco ---------------------------------------------------------------------------


def test_app_nao_cita_bronze_nem_silver():
    """Critério de aceite da #24: ``grep -rn "bronze\\.\\|silver\\." src/app/`` vazio."""
    for arquivo in PASTA_APP.rglob("*.py"):
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"bronze\.|silver\.", texto), arquivo.name


def test_app_nao_tem_pesos_do_ranking():
    """Pesos só em gold.pesos_ranking: nenhum peso do seed aparece como número no código do app."""
    texto_seed = (Path(__file__).resolve().parents[1] / "src/transformacao/sql/00_ddl/07_seed_pesos_ranking.sql").read_text(
        encoding="utf-8"
    )
    pesos = {float(p) for p in re.findall(r"'academia',\s*'\w+',\s*([0-9.]+)", texto_seed)}
    assert pesos, "seed de pesos não encontrado"
    for arquivo in PASTA_APP.rglob("*.py"):
        numeros = {float(n) for n in re.findall(r"(?<![\w.])0\.\d+", arquivo.read_text(encoding="utf-8"))}
        assert not (numeros & pesos), f"{arquivo.name} tem peso fixo: {numeros & pesos}"


def test_consultas_leem_so_gold_e_ops():
    for nome, sql in sqls_do_modulo().items():
        esquemas = set(re.findall(r"\b([a-z_]+)\.[a-z_]+\b", sql)) - {"r", "i", "t", "u"}
        assert esquemas <= {"gold", "ops"}, f"{nome} lê {esquemas}"


def test_consultas_nao_sao_montadas_com_format():
    """Parâmetros só como %(nome)s; nada de chaves de f-string/format no SQL."""
    for nome, sql in sqls_do_modulo().items():
        assert "{" not in sql and "}" not in sql, nome


@pytest.mark.parametrize(
    ("uf", "regiao", "esperado"),
    [("MG", None, ("uf", "MG")), ("SE", "NE", ("uf", "SE")), (None, "SE", ("regiao", "SE")), (None, None, ("brasil", "BR"))],
)
def test_definir_recorte(uf, regiao, esperado):
    assert dados.definir_recorte(uf, regiao) == esperado


def test_ler_ranking_parametrizado(consultas):
    dados.ler_ranking("uf", "MG'; DROP TABLE gold.pesos_ranking; --")
    sql, params = consultas[-1]
    assert sql == dados.SQL_RANKING
    assert params == {"recorte_tipo": "uf", "recorte": "MG'; DROP TABLE gold.pesos_ranking; --"}
    assert "DROP" not in sql


def test_calcular_ranking_faixa_padrao_le_a_tabela_materializada(consultas):
    dados.calcular_ranking("MG", "SE", 100000, 500000)
    sqls = [sql for sql, _ in consultas]
    assert dados.SQL_FN_RANKING not in sqls
    assert consultas[-1] == (dados.SQL_RANKING, {"recorte_tipo": "uf", "recorte": "MG"})


def test_calcular_ranking_sem_faixa_usa_a_padrao(consultas):
    dados.calcular_ranking(regiao="NE")
    assert consultas[-1] == (dados.SQL_RANKING, {"recorte_tipo": "regiao", "recorte": "NE"})


def test_calcular_ranking_outra_faixa_chama_fn_ranking(consultas):
    dados.calcular_ranking("MG", None, 50000, 900000)
    assert consultas[-1] == (
        dados.SQL_FN_RANKING,
        {"uf": "MG", "regiao": None, "pop_min": 50000, "pop_max": 900000, "pesos": None},
    )


def test_calcular_ranking_com_pesos_chama_fn_ranking_com_json_como_parametro(consultas):
    pesos = {"populacao": 0.4, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}
    dados.calcular_ranking("MG", None, 100000, 500000, pesos)  # faixa padrão, mas com pesos
    sql, params = consultas[-1]
    assert sql == dados.SQL_FN_RANKING
    assert json.loads(params["pesos"]) == pesos
    assert "0.4" not in sql and "{" not in sql  # o valor vai por parâmetro, não no texto do SQL
    assert "p_pesos   => %(pesos)s::jsonb" in sql


def test_calcular_ranking_pesos_usa_o_cache(consultas):
    pesos = {"populacao": 0.4, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}
    dados.calcular_ranking("MG", None, None, None, pesos)
    antes = len(consultas)
    dados.calcular_ranking("MG", None, None, None, dict(pesos))
    assert len(consultas) == antes


def test_ranking_e_fn_ranking_tem_as_mesmas_colunas():
    def colunas(sql):
        return re.search(r"SELECT(.*?)FROM", sql, re.DOTALL).group(1).split()

    assert colunas(dados.SQL_RANKING) == colunas(dados.SQL_FN_RANKING)


@pytest.mark.parametrize(
    ("chamada", "sql", "params"),
    [
        (lambda: dados.ler_sem_dados("MG", None, 1, 2), "SQL_SEM_DADOS", {"uf": "MG", "regiao": None, "pop_min": 1, "pop_max": 2}),
        (lambda: dados.ler_sem_dados(regiao="S"), "SQL_SEM_DADOS", {"uf": None, "regiao": "S", "pop_min": 100000, "pop_max": 500000}),
        (lambda: dados.ler_indicadores("MG"), "SQL_INDICADORES", {"uf": "MG", "regiao": None, "pop_min": None, "pop_max": None}),
        (lambda: dados.ler_indicadores(None, "N", 10, 20), "SQL_INDICADORES", {"uf": None, "regiao": "N", "pop_min": 10, "pop_max": 20}),
        (lambda: dados.ler_contexto_macro(), "SQL_CONTEXTO_MACRO", {"meses": 24}),
        (lambda: dados.ler_contexto_macro(None), "SQL_CONTEXTO_MACRO", {"meses": None}),
        (lambda: dados.ler_pesos(), "SQL_PESOS", {"vertical": "academia"}),
        (lambda: dados.ler_execucoes(5), "SQL_EXECUCOES",
         {"limite": 5, "minutos_travada": db.MINUTOS_EXECUCAO_TRAVADA}),
        (lambda: dados.ler_posicoes_municipio("3106200"), "SQL_POSICOES_MUNICIPIO", {"municipio_id": "3106200"}),
        (lambda: dados.ler_etapas(uuid.UUID(int=1)), "SQL_ETAPAS", {"execucao_id": str(uuid.UUID(int=1))}),
        (lambda: dados.ler_checagens("x"), "SQL_CHECAGENS", {"execucao_id": "x"}),
        (lambda: dados.ler_recortes(), "SQL_RECORTES", None),
        (lambda: dados.ler_regiao_pib_alto(), "SQL_REGIAO_PIB_ALTO", None),
        (lambda: dados.ler_fontes_macro(), "SQL_FONTES_MACRO", None),
        (lambda: dados.ler_serie_municipio("3106200"), "SQL_SERIE_MUNICIPIO", {"municipio_id": "3106200"}),
        (lambda: dados.ler_percentis_municipio("3106200"), "SQL_PERCENTIS_MUNICIPIO", {"municipio_id": "3106200"}),
    ],
)
def test_funcoes_passam_valores_como_parametros(consultas, chamada, sql, params):
    chamada()
    assert consultas[-1] == (getattr(dados, sql), params)


def test_cache_evita_segunda_consulta(consultas):
    dados.ler_pesos()
    dados.ler_pesos()
    assert len(consultas) == 1


def test_ler_frescor_sem_execucoes(consultas):
    assert dados.ler_frescor() == {
        "ultimo_sucesso_em": None,
        "ultima_status": None,
        "ultima_iniciado_em": None,
        "ultima_finalizado_em": None,
    }


def test_ler_termometro_vazio(consultas):
    termometro = dados.ler_termometro()
    assert termometro.sinais.empty
    assert termometro.veredito is None


def test_montar_registro_troca_nan_por_none():
    df = pd.DataFrame({"a": [1.5], "b": [float("nan")], "c": [pd.NaT]})
    assert dados.montar_registro(df) == {"a": 1.5, "b": None, "c": None}


def test_pool_usa_a_url_do_app(monkeypatch):
    criados = []
    monkeypatch.setenv("SUPABASE_DB_URL_APP", "postgresql://radar_app:x@host:5432/banco")
    monkeypatch.setattr(dados, "ConnectionPool", PoolFalso := type("PoolFalso", (), {
        "check_connection": None, "__init__": lambda self, url, **opcoes: criados.append((url, opcoes)),
    }))  # fmt: skip
    assert isinstance(dados.abrir_pool.__wrapped__(), PoolFalso)
    [(url, opcoes)] = criados
    assert url == "postgresql://radar_app:x@host:5432/banco"
    assert opcoes["configure"] is dados.configurar_conexao and opcoes["min_size"] == 0


@pytest.fixture
def pool_real(banco_teste, monkeypatch):
    """O pool de verdade no banco de teste. As consultas não leem tabela: nada depende do que está gravado."""
    monkeypatch.setenv("SUPABASE_DB_URL_APP", banco_teste)
    dados.abrir_pool.clear()
    yield dados.abrir_pool()
    dados.abrir_pool().close()
    dados.abrir_pool.clear()


def pid_da_conexao() -> int:
    return int(dados.executar_consulta("SELECT pg_backend_pid() AS pid").at[0, "pid"])


def test_consultas_reusam_a_conexao_somente_leitura(pool_real):
    assert pid_da_conexao() == pid_da_conexao()
    lido = dados.executar_consulta("SELECT current_setting('transaction_read_only') AS leitura, 1.5::numeric AS n")
    assert lido.at[0, "leitura"] == "on" and isinstance(lido.at[0, "n"], float)


def test_conexao_que_cai_e_refeita_sem_erro(pool_real, banco_teste):
    antes = pid_da_conexao()
    with psycopg.connect(banco_teste, autocommit=True) as outra:  # o servidor derruba a conexão parada no pool
        assert outra.execute("SELECT pg_terminate_backend(%s)", (antes,)).fetchone() == (True,)
    assert pid_da_conexao() != antes


def test_consulta_com_erro_nao_estraga_a_conexao(pool_real):
    antes = pid_da_conexao()
    with pytest.raises(psycopg.errors.UndefinedTable):
        dados.executar_consulta("SELECT * FROM tabela_que_nao_existe")
    assert pid_da_conexao() == antes


# --- Com banco: todas as consultas como radar_app --------------------------------------------

MG_A, MG_B, MG_C, MG_SEM_DADOS, MG_SEM_POP, MG_GRANDE = "3100001", "3100002", "3100003", "3100004", "3100005", "3100006"
SP_A, BA_A = "3500001", "2900001"

# (id, nome, uf, regiao_sigla, regiao_nome, pop, pib_pc, cagr, dinamismo, suficiente, motivo)
INDICADORES = [
    (MG_A, "Alfa", "MG", "SE", "Sudeste", 300000, 30000, 1.0, 2.0, True, None),
    (MG_B, "Beta", "MG", "SE", "Sudeste", 200000, 20000, 2.0, 1.0, True, None),
    (MG_C, "Gama", "MG", "SE", "Sudeste", 60000, 10000, 0.5, 3.0, True, None),
    (MG_SEM_DADOS, "Sem Dados", "MG", "SE", "Sudeste", 150000, None, 1.0, None, False, "sem PIB 2023"),
    (MG_SEM_POP, "Sem Pop", "MG", "SE", "Sudeste", None, None, None, None, False, "sem estimativa de população 2026"),
    (MG_GRANDE, "Grande", "MG", "SE", "Sudeste", 900000, 40000, 1.0, 1.0, True, None),
    (SP_A, "Paulista", "SP", "SE", "Sudeste", 400000, 50000, 1.5, 1.5, True, None),
    (BA_A, "Baiana", "BA", "NE", "Nordeste", 250000, 15000, 1.2, 0.8, True, None),
]


@contextmanager
def como_radar_app(conn):
    with conn.transaction():
        conn.execute("SET LOCAL ROLE radar_app")
        yield
        conn.execute("RESET ROLE")


@pytest.fixture
def gold_sintetica(conn_teste, monkeypatch):
    """Gold e ops sintéticas; ``dados.executar_consulta`` passa a rodar em conn_teste como radar_app."""
    for tabela in ("gold.indicadores_municipio", "gold.ranking_expansao", "gold.contexto_macro",
                   "gold.termometro_sinal", "gold.termometro_veredito", "gold.serie_municipio", "ops.execucao"):
        if conn_teste.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0]:
            pytest.skip(f"{tabela} do banco de teste não está vazia")

    with conn_teste.cursor() as cur:
        cur.executemany(
            "INSERT INTO gold.indicadores_municipio (municipio_id, nome, uf_sigla, regiao_sigla, regiao_nome,"
            " populacao, ano_populacao, pib_per_capita, ano_pib, cagr_pop_pct, cresc_real_pib_pc_pct,"
            " dados_suficientes, motivo_exclusao, pib_pc_alto, fonte_populacao, fonte_pib)"
            " VALUES (%s, %s, %s, %s, %s, %s, 2026, %s, 2023, %s, %s, %s, %s, %s,"
            " 'IBGE, tabela 6579, estimativa 2026', 'IBGE, tabela 5938, PIB 2023')",
            [(*linha, None if linha[6] is None else linha[6] >= 40000) for linha in INDICADORES],
        )
    conn_teste.execute(
        """
        INSERT INTO gold.ranking_expansao
        SELECT 'brasil', 'BR', f.* FROM gold.fn_ranking() AS f
        UNION ALL SELECT 'regiao', 'SE', f.* FROM gold.fn_ranking(p_regiao => 'SE') AS f
        UNION ALL SELECT 'regiao', 'NE', f.* FROM gold.fn_ranking(p_regiao => 'NE') AS f
        UNION ALL SELECT 'uf', u, f.* FROM unnest(ARRAY['MG', 'SP', 'BA']) AS u, gold.fn_ranking(p_uf => u) AS f
        """
    )
    meses = pd.date_range("2024-01-01", "2026-12-01", freq="MS")
    with conn_teste.cursor() as cur:
        cur.executemany(
            "INSERT INTO gold.contexto_macro (mes, selic_meta, dolar_fim_mes, dolar_media, ipca_mensal, ipca_12m)"
            " VALUES (%s, %s, 5.5, 5.4, %s, 4.5)",
            [(m.date(), 10 + i / 10, None if m.month == 12 and m.year == 2026 else 0.4) for i, m in enumerate(meses)],
        )
    conn_teste.execute(
        "INSERT INTO gold.termometro_sinal (indicador, data_referencia, valor_atual, sinal, regra) VALUES"
        " ('dolar', '2026-12-01', 5.5, 'neutro', 'r3'), ('selic', '2026-12-01', 13.75, 'favoravel', 'r1'),"
        " ('ipca_12m', '2026-10-01', 4.5, NULL, 'Sem dado: x')"
    )
    conn_teste.execute(
        "INSERT INTO gold.termometro_veredito (data_referencia, favoraveis, desfavoraveis, veredito)"
        " VALUES ('2026-12-01', 1, 0, 'Expandir com cautela')"
    )

    conn_teste.adapters.register_loader("numeric", FloatLoader)

    def executar(sql, params=None):
        with como_radar_app(conn_teste):
            cur = conn_teste.execute(sql, params)
            return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])

    monkeypatch.setattr(dados, "executar_consulta", executar)
    return conn_teste


def nova_execucao(conn, status, iniciado_em, finalizado_em=None, modo="incremental"):
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo, status, iniciado_em, finalizado_em)"
        " VALUES ('agenda', 'todas', %s, %s, %s, %s) RETURNING execucao_id",
        (modo, status, iniciado_em, finalizado_em),
    ).fetchone()[0]


def test_faixa_padrao_vem_da_tabela(gold_sintetica):
    assert dados.ler_faixa_padrao() == (100000, 500000)
    gold_sintetica.execute("UPDATE gold.faixa_ranking SET pop_min = 50000 WHERE vertical = 'academia'")
    st.cache_data.clear()
    assert dados.ler_faixa_padrao() == (50000, 500000)


def test_ranking_faixa_padrao(gold_sintetica):
    ranking = dados.calcular_ranking("MG", "SE", 100000, 500000)
    assert list(ranking["municipio_id"]) == [MG_A, MG_B]
    assert list(ranking["posicao"]) == [1, 2]
    assert ranking["score"].dtype == float
    soma = ranking[["contrib_populacao", "contrib_pib_pc", "contrib_cresc_pop", "contrib_dinamismo"]].sum(axis=1)
    assert (abs(soma - ranking["score"]) <= 0.01).all()
    assert ranking.at[0, "fonte_pib"] == "IBGE, tabela 5938, PIB 2023"


def test_ranking_com_pesos_da_tabela_igual_ao_padrao(gold_sintetica):
    padrao = dados.calcular_ranking("MG", "SE", 100000, 500000)
    pesos = {r.criterio: float(r.peso) for r in dados.ler_pesos().itertuples()}
    pd.testing.assert_frame_equal(dados.calcular_ranking("MG", "SE", 100000, 500000, pesos), padrao)


def test_ranking_outra_faixa_igual_a_fn_ranking(gold_sintetica):
    ranking = dados.calcular_ranking("MG", None, 50000, 1000000)
    assert set(ranking["municipio_id"]) == {MG_A, MG_B, MG_C, MG_GRANDE}
    assert list(ranking.columns) == list(dados.calcular_ranking("MG", None).columns)


def test_ranking_brasil_e_regiao(gold_sintetica):
    assert set(dados.ler_ranking("brasil", "BR")["municipio_id"]) == {MG_A, MG_B, SP_A, BA_A}
    assert set(dados.calcular_ranking(regiao="NE")["municipio_id"]) == {BA_A}
    assert dados.ler_ranking("uf", "DF").empty


def test_sem_dados_inclui_quem_nao_tem_populacao(gold_sintetica):
    sem_dados = dados.ler_sem_dados("MG", None, 100000, 500000)
    assert list(sem_dados["municipio_id"]) == [MG_SEM_DADOS, MG_SEM_POP]
    assert sem_dados.at[0, "motivo_exclusao"] == "sem PIB 2023"
    assert list(dados.ler_sem_dados("MG", None, 200000, 500000)["municipio_id"]) == [MG_SEM_POP]


def test_indicadores_com_e_sem_faixa(gold_sintetica):
    assert len(dados.ler_indicadores("MG")) == 6
    com_faixa = dados.ler_indicadores("MG", None, 100000, 500000)
    assert list(com_faixa["municipio_id"]) == [MG_A, MG_B, MG_SEM_DADOS]
    assert set(dados.ler_indicadores(regiao="NE")["municipio_id"]) == {BA_A}


def test_recortes_vem_da_gold(gold_sintetica):
    recortes = dados.ler_recortes()
    assert list(recortes.itertuples(index=False, name=None)) == [
        ("NE", "Nordeste", "BA"),
        ("SE", "Sudeste", "MG"),
        ("SE", "Sudeste", "SP"),
    ]


def test_pesos_vem_da_tabela(gold_sintetica):
    gold_sintetica.execute("UPDATE gold.pesos_ranking SET peso = 0.40 WHERE vertical = 'academia' AND criterio = 'dinamismo'")
    pesos = dados.ler_pesos()
    assert pesos.iloc[0].to_dict() == {"criterio": "dinamismo", "peso": 0.40}
    assert len(pesos) == 4


def test_posicoes_do_municipio(gold_sintetica):
    posicoes = dados.ler_posicoes_municipio(MG_A)
    assert list(posicoes["recorte_tipo"]) == ["uf", "regiao", "brasil"]
    assert posicoes.iloc[0][["posicao", "total_recorte"]].tolist() == [1, 2]
    assert dados.ler_posicoes_municipio(MG_SEM_DADOS).empty


def test_serie_e_percentis_do_municipio_como_radar_app(gold_sintetica):
    gold_sintetica.execute(
        "INSERT INTO gold.serie_municipio (municipio_id, ano, populacao, origem_populacao, base_populacao,"
        " pib_mil_reais, pib_per_capita, pib_pc_uf) VALUES"
        " (%s, 2023, 301000, 'interpolada', 'Censo 2022', 9030000, 30000, 25000),"
        " (%s, 2022, 300000, 'censo', 'Censo 2022', NULL, NULL, NULL)",
        (MG_A, MG_A),
    )
    serie = dados.ler_serie_municipio(MG_A)
    assert serie["ano"].tolist() == [2022, 2023]
    assert serie.iloc[1][["populacao", "origem_populacao", "pib_per_capita", "pib_pc_uf"]].tolist() == [301000, "interpolada", 30000.0, 25000.0]
    assert pd.isna(serie.iloc[0]["pib_per_capita"])  # ausente, nunca zero
    assert dados.ler_serie_municipio(MG_SEM_DADOS).empty
    percentis = dados.ler_percentis_municipio(MG_A)
    assert list(percentis["recorte_tipo"]) == ["uf", "regiao", "brasil"]
    assert percentis.iloc[0]["pctl_populacao"] > 0
    assert dados.ler_percentis_municipio(MG_SEM_DADOS).empty


def test_regiao_pib_alto_e_corte(gold_sintetica):
    regioes = dados.ler_regiao_pib_alto()
    assert list(regioes["regiao_nome"]) == ["Sudeste", "Nordeste"]
    corte = dados.ler_corte_pib_pc_alto()
    assert corte == {"corte_pib_per_capita": 40000.0, "ano_pib": 2023, "fonte_pib": "IBGE, tabela 5938, PIB 2023"}


def test_contexto_macro_ultimos_meses(gold_sintetica):
    macro = dados.ler_contexto_macro(24)
    assert len(macro) == 24
    assert macro["mes"].iloc[0] == date(2025, 1, 1)
    assert macro["mes"].iloc[-1] == date(2026, 12, 1)
    assert pd.isna(macro["ipca_mensal"].iloc[-1])  # mês sem IPCA divulgado: nulo, nunca zero
    assert len(dados.ler_contexto_macro(None)) == 36


def test_fontes_macro_como_radar_app(gold_sintetica):
    assert dados.ler_fontes_macro() == {
        "dolar": "BCB/SGS 10813",
        "ipca_12m": "IBGE 7060",
        "ipca_mensal": "IBGE 7060",
        "selic_meta": "BCB/SGS 432",
    }


def test_termometro(gold_sintetica):
    termometro = dados.ler_termometro()
    assert list(termometro.sinais["indicador"]) == ["selic", "ipca_12m", "dolar"]
    assert pd.isna(termometro.sinais["sinal"].iloc[1])
    assert termometro.veredito["veredito"] == "Expandir com cautela"


def test_frescor_e_execucoes(gold_sintetica):
    agora = datetime.now(UTC)  # a idade da "rodando" é medida pelo relógio do banco
    nova_execucao(gold_sintetica, "sucesso", agora - timedelta(days=3), agora - timedelta(days=3, minutes=-5))
    falha = nova_execucao(gold_sintetica, "falha", agora - timedelta(days=1), agora - timedelta(days=1, minutes=-1))
    nova_execucao(gold_sintetica, "rodando", agora)
    gold_sintetica.execute(
        "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status, detalhe)"
        " VALUES (%s, 'bronze', 'bcb_sgs', 'falha', 'selic_meta: url (status=500): erro')",
        (falha,),
    )
    gold_sintetica.execute(
        "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou)"
        " VALUES (%s, 'silver', 'ufs_27', true, true), (%s, 'silver', 'regioes_5', true, false)",
        (falha, falha),
    )

    frescor = dados.ler_frescor()
    assert frescor["ultimo_sucesso_em"] == agora - timedelta(days=3, minutes=-5)
    assert frescor["ultima_status"] == "falha"  # a "rodando" não conta

    # Um reprocessamento não traz dado novo (issue #142): o banner continua com a data e o aviso da coleta.
    nova_execucao(gold_sintetica, "sucesso", agora - timedelta(hours=1), agora, modo="sem_coleta")
    st.cache_data.clear()
    assert dados.ler_frescor() == frescor
    gold_sintetica.execute("DELETE FROM ops.execucao WHERE modo = 'sem_coleta'")

    execucoes = dados.ler_execucoes(10)
    assert list(execucoes["status"]) == ["rodando", "falha", "sucesso"]
    assert execucoes["duracao_s"].iloc[1] == 60.0
    assert list(dados.ler_etapas(falha)["tabela"]) == ["bcb_sgs"]
    assert list(dados.ler_checagens(falha)["checagem"]) == ["regioes_5", "ufs_27"]
    assert dados.ler_tamanho_banco() > 0


def test_execucao_travada_vira_falha_no_banner_e_travada_na_lista(gold_sintetica):
    agora = datetime.now(UTC)
    limite = timedelta(minutes=db.MINUTOS_EXECUCAO_TRAVADA)
    sucesso_em = agora - timedelta(days=1)
    nova_execucao(gold_sintetica, "sucesso", sucesso_em, sucesso_em)
    nova_execucao(gold_sintetica, "rodando", agora - limite + timedelta(minutes=5))

    assert list(dados.ler_execucoes()["status"]) == ["rodando", "sucesso"]
    assert dados.ler_frescor()["ultima_status"] == "sucesso"

    travada_em = agora - limite - timedelta(minutes=5)
    nova_execucao(gold_sintetica, "rodando", travada_em)
    st.cache_data.clear()

    assert list(dados.ler_execucoes()["status"]) == ["rodando", "travada", "sucesso"]
    frescor = dados.ler_frescor()
    assert (frescor["ultima_status"], frescor["ultima_iniciado_em"]) == ("falha", travada_em)
    assert pd.isna(frescor["ultima_finalizado_em"])
    assert frescor["ultimo_sucesso_em"] == sucesso_em


def test_resumo_ia_como_radar_app(gold_sintetica):
    assert dados.ler_resumo_ia("uf", "MG") is None  # sem resumo: None, não erro
    gold_sintetica.execute(
        "INSERT INTO gold.resumo_ia (recorte_tipo, recorte, texto, modelo, prompt_versao, entrada_hash, entrada)"
        " VALUES ('uf', 'MG', 'Texto.', 'm', '1', 'h', '{\"ranking\": [{\"nome\": \"Alfa\"}]}')"
    )
    st.cache_data.clear()
    resumo = dados.ler_resumo_ia("uf", "MG")
    assert resumo["texto"] == "Texto." and resumo["prompt_versao"] == "1"
    assert resumo["entrada"] == {"ranking": [{"nome": "Alfa"}]} and resumo["gerado_em"] is not None
    assert dados.ler_resumo_ia("uf", "SP") is None


def test_resumo_ia_e_parametrizado(consultas):
    dados.ler_resumo_ia("uf", "MG'; DROP TABLE gold.resumo_ia; --")
    sql, params = consultas[-1]
    assert sql == dados.SQL_RESUMO_IA and "DROP" not in sql
    assert params == {"recorte_tipo": "uf", "recorte": "MG'; DROP TABLE gold.resumo_ia; --"}
