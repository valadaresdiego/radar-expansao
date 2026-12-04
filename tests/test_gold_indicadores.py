"""Testes de gold.indicadores_municipio e gold.vw_regiao_pib_alto (issue #18, spec.md §3.4, §5.1, §5.2).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.

Dados sintéticos gravados direto na silver (5 municípios, 2 UFs). Valores conferidos à mão:

- A (3100001, MG): Censo 2022 = 100.000; est. 2024 = 102.010 → pop(2023) = 100.000 × √1,0201 = 101.000.
  PIB 2023 = 2.020.000 mil → PIB pc = 2.020.000.000 / 101.000 = 20.000,00.
  PIB 2020 = 1.425.000 mil e est. 2020 = 95.000 → PIB pc 2020 = 15.000,00.
  IPCA: 0% em todos os meses, menos 10% em jul/2020 e 10% em jul/2023.
  I(2020) = (6 × 1 + 6 × 1,1) / 12 = 1,05; I(2023) = (6 × 1,1 + 6 × 1,21) / 12 = 1,155; I(2023)/I(2020) = 1,1.
  Dinamismo = ((20.000 / (15.000 × 1,1))^(1/3) − 1) × 100 = 6,6225.
  CAGR = ((104.060 / 100.000)^(1/4) − 1) × 100 = 0,9999.
- C (3100003, MG): população cai; pop(2023) = 20.000 × √0,9 = 18.973,666 → PIB pc = 31.622,78.
- PIB pc da UF MG = (2.020.000 + 500.000 + 600.000) × 1000 / (101.000 + 50.000 + 18.973,666) = 18.355,78.
- P75 nacional de {10.000; 10.000; 20.000; 31.622,78} = 20.000 + 0,25 × 11.622,78 = 22.905,70 → só C.
- 5101837 (MT): sem Censo e sem PIB, como Boa Esperança do Norte.
- E (5100002, MT): único da UF com PIB → PIB pc = média da UF → acima_media_uf = false (> estrito).
"""

from datetime import date
from decimal import Decimal

import pytest

from src.transformacao import runner
from tests.test_silver_fatos import gravar_agregado, gravar_localidades_de, nova_execucao, series

pytestmark = pytest.mark.integracao

PASTA_GOLD = "20_gold"
ARQUIVO_CALENDARIO = runner.PASTA_SQL / "10_silver" / "01_dim_calendario.sql"

A, B, C, SEM_DADOS, E = "3100001", "3100002", "3100003", "5101837", "5100002"

REGIOES = [(3, "SE", "Sudeste"), (5, "CO", "Centro-Oeste")]
UFS = [(31, "MG", "Minas Gerais", 3), (51, "MT", "Mato Grosso", 5)]
MUNICIPIOS = [
    (A, "Alfa", 31),
    (B, "Beta", 31),
    (C, "Gama", 31),
    (SEM_DADOS, "Boa Esperança do Norte", 51),
    (E, "Épsilon", 51),
]
# (municipio_id, ano, indicador, valor); None = a fonte trouxe "..."
FATOS = [
    (A, 2022, "populacao_censo", 100000), (A, 2020, "populacao_estimada", 95000),
    (A, 2024, "populacao_estimada", 102010), (A, 2025, "populacao_estimada", 103030),
    (A, 2026, "populacao_estimada", 104060), (A, 2020, "pib", 1425000), (A, 2023, "pib", 2020000),
    (B, 2022, "populacao_censo", 50000), (B, 2020, "populacao_estimada", 50000),
    (B, 2024, "populacao_estimada", 50000), (B, 2026, "populacao_estimada", 50000),
    (B, 2020, "pib", 400000), (B, 2023, "pib", 500000),
    (C, 2022, "populacao_censo", 20000), (C, 2020, "populacao_estimada", 21000),
    (C, 2024, "populacao_estimada", 18000), (C, 2026, "populacao_estimada", 17000),
    (C, 2020, "pib", 420000), (C, 2023, "pib", 600000),
    (SEM_DADOS, 2024, "populacao_estimada", None), (SEM_DADOS, 2025, "populacao_estimada", 5000),
    (SEM_DADOS, 2026, "populacao_estimada", 5200),
    (E, 2022, "populacao_censo", 30000), (E, 2020, "populacao_estimada", 29000),
    (E, 2024, "populacao_estimada", 30000), (E, 2026, "populacao_estimada", 31000),
    (E, 2020, "pib", 290000), (E, 2023, "pib", 300000),
]


def meses(ano_inicio: int, ano_fim: int) -> list[date]:
    return [date(a, m, 1) for a in range(ano_inicio, ano_fim + 1) for m in range(1, 13)]


# 2020-01 a 2023-12, tudo 0% menos jul/2020 e jul/2023 (10%); 2024 parcial (3 meses), fora da janela.
IPCA = {d: Decimal(10) if (d.month == 7 and d.year in (2020, 2023)) else Decimal(0) for d in meses(2020, 2023)}
IPCA |= {date(2024, m, 1): Decimal(1) for m in (1, 2, 3)}


def gravar_fatos(conn, fatos) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
            " VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (municipio_id, ano, indicador) DO UPDATE SET valor = EXCLUDED.valor",
            fatos,
        )


def gravar_ipca(conn, valores: dict) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES ('ipca_mensal', %s, %s)"
            " ON CONFLICT (indicador, data) DO UPDATE SET valor = EXCLUDED.valor",
            list(valores.items()),
        )


def executar_gold(conn, execucao_id=None):
    params = {"execucao_id": execucao_id} if execucao_id else {}
    return runner.executar_pasta(conn, PASTA_GOLD, params)


def ler(conn, municipio_id) -> dict:
    cur = conn.execute("SELECT * FROM gold.indicadores_municipio WHERE municipio_id = %s", (municipio_id,))
    linha = cur.fetchone()
    assert linha is not None, f"{municipio_id} não está na gold"
    return dict(zip([c.name for c in cur.description], linha))


def coluna(conn, nome) -> dict:
    return dict(conn.execute(f"SELECT municipio_id, {nome} FROM gold.indicadores_municipio").fetchall())


@pytest.fixture
def silver_sintetica(conn_teste):
    """Calendário, dimensões, fatos e IPCA sintéticos na silver (banco de teste com silver vazia)."""
    if conn_teste.execute("SELECT count(*) FROM silver.dim_municipio").fetchone()[0]:
        pytest.skip("silver.dim_municipio do banco de teste não está vazia")
    conn_teste.execute(ARQUIVO_CALENDARIO.read_text(encoding="utf-8"))
    with conn_teste.cursor() as cur:
        cur.executemany("INSERT INTO silver.dim_regiao VALUES (%s, %s, %s)", REGIOES)
        cur.executemany("INSERT INTO silver.dim_uf VALUES (%s, %s, %s, %s)", UFS)
        cur.executemany("INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES (%s, %s, %s)", MUNICIPIOS)
    gravar_fatos(conn_teste, FATOS)
    gravar_ipca(conn_teste, IPCA)
    return conn_teste


@pytest.fixture
def gold(silver_sintetica):
    executar_gold(silver_sintetica)
    return silver_sintetica


# --- estrutura ---------------------------------------------------------------------------------

def test_arquivo_e_o_primeiro_da_gold():
    assert [p.name for p in runner.listar_arquivos(PASTA_GOLD)][0] == "01_indicadores_municipio.sql"


def test_uma_linha_por_municipio_inclusive_sem_dados(gold):
    total = gold.execute("SELECT count(*) FROM gold.indicadores_municipio").fetchone()[0]
    assert total == gold.execute("SELECT count(*) FROM silver.dim_municipio").fetchone()[0] == len(MUNICIPIOS)


def test_dimensoes_desnormalizadas(gold):
    linha = ler(gold, E)
    assert (linha["nome"], linha["uf_sigla"], linha["regiao_sigla"], linha["regiao_nome"]) == (
        "Épsilon", "MT", "CO", "Centro-Oeste",
    )


def test_reexecucao_reconstroi_sem_duplicar(gold):
    antes = gold.execute("SELECT * FROM gold.indicadores_municipio ORDER BY 1").fetchall()
    executar_gold(gold)
    depois = gold.execute("SELECT * FROM gold.indicadores_municipio ORDER BY 1").fetchall()
    sem_instante = lambda linhas: [l[:-1] for l in linhas]  # noqa: E731 (atualizado_em é a última)
    assert sem_instante(depois) == sem_instante(antes)


# --- população e CAGR ------------------------------------------------------------------------

def test_populacao_e_a_estimativa_do_maior_ano(gold):
    assert coluna(gold, "populacao") == {A: 104060, B: 50000, C: 17000, SEM_DADOS: 5200, E: 31000}
    linha = ler(gold, A)
    assert linha["ano_populacao"] == 2026
    assert linha["fonte_populacao"] == "IBGE, tabela 6579, estimativa 2026"


def test_cagr_entre_censo_e_ultima_estimativa(gold):
    assert coluna(gold, "cagr_pop_pct") == {
        A: Decimal("0.9999"), B: Decimal("0.0000"), C: Decimal("-3.9815"), SEM_DADOS: None, E: Decimal("0.8231"),
    }
    assert ler(gold, A)["janela_pop"] == "Censo 2022 → 2026"


# --- PIB per capita -------------------------------------------------------------------------

def test_pib_per_capita_usa_populacao_interpolada_de_2023(gold):
    assert coluna(gold, "pib_per_capita") == {
        A: Decimal("20000.00"), B: Decimal("10000.00"), C: Decimal("31622.78"), SEM_DADOS: None, E: Decimal("10000.00"),
    }
    linha = ler(gold, A)
    assert (linha["pib_mil_reais"], linha["ano_pib"]) == (Decimal("2020000.00"), 2023)
    assert linha["fonte_pib"] == "IBGE, tabela 5938, PIB 2023"


def test_pib_no_ano_do_censo_usa_o_censo(silver_sintetica):
    conn = silver_sintetica
    conn.execute("DELETE FROM silver.fato_indicador_municipal WHERE indicador = 'pib' AND ano = 2023")
    gravar_fatos(conn, [(A, 2022, "pib", 1900000)])
    executar_gold(conn)
    linha = ler(conn, A)
    assert (linha["ano_pib"], linha["pib_per_capita"]) == (2022, Decimal("19000.00"))  # 1.900.000.000 / 100.000
    assert linha["cresc_real_pib_pc_pct"] is None  # N − 3 = 2019: sem PIB nem IPCA
    assert linha["janela_pib"] == "2019 → 2022"


# --- dinamismo ------------------------------------------------------------------------------

def test_dinamismo_deflacionado_pelo_ipca(gold):
    assert coluna(gold, "cresc_real_pib_pc_pct") == {
        A: Decimal("6.6225"), B: Decimal("4.3532"), C: Decimal("12.8563"), SEM_DADOS: None, E: Decimal("-3.1271"),
    }
    assert ler(gold, A)["janela_pib"] == "2020 → 2023"


@pytest.mark.parametrize(
    "estragar",
    [
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'ipca_mensal' AND data = '2023-12-01'",
        "UPDATE silver.fato_indicador_macro SET valor = NULL WHERE indicador = 'ipca_mensal' AND data = '2021-05-01'",
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'ipca_mensal' AND data = '2020-01-01'",
    ],
    ids=["falta-mes-de-N", "mes-nulo-no-meio", "falta-mes-de-N-3"],
)
def test_ipca_incompleto_deixa_dinamismo_nulo(silver_sintetica, estragar):
    conn = silver_sintetica
    conn.execute(estragar)
    executar_gold(conn)
    assert set(coluna(conn, "cresc_real_pib_pc_pct").values()) == {None}
    linha = ler(conn, A)
    assert linha["pib_per_capita"] == Decimal("20000.00")  # o resto não muda
    assert linha["dados_suficientes"] is False
    assert linha["motivo_exclusao"] == "IPCA incompleto entre 2020 e 2023"


# --- média da UF, P75 e view M5 -------------------------------------------------------------

def test_media_da_uf_e_ponderada(gold):
    assert coluna(gold, "pib_pc_uf") == {
        A: Decimal("18355.78"), B: Decimal("18355.78"), C: Decimal("18355.78"),
        SEM_DADOS: Decimal("10000.00"), E: Decimal("10000.00"),
    }
    assert coluna(gold, "acima_media_uf") == {A: True, B: False, C: True, SEM_DADOS: None, E: False}


def test_pib_pc_alto_e_o_p75_nacional(gold):
    assert coluna(gold, "pib_pc_alto") == {A: False, B: False, C: True, SEM_DADOS: None, E: False}


def test_view_regiao_pib_alto(gold):
    linhas = gold.execute(
        "SELECT regiao_nome, municipios, municipios_pib_pc_alto, pct_pib_pc_alto"
        " FROM gold.vw_regiao_pib_alto ORDER BY regiao_nome"
    ).fetchall()
    # Centro-Oeste: 5101837 não tem PIB per capita e fica fora do denominador.
    assert linhas == [("Centro-Oeste", 1, 0, Decimal("0.00")), ("Sudeste", 3, 1, Decimal("33.33"))]


# --- elegibilidade -------------------------------------------------------------------------

def test_municipio_sem_censo_e_sem_pib_fica_insuficiente_com_motivo(gold):
    linha = ler(gold, SEM_DADOS)
    assert linha["dados_suficientes"] is False
    assert linha["motivo_exclusao"] == "sem Censo 2022; sem PIB 2023; sem PIB 2020"
    assert (linha["populacao"], linha["pib_per_capita"], linha["cagr_pop_pct"]) == (5200, None, None)


def test_municipios_completos_sao_suficientes_sem_motivo(gold):
    assert coluna(gold, "dados_suficientes") == {A: True, B: True, C: True, SEM_DADOS: False, E: True}
    assert {k for k, v in coluna(gold, "motivo_exclusao").items() if v is not None} == {SEM_DADOS}


# --- nenhum ano fixo ------------------------------------------------------------------------

def test_anos_deslocados_seguem_coerentes(silver_sintetica):
    """PIB até 2024 e estimativa 2027: janelas, fontes e fórmulas andam sozinhas."""
    conn = silver_sintetica
    gravar_fatos(conn, [
        (A, 2021, "populacao_estimada", 96000), (A, 2021, "pib", 1536000),  # PIB pc 2021 = 16.000
        (A, 2024, "pib", 2244220),  # PIB pc 2024 = 2.244.220.000 / 102.010 = 22.000
        (A, 2027, "populacao_estimada", 105000),
    ])
    # 2024 inteiro a 0%: I(2024)/I(2021) = 1,21 / 1,1 = 1,1. Mês nulo antes da janela (2020) não afeta.
    gravar_ipca(conn, {d: Decimal(0) for d in meses(2024, 2024)} | {date(2020, 3, 1): None})
    executar_gold(conn)

    linha = ler(conn, A)
    assert (linha["ano_populacao"], linha["populacao"], linha["ano_pib"]) == (2027, 105000, 2024)
    assert linha["cagr_pop_pct"] == Decimal("0.9806")  # (1,05^(1/5) − 1) × 100
    assert linha["pib_per_capita"] == Decimal("22000.00")
    assert linha["cresc_real_pib_pc_pct"] == Decimal("7.7217")  # ((22.000 / (16.000 × 1,1))^(1/3) − 1) × 100
    assert (linha["janela_pop"], linha["janela_pib"]) == ("Censo 2022 → 2027", "2021 → 2024")
    assert linha["fonte_populacao"] == "IBGE, tabela 6579, estimativa 2027"
    assert linha["fonte_pib"] == "IBGE, tabela 5938, PIB 2024"
    assert linha["dados_suficientes"] is True

    # B não tem estimativa 2027: fica NULL, sem cair na de 2026.
    linha_b = ler(conn, B)
    assert (linha_b["populacao"], linha_b["ano_populacao"]) == (None, 2027)
    assert linha_b["motivo_exclusao"].split("; ")[:3] == [
        "sem estimativa de população 2027", "sem PIB 2024", "sem PIB 2021",
    ]


# --- ops ------------------------------------------------------------------------------------

def test_etapa_gravada_com_execucao_id(silver_sintetica):
    execucao_id = nova_execucao(silver_sintetica)
    executar_gold(silver_sintetica, execucao_id)
    etapa = silver_sintetica.execute(
        "SELECT status, linhas_inseridas, nulos FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'gold' AND tabela = 'indicadores_municipio'",
        (execucao_id,),
    ).fetchall()
    assert etapa == [(
        "sucesso", 5,
        {"populacao": 0, "pib_per_capita": 1, "cagr_pop_pct": 1, "cresc_real_pib_pc_pct": 1},
    )]


def test_sem_execucao_id_nao_grava_etapa(silver_sintetica):
    sql = "SELECT count(*) FROM ops.execucao_etapa WHERE tabela = 'indicadores_municipio'"
    antes = silver_sintetica.execute(sql).fetchone()[0]
    executar_gold(silver_sintetica)
    assert silver_sintetica.execute(sql).fetchone()[0] == antes


def test_silver_sem_fatos_nao_quebra(silver_sintetica):
    conn = silver_sintetica
    conn.execute("DELETE FROM silver.fato_indicador_municipal")
    conn.execute("DELETE FROM silver.fato_indicador_macro")
    executar_gold(conn)
    assert coluna(conn, "dados_suficientes") == {m[0]: False for m in MUNICIPIOS}
    assert set(coluna(conn, "motivo_exclusao").values()) == {"sem estimativa de população; sem Censo; sem PIB"}


# --- conferência com a fonte (PRD §12) -------------------------------------------------------

def test_top10_populosos_de_mg_igual_ao_ibge(conn_teste, carregar_fixture):
    """Caminho real: fixture do IBGE → bronze → 10_silver → 20_gold, comparado com o próprio JSON."""
    if conn_teste.execute("SELECT count(*) FROM silver.dim_municipio").fetchone()[0]:
        pytest.skip("silver.dim_municipio do banco de teste não está vazia")
    pop, censo, pib = (carregar_fixture(n) for n in ("ibge_6579_mg", "ibge_4709_mg", "ibge_5938_mg"))
    gravar_localidades_de(conn_teste, pop)
    gravar_agregado(conn_teste, pop, 6579, 9324, uf_id=31)
    gravar_agregado(conn_teste, censo, 4709, 93, uf_id=31)
    gravar_agregado(conn_teste, pib, 5938, 37, uf_id=31)
    runner.executar_pasta(conn_teste, "10_silver")
    executar_gold(conn_teste)

    ultimo_ano = max(p for s in series(pop) for p in s["serie"])
    esperado = sorted(series(pop), key=lambda s: -int(s["serie"][ultimo_ano]))[:10]
    obtido = conn_teste.execute(
        "SELECT municipio_id, populacao FROM gold.indicadores_municipio"
        " WHERE uf_sigla = 'MG' ORDER BY populacao DESC NULLS LAST LIMIT 10"
    ).fetchall()
    assert obtido == [(s["localidade"]["id"], int(s["serie"][ultimo_ano])) for s in esperado]
    assert obtido[0][0] == "3106200"  # Belo Horizonte
    assert conn_teste.execute("SELECT count(*) FROM gold.indicadores_municipio").fetchone()[0] == 853
    # PIB pc de 2023 calculado para MG (com a população de 2023 interpolada); dinamismo sem IPCA = NULL.
    com_pc = conn_teste.execute(
        "SELECT count(pib_per_capita), count(cresc_real_pib_pc_pct) FROM gold.indicadores_municipio"
    ).fetchone()
    assert com_pc == (853, 0)
