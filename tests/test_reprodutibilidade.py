"""Reprodutibilidade do ranking (PRD §12; issue #35): mesmos dados de entrada → ranking idêntico.

Caminho real: fixtures do IBGE e do BCB → bronze → ``10_silver`` → ``20_gold`` (com PIB 2020 e IPCA
2020–2023 sintéticos na silver, que as fixtures não trazem; ver ``completar_silver``). A impressão digital é
o ``md5`` de ``gold.ranking_expansao`` inteira (todos os recortes, todas as colunas de nota, na ordem
``recorte_tipo, recorte, posicao``), a mesma consulta usada para conferir produção (spec.md §12).

Dois cenários:
- rodar a gold de novo sobre a mesma silver;
- carregar a mesma bronze em ordem inversa (partições gravadas ao contrário e séries do JSON
  invertidas). É a forma mais comum de um ranking deixar de ser reprodutível: empates resolvidos pela
  ordem física das linhas.

Roda contra ``TEST_DB_URL``, numa transação desfeita no fim (cada cenário num savepoint próprio).
"""

import copy

import pytest

from src.transformacao import runner
from tests.apoio import (
    BOA_ESPERANCA,
    DATA_REFERENCIA,
    IPCA,
    gravar_agregado,
    gravar_bcb,
    gravar_ipca,
    gravar_ipca_silver,
    gravar_localidades_de,
    ler_fixture,
    nova_execucao,
)

pytestmark = pytest.mark.integracao

SQL_IMPRESSAO_DIGITAL = """
SELECT count(*),
       count(DISTINCT (recorte_tipo, recorte)),
       md5(string_agg(r::text, ';' ORDER BY recorte_tipo, recorte, posicao, municipio_id))
FROM (
    SELECT recorte_tipo, recorte, posicao, municipio_id, score,
           pctl_populacao, pctl_pib_pc, pctl_cresc_pop, pctl_dinamismo,
           contrib_populacao, contrib_pib_pc, contrib_cresc_pop, contrib_dinamismo
    FROM gold.ranking_expansao
) r
"""


def inverter_series(payload: list) -> list:
    """Mesmo conteúdo, ordem inversa: variáveis, resultados e séries de trás para frente."""
    invertido = copy.deepcopy(payload)[::-1]
    for variavel in invertido:
        variavel["resultados"] = variavel["resultados"][::-1]
        for resultado in variavel["resultados"]:
            resultado["series"] = resultado["series"][::-1]
    return invertido


def carregar_e_montar(conn, invertido: bool = False) -> None:
    """Bronze com as fixtures reais (MG, MT e macro), ``10_silver`` e ``20_gold``."""
    pop_mg, pop_mt = ler_fixture("ibge_6579_mg"), ler_fixture("ibge_6579_5101837")
    censo_mg, pib_mg = ler_fixture("ibge_4709_mg"), ler_fixture("ibge_5938_mg")
    ipca63, ipca2265 = ler_fixture("ibge_7060_br"), ler_fixture("ibge_7060_2265_br")
    selic, dolar = ler_fixture("bcb_432"), ler_fixture("bcb_10813")

    gravacoes = [
        lambda p: gravar_localidades_de(conn, p["pop_mg"], p["pop_mt"]),
        lambda p: gravar_agregado(conn, p["pop_mg"], 6579, 9324, uf_id=31),
        lambda p: gravar_agregado(conn, p["pop_mt"], 6579, 9324, uf_id=51, localidades=f"N6[{BOA_ESPERANCA}]"),
        lambda p: gravar_agregado(conn, p["censo_mg"], 4709, 93, uf_id=31),
        lambda p: gravar_agregado(conn, p["pib_mg"], 5938, 37, uf_id=31),
        lambda p: gravar_ipca(conn, p["ipca63"], 63),
        lambda p: gravar_ipca(conn, p["ipca2265"], 2265),
        lambda p: gravar_bcb(conn, p["selic"], 432),
        lambda p: gravar_bcb(conn, p["dolar"], 10813),
    ]
    payloads = {
        "pop_mg": pop_mg, "pop_mt": pop_mt, "censo_mg": censo_mg, "pib_mg": pib_mg,
        "ipca63": ipca63, "ipca2265": ipca2265, "selic": selic, "dolar": dolar,
    }
    if invertido:
        gravacoes = gravacoes[::-1]
        ibge = ("pop_mg", "pop_mt", "censo_mg", "pib_mg", "ipca63", "ipca2265")
        payloads = {k: inverter_series(v) if k in ibge else v[::-1] for k, v in payloads.items()}
    for gravar in gravacoes:
        gravar(payloads)

    params = {"execucao_id": nova_execucao(conn), "data_referencia": DATA_REFERENCIA}
    runner.executar_pasta(conn, "10_silver", params)
    completar_silver(conn)
    runner.executar_pasta(conn, "20_gold", params)


def completar_silver(conn) -> None:
    """O que as fixtures não trazem e o dinamismo exige: população e PIB de 2020 e IPCA mensal 2020–2023.

    Sem isso nenhum município é elegível e o ranking sai vazio. Fatores determinísticos pelo código
    do município: população 2020 = Censo 2022 × 0,95 a 1,01; PIB 2020 = PIB 2023 × 0,70 a 1,00 (repete a
    cada 31 códigos, o que também cria empates de dinamismo). O resto (estimativas 2024–2026, Censo,
    PIB 2023) é o dado real.
    """
    conn.execute(
        "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
        " SELECT municipio_id, 2020, 'populacao_estimada', round(valor * (0.95 + (municipio_id::int % 7) / 100.0))"
        " FROM silver.fato_indicador_municipal"
        " WHERE indicador = 'populacao_censo' AND ano = 2022 AND valor IS NOT NULL"
        " ON CONFLICT (municipio_id, ano, indicador) DO NOTHING"
    )
    conn.execute(
        "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
        " SELECT municipio_id, 2020, 'pib', round(valor * (0.70 + (municipio_id::int % 31) / 100.0), 2)"
        " FROM silver.fato_indicador_municipal WHERE indicador = 'pib' AND ano = 2023 AND valor IS NOT NULL"
    )
    gravar_ipca_silver(conn, IPCA)
    # Issue #106: depois que o autovacuum vê a silver vazia (todo teste é desfeito), reltuples = 0 e o
    # planejador escolhe laços aninhados que não terminam. ANALYZE conta as linhas desta transação.
    conn.execute(
        "ANALYZE silver.dim_regiao, silver.dim_uf, silver.dim_municipio, silver.dim_calendario,"
        " silver.fato_indicador_municipal, silver.fato_indicador_macro"
    )


def impressao_digital(conn) -> tuple[int, int, str]:
    return conn.execute(SQL_IMPRESSAO_DIGITAL).fetchone()


@pytest.fixture
def conn_vazia(conn_teste):
    if conn_teste.execute("SELECT count(*) FROM silver.dim_municipio").fetchone()[0]:
        pytest.skip("silver.dim_municipio do banco de teste não está vazia")
    return conn_teste


def test_mesmos_dados_produzem_ranking_identico(conn_vazia):
    with conn_vazia.transaction(force_rollback=True):
        carregar_e_montar(conn_vazia)
        primeira = impressao_digital(conn_vazia)
        runner.executar_pasta(conn_vazia, "20_gold")  # nova execução da gold sobre a mesma silver
        segunda = impressao_digital(conn_vazia)

    with conn_vazia.transaction(force_rollback=True):
        carregar_e_montar(conn_vazia, invertido=True)
        invertida = impressao_digital(conn_vazia)

    linhas, recortes, _ = primeira
    assert linhas > 0 and recortes >= 3  # Brasil, Sudeste e MG, pelo menos: a comparação não é vazia
    assert segunda == primeira
    assert invertida == primeira


def test_impressao_digital_muda_quando_o_ranking_muda(conn_vazia):
    """Controle: a consulta enxerga uma diferença de uma só nota (senão o teste acima não provaria nada)."""
    carregar_e_montar(conn_vazia)
    antes = impressao_digital(conn_vazia)
    conn_vazia.execute(
        "UPDATE gold.ranking_expansao SET score = score + 0.01"
        " WHERE (recorte_tipo, recorte, posicao) = ('uf', 'MG', 1)"
    )
    assert impressao_digital(conn_vazia)[2] != antes[2]
