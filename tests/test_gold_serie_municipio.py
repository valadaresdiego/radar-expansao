"""Testes de gold.serie_municipio e da regra única de população do ano (issue #39, spec.md §3.4, §5.2).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim. Usam a silver
sintética de ``tests/apoio.py`` (A: estimativa 2020, Censo 2022, estimativas 2024–2026, PIB 2020 e 2023;
2023 não tem estimativa nem Censo, então a população é interpolada: 100.000 × √1,0201 = 101.000).
"""

from decimal import Decimal

import pytest

from src.transformacao import runner
from tests.apoio import A, B, C, E, SEM_DADOS, carregar_silver_sintetica, gravar_fatos, nova_execucao

pytestmark = pytest.mark.integracao

PASTA_GOLD = "20_gold"


def executar_gold(conn, execucao_id=None):
    params = {"execucao_id": execucao_id} if execucao_id else {}
    return runner.executar_pasta(conn, PASTA_GOLD, params)


def serie(conn, municipio_id) -> dict:
    cur = conn.execute("SELECT * FROM gold.serie_municipio WHERE municipio_id = %s ORDER BY ano", (municipio_id,))
    nomes = [c.name for c in cur.description]
    return {l[nomes.index("ano")]: dict(zip(nomes, l)) for l in cur.fetchall()}


def montar_gold(conn):
    executar_gold(conn)
    return conn


CENARIOS = {"silver_sintetica": carregar_silver_sintetica, "gold": montar_gold}


@pytest.fixture
def conn_teste(pilha_de_cenarios, request):
    """Uma conexão para o módulo: os cenários que o teste pede, mais um savepoint só dele."""
    with pilha_de_cenarios.isolar(CENARIOS, request.fixturenames) as conn:
        yield conn


@pytest.fixture
def silver_sintetica(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("silver_sintetica")


@pytest.fixture
def gold(silver_sintetica, pilha_de_cenarios):
    return pilha_de_cenarios.valor("gold")


def test_serie_do_municipio_tem_estimativa_censo_e_ano_interpolado(gold):
    s = serie(gold, A)
    assert list(s) == [2020, 2022, 2023, 2024, 2025, 2026]
    assert [(a, s[a]["populacao"], s[a]["origem_populacao"]) for a in s] == [
        (2020, 95000, "estimativa"),
        (2022, 100000, "censo"),
        (2023, 101000, "interpolada"),
        (2024, 102010, "estimativa"),
        (2025, 103030, "estimativa"),
        (2026, 104060, "estimativa"),
    ]
    assert (s[2020]["pib_mil_reais"], s[2020]["pib_per_capita"]) == (Decimal("1425000.00"), Decimal("15000.00"))
    assert (s[2023]["pib_mil_reais"], s[2023]["pib_per_capita"]) == (Decimal("2020000.00"), Decimal("20000.00"))
    # anos sem PIB: PIB e PIB per capita NULL, nunca zero
    assert (s[2022]["pib_mil_reais"], s[2022]["pib_per_capita"], s[2026]["pib_per_capita"]) == (None, None, None)


def test_base_metodologica_marca_a_quebra_do_censo(gold):
    s = serie(gold, A)
    assert s[2020]["base_populacao"] == "projeção anterior ao Censo 2022"
    assert s[2022]["base_populacao"] == s[2024]["base_populacao"] == "Censo 2022"


def test_pib_per_capita_do_ultimo_ano_bate_com_indicadores_municipio(gold):
    linhas = gold.execute(
        "SELECT i.municipio_id, i.pib_per_capita, s.pib_per_capita, i.pib_pc_uf, s.pib_pc_uf"
        " FROM gold.indicadores_municipio AS i"
        " LEFT JOIN gold.serie_municipio AS s ON s.municipio_id = i.municipio_id AND s.ano = i.ano_pib"
    ).fetchall()
    assert {l[0] for l in linhas} == {A, B, C, SEM_DADOS, E}
    for municipio_id, pc_ind, pc_serie, uf_ind, uf_serie in linhas:
        assert pc_serie == pc_ind, municipio_id
        if pc_ind is not None:
            assert uf_serie == uf_ind, municipio_id
    assert gold.execute(
        "SELECT pib_per_capita, pib_pc_uf FROM gold.serie_municipio WHERE municipio_id = %s AND ano = 2023", (C,)
    ).fetchone() == (Decimal("31622.78"), Decimal("18355.78"))


def test_media_da_uf_por_ano_e_ponderada(gold):
    # 2020 em MG: (1.425.000 + 400.000 + 420.000) × 1000 / (95.000 + 50.000 + 21.000)
    pc_2020 = gold.execute(
        "SELECT DISTINCT pib_pc_uf FROM gold.serie_municipio WHERE municipio_id IN (%s, %s, %s) AND ano = 2020",
        (A, B, C),
    ).fetchall()
    assert pc_2020 == [(Decimal("13524.10"),)]


def test_valores_ausentes_ficam_null(silver_sintetica):
    conn = silver_sintetica
    gravar_fatos(conn, [(SEM_DADOS, 2023, "pib", 100000)])  # PIB sem população em 2023 (sem Censo)
    executar_gold(conn)
    s = serie(conn, SEM_DADOS)
    assert s[2023]["populacao"] is None and s[2023]["origem_populacao"] is None
    assert (s[2023]["pib_mil_reais"], s[2023]["pib_per_capita"], s[2023]["pib_pc_uf"]) == (Decimal("100000.00"), None, Decimal("10000.00"))
    assert 2024 not in s  # estimativa NULL da fonte e sem PIB: sem linha
    assert (s[2025]["populacao"], s[2026]["populacao"]) == (5000, 5200)


def test_reexecucao_reconstroi_sem_duplicar(gold):
    sql = "SELECT municipio_id, ano, populacao, origem_populacao, base_populacao, pib_mil_reais, pib_per_capita, pib_pc_uf FROM gold.serie_municipio ORDER BY 1, 2"
    antes = gold.execute(sql).fetchall()
    executar_gold(gold)
    assert gold.execute(sql).fetchall() == antes
    assert len(antes) > 0


def test_etapa_serie_municipio_registrada_em_ops(silver_sintetica):
    conn = silver_sintetica
    execucao_id = nova_execucao(conn)
    executar_gold(conn, execucao_id)
    linhas, nulos = conn.execute(
        "SELECT linhas_inseridas, nulos FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'gold' AND tabela = 'serie_municipio'",
        (execucao_id,),
    ).fetchone()
    assert linhas == conn.execute("SELECT count(*) FROM gold.serie_municipio").fetchone()[0]
    assert set(nulos) == {"populacao", "pib_mil_reais", "pib_per_capita"}


def test_radar_app_le_a_serie(gold):
    with gold.transaction():
        gold.execute("SET LOCAL ROLE radar_app")
        total = gold.execute("SELECT count(*) FROM gold.serie_municipio").fetchone()[0]
        gold.execute("RESET ROLE")
    assert total > 0
