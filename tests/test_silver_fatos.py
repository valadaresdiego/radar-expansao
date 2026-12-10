"""Testes da carga de silver.fato_indicador_municipal (issue #14) e fato_indicador_macro (issue #15).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.
Fixtures reais: 6579, 4709 e 5938 de MG (853 municípios) e 6579 de 5101837 (Boa Esperança do
Norte, MT), que vem com ``"2024": "..."``. A bronze é gravada com o mesmo SQL do coletor;
a Localidades é montada a partir dos municípios das próprias fixtures (a fixture
``ibge_localidades_br`` não tem MG nem MT) e a pasta ``10_silver/`` roda inteira.
"""

import copy
from datetime import date
from decimal import Decimal

import pytest

from src.ingestao import particionador
from src.transformacao import runner
from tests.apoio import (
    ABADIA,
    BOA_ESPERANCA,
    DATA_REFERENCIA,
    carregar_macro,
    carregar_silver_ibge,
    gravar_agregado,
    gravar_bcb,
    gravar_localidades_de,
    ler_fixture,
    nova_execucao,
    series,
)

pytestmark = pytest.mark.integracao

PASTA = "10_silver"
TABELA = "fato_indicador_municipal"
TABELA_MACRO = "fato_indicador_macro"


def executar(conn, execucao_id=None):
    params = {"data_referencia": DATA_REFERENCIA}  # sem ela o calendário segue o relógio (issue #114)
    if execucao_id:
        params["execucao_id"] = execucao_id
    return runner.executar_pasta(conn, PASTA, params)


def etapa(conn, execucao_id, tabela=TABELA) -> tuple:
    """``(inseridas, atualizadas, descartadas, nulos)`` da etapa do fato nesta execução."""
    return conn.execute(
        "SELECT linhas_inseridas, linhas_atualizadas, linhas_descartadas, nulos"
        " FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'silver' AND tabela = %s AND status = 'sucesso'",
        (execucao_id, tabela),
    ).fetchone()


def contar(conn, where: str = "true", params=(), tabela=TABELA) -> int:
    return conn.execute(f"SELECT count(*) FROM silver.{tabela} WHERE {where}", params).fetchone()[0]


def valor(conn, municipio_id, ano, indicador):
    linha = conn.execute(
        f"SELECT valor FROM silver.{TABELA} WHERE municipio_id = %s AND ano = %s AND indicador = %s",
        (municipio_id, ano, indicador),
    ).fetchone()
    assert linha is not None, f"sem linha para {municipio_id}/{ano}/{indicador}"
    return linha[0]


def nulos(estimada=0, censo=0, pib=0) -> dict:
    return {"pib": pib, "populacao_censo": censo, "populacao_estimada": estimada}


def montar_ibge(conn):
    nomes = ("ibge_6579_mg", "ibge_6579_5101837", "ibge_4709_mg", "ibge_5938_mg")
    return carregar_silver_ibge(conn, *map(ler_fixture, nomes))


CENARIOS = {"carregado": montar_ibge, "macro": carregar_macro}


@pytest.fixture
def conn_teste(pilha_de_cenarios, request):
    """Uma conexão para o módulo: os cenários que o teste pede, mais um savepoint só dele."""
    with pilha_de_cenarios.isolar(CENARIOS, request.fixturenames) as conn:
        yield conn


@pytest.fixture
def carregado(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("carregado")


@pytest.fixture
def macro(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("macro")


def test_arquivo_roda_depois_das_dimensoes():
    nomes = [p.name for p in runner.listar_arquivos(PASTA)]
    assert nomes.index("11_fato_indicador_municipal.sql") > nomes.index("04_dim_municipio.sql")


def test_linhas_iguais_a_municipios_vezes_anos(conn_teste, pop_mg, censo_mg, pib_mg, carregado):
    for payload, indicador in ((pop_mg, "populacao_estimada"), (censo_mg, "populacao_censo"), (pib_mg, "pib")):
        municipios = {s["localidade"]["id"] for s in series(payload)}
        anos = {p for s in series(payload) for p in s["serie"]}
        esperado = len(municipios) * len(anos)
        assert contar(conn_teste, "indicador = %s AND municipio_id LIKE '31%%'", (indicador,)) == esperado
    assert contar(conn_teste, "indicador = 'populacao_estimada' AND municipio_id LIKE '31%%'") == 853 * 3


def test_valores_copiados_da_fixture(conn_teste, pop_mg, censo_mg, pib_mg, carregado):
    assert valor(conn_teste, ABADIA, 2024, "populacao_estimada") == 6365
    assert valor(conn_teste, ABADIA, 2022, "populacao_censo") == int(series(censo_mg)[0]["serie"]["2022"])
    assert valor(conn_teste, ABADIA, 2023, "pib") == int(series(pib_mg)[0]["serie"]["2023"])
    assert conn_teste.execute(
        f"SELECT data_referencia::text FROM silver.{TABELA}"
        " WHERE municipio_id = %s AND ano = 2024 AND indicador = 'populacao_estimada'",
        (ABADIA,),
    ).fetchone()[0] == "2024-01-01"


def test_boa_esperanca_2024_fica_nulo_e_nao_zero(conn_teste, carregado):
    assert valor(conn_teste, BOA_ESPERANCA, 2024, "populacao_estimada") is None
    assert valor(conn_teste, BOA_ESPERANCA, 2025, "populacao_estimada") == 5877
    assert valor(conn_teste, BOA_ESPERANCA, 2026, "populacao_estimada") == 5983


def test_nenhum_valor_zero(conn_teste, carregado):
    assert contar(conn_teste, "valor = 0 AND indicador IN ('populacao_estimada', 'populacao_censo', 'pib')") == 0


def test_primeira_execucao_registra_etapa(conn_teste, carregado):
    inseridas = 853 * 3 + 3 + 853 + 853
    assert etapa(conn_teste, carregado) == (inseridas, 0, 0, nulos(estimada=1))


def test_reexecucao_nao_altera_nada(conn_teste, carregado):
    def versoes():
        return conn_teste.execute(f"SELECT array_agg(ctid::text ORDER BY ctid) FROM silver.{TABELA}").fetchone()[0]

    antes = versoes()
    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert etapa(conn_teste, segunda) == (0, 0, 0, nulos(estimada=1))
    assert versoes() == antes  # nenhuma linha foi reescrita


def test_simbolos_do_ibge_viram_nulo(conn_teste, pop_mg, carregado):
    revisada = copy.deepcopy(pop_mg)
    alvos = series(revisada)[:3]
    for s, simbolo in zip(alvos, ["-", "X", ""]):
        s["serie"]["2024"] = simbolo
    gravar_agregado(conn_teste, revisada, 6579, 9324, uf_id=31)  # mesma partição, versão mais nova

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    for s in alvos:
        assert valor(conn_teste, s["localidade"]["id"], 2024, "populacao_estimada") is None
    assert etapa(conn_teste, segunda) == (0, 3, 0, nulos(estimada=4))


def test_pib_negativo_vira_nulo_e_entra_na_contagem(conn_teste, pib_mg, carregado):
    # Caso real: Guamaré (RN) tem PIB de -19046 mil reais em 2012 na 5938 (issue #67).
    revisada = copy.deepcopy(pib_mg)
    negativo, positivo = series(revisada)[:2]
    negativo["serie"]["2023"] = "-19046"
    gravar_agregado(conn_teste, revisada, 5938, 37, uf_id=31)  # mesma partição, versão mais nova

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert valor(conn_teste, negativo["localidade"]["id"], 2023, "pib") is None
    assert valor(conn_teste, positivo["localidade"]["id"], 2023, "pib") == int(positivo["serie"]["2023"])
    assert contar(conn_teste, "indicador = 'pib' AND valor < 0") == 0
    assert etapa(conn_teste, segunda) == (0, 1, 0, nulos(estimada=1, pib=1))


def test_valor_negativo_so_vira_nulo_no_pib(conn_teste, pop_mg, carregado):
    # A regra é só do PIB: população negativa chega à silver e a checagem valor_positivo a barra.
    revisada = copy.deepcopy(pop_mg)
    alvo = series(revisada)[0]
    alvo["serie"]["2024"] = "-5"
    gravar_agregado(conn_teste, revisada, 6579, 9324, uf_id=31)

    executar(conn_teste, nova_execucao(conn_teste))

    assert valor(conn_teste, alvo["localidade"]["id"], 2024, "populacao_estimada") == -5


def test_revisao_da_fonte_conta_como_atualizacao(conn_teste, pop_mg, carregado):
    revisada = copy.deepcopy(pop_mg)
    series(revisada)[0]["serie"]["2026"] = "7000"
    gravar_agregado(conn_teste, revisada, 6579, 9324, uf_id=31)

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert etapa(conn_teste, segunda)[:2] == (0, 1)
    assert valor(conn_teste, ABADIA, 2026, "populacao_estimada") == 7000


def test_particoes_sobrepostas_ficam_com_a_coleta_mais_recente(conn_teste, pop_mg, carregado):
    """Incremental (2025|2026) depois da carga completa (2024|2025|2026): mesma chave em duas partições."""
    incremental = copy.deepcopy(pop_mg)
    for s in series(incremental):
        del s["serie"]["2024"]
    series(incremental)[0]["serie"]["2025"] = "6400"
    gravar_agregado(conn_teste, incremental, 6579, 9324, uf_id=31, periodos="2025|2026")

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert valor(conn_teste, ABADIA, 2025, "populacao_estimada") == 6400
    assert valor(conn_teste, ABADIA, 2024, "populacao_estimada") == 6365  # só a partição antiga tem 2024
    assert contar(conn_teste, "indicador = 'populacao_estimada' AND municipio_id LIKE '31%%'") == 853 * 3
    assert etapa(conn_teste, segunda) == (0, 1, 0, nulos(estimada=1))


def test_municipio_fora_da_dimensao_e_descartado_e_contado(conn_teste, pop_mg):
    gravar_localidades_de(conn_teste, pop_mg, excluir={ABADIA})
    gravar_agregado(conn_teste, pop_mg, 6579, 9324, uf_id=31)
    execucao_id = nova_execucao(conn_teste)
    executar(conn_teste, execucao_id)

    assert contar(conn_teste, "municipio_id = %s", (ABADIA,)) == 0
    assert etapa(conn_teste, execucao_id) == (852 * 3, 0, 3, nulos())


def test_ipca_nao_entra_no_fato_municipal(conn_teste, carregar_fixture, carregado):
    antes = contar(conn_teste)
    ipca = carregar_fixture("ibge_7060_br")
    gravar_agregado(conn_teste, ipca, 7060, 63, localidades=particionador.LOCALIDADES_BRASIL)

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert contar(conn_teste) == antes
    assert contar(conn_teste, "indicador NOT IN ('populacao_estimada', 'populacao_censo', 'pib')") == 0
    assert etapa(conn_teste, segunda) == (0, 0, 0, nulos(estimada=1))


def test_sem_execucao_id_nao_grava_etapa(conn_teste, pop_mg):
    gravar_localidades_de(conn_teste, pop_mg)
    gravar_agregado(conn_teste, pop_mg, 6579, 9324, uf_id=31)
    total = "SELECT count(*) FROM ops.execucao_etapa WHERE tabela = %s"
    antes = conn_teste.execute(total, (TABELA,)).fetchone()[0]
    executar(conn_teste)
    assert conn_teste.execute(total, (TABELA,)).fetchone()[0] == antes
    assert contar(conn_teste) == 853 * 3


def test_bronze_vazia_nao_quebra(conn_teste):
    if conn_teste.execute("SELECT count(*) FROM bronze.ibge_agregados").fetchone()[0]:
        pytest.skip("bronze.ibge_agregados do banco de teste não está vazia")
    execucao_id = nova_execucao(conn_teste)
    executar(conn_teste, execucao_id)
    assert contar(conn_teste) == 0
    assert etapa(conn_teste, execucao_id) == (0, 0, 0, nulos())


# --- fato_indicador_macro (issue #15) -------------------------------------------------------

def etapa_macro(conn, execucao_id) -> tuple:
    return etapa(conn, execucao_id, TABELA_MACRO)


def contar_macro(conn, where: str = "true", params=()) -> int:
    return contar(conn, where, params, TABELA_MACRO)


def valor_macro(conn, indicador, data):
    linha = conn.execute(
        f"SELECT valor FROM silver.{TABELA_MACRO} WHERE indicador = %s AND data = %s",
        (indicador, data),
    ).fetchone()
    assert linha is not None, f"sem linha para {indicador}/{data}"
    return linha[0]


def nulos_macro(ipca_12m=0, ipca_mensal=0, selic_meta=0, dolar=0) -> dict:
    return {"dolar": dolar, "ipca_12m": ipca_12m, "ipca_mensal": ipca_mensal, "selic_meta": selic_meta}


def test_macro_roda_depois_do_municipal():
    nomes = [p.name for p in runner.listar_arquivos(PASTA)]
    assert nomes.index("12_fato_indicador_macro.sql") > nomes.index("11_fato_indicador_municipal.sql")


def test_ipca_mensal_uma_linha_por_mes_no_dia_1(conn_teste, macro):
    _, dados = macro
    periodos = list(series(dados["ipca63"])[0]["serie"])
    assert contar_macro(conn_teste, "indicador = 'ipca_mensal'") == len(periodos) == 10
    assert contar_macro(conn_teste, "indicador = 'ipca_mensal' AND extract(day FROM data) <> 1") == 0
    assert valor_macro(conn_teste, "ipca_mensal", date(2026, 1, 1)) == Decimal("0.33")


def test_ipca_negativo_e_preservado(conn_teste, macro):
    assert valor_macro(conn_teste, "ipca_mensal", date(2026, 8, 1)) == Decimal("-0.32")


def test_ipca_12m_reticencias_viram_nulo_e_entram_na_contagem(conn_teste, macro):
    execucao_id, dados = macro
    assert contar_macro(conn_teste, "indicador = 'ipca_12m'") == len(series(dados["ipca2265"])[0]["serie"]) == 12
    assert valor_macro(conn_teste, "ipca_12m", date(2020, 1, 1)) is None
    assert valor_macro(conn_teste, "ipca_12m", date(2020, 12, 1)) == Decimal("4.52")
    assert etapa_macro(conn_teste, execucao_id)[3] == nulos_macro(ipca_12m=11)


def test_bcb_uma_linha_por_data(conn_teste, macro):
    _, dados = macro
    assert contar_macro(conn_teste, "indicador = 'selic_meta'") == len(dados["selic"]) == 92
    assert contar_macro(conn_teste, "indicador = 'dolar'") == len(dados["dolar"]) == 62
    assert valor_macro(conn_teste, "selic_meta", date(2026, 9, 3)) == Decimal("14.00")
    assert valor_macro(conn_teste, "dolar", date(2026, 9, 3)) == Decimal("5.0956")


def test_nenhum_valor_macro_zero(conn_teste, macro):
    assert contar_macro(conn_teste, "valor = 0") == 0


def test_primeira_execucao_registra_etapa_macro(conn_teste, macro):
    execucao_id, _ = macro
    assert etapa_macro(conn_teste, execucao_id) == (10 + 12 + 92 + 62, 0, 0, nulos_macro(ipca_12m=11))


def test_reexecucao_macro_nao_altera_nada(conn_teste, macro):
    antes = conn_teste.execute(
        f"SELECT array_agg(ctid::text ORDER BY ctid) FROM silver.{TABELA_MACRO}"
    ).fetchone()[0]
    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)
    assert etapa_macro(conn_teste, segunda) == (0, 0, 0, nulos_macro(ipca_12m=11))
    depois = conn_teste.execute(
        f"SELECT array_agg(ctid::text ORDER BY ctid) FROM silver.{TABELA_MACRO}"
    ).fetchone()[0]
    assert depois == antes


def test_janelas_sobrepostas_ficam_com_a_coleta_mais_recente(conn_teste, macro):
    _, dados = macro
    total = contar_macro(conn_teste, "indicador = 'selic_meta'")
    janela = copy.deepcopy(dados["selic"][-5:])  # sobrepõe as 5 últimas datas
    janela[-1]["valor"] = "13.50"  # revisão só na última data
    gravar_bcb(conn_teste, janela, 432, data_inicial=date(2026, 11, 29), data_final=date(2026, 12, 3))

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert contar_macro(conn_teste, "indicador = 'selic_meta'") == total
    assert valor_macro(conn_teste, "selic_meta", date(2026, 12, 3)) == Decimal("13.50")
    assert etapa_macro(conn_teste, segunda)[:3] == (0, 1, 0)


def test_valor_vazio_ou_traco_do_bcb_vira_nulo(conn_teste, carregar_fixture):
    payload = copy.deepcopy(carregar_fixture("bcb_432"))[:3]
    payload[0]["valor"], payload[1]["valor"] = "", "-"
    gravar_bcb(conn_teste, payload, 432)
    execucao_id = nova_execucao(conn_teste)
    executar(conn_teste, execucao_id)

    assert valor_macro(conn_teste, "selic_meta", date(2026, 9, 3)) is None
    assert valor_macro(conn_teste, "selic_meta", date(2026, 9, 4)) is None
    assert contar_macro(conn_teste, "valor = 0") == 0
    assert etapa_macro(conn_teste, execucao_id) == (3, 0, 0, nulos_macro(selic_meta=2))


def test_data_fora_do_calendario_e_descartada_e_contada(conn_teste):
    payload = [{"data": "01/01/1999", "valor": "10.00"}, {"data": "03/09/2026", "valor": "14.00"}]
    gravar_bcb(conn_teste, payload, 432)
    execucao_id = nova_execucao(conn_teste)
    executar(conn_teste, execucao_id)

    assert contar_macro(conn_teste) == 1
    assert etapa_macro(conn_teste, execucao_id) == (1, 0, 1, nulos_macro())


def test_sem_execucao_id_nao_grava_etapa_macro(conn_teste, carregar_fixture):
    gravar_bcb(conn_teste, carregar_fixture("bcb_432"), 432)
    total = "SELECT count(*) FROM ops.execucao_etapa WHERE tabela = %s"
    antes = conn_teste.execute(total, (TABELA_MACRO,)).fetchone()[0]
    executar(conn_teste)
    assert conn_teste.execute(total, (TABELA_MACRO,)).fetchone()[0] == antes
    assert contar_macro(conn_teste) == 92


def test_indicadores_municipais_nao_entram_no_macro(conn_teste, macro, pop_mg):
    gravar_localidades_de(conn_teste, pop_mg)
    gravar_agregado(conn_teste, pop_mg, 6579, 9324, uf_id=31)
    antes = contar_macro(conn_teste)
    executar(conn_teste, nova_execucao(conn_teste))
    assert contar_macro(conn_teste) == antes
    assert contar_macro(conn_teste, "indicador NOT IN ('ipca_mensal', 'ipca_12m', 'selic_meta', 'dolar')") == 0


# --- estatísticas da silver (issue #106) ---


def test_estatisticas_rodam_depois_de_todas_as_cargas():
    nomes = [p.name for p in runner.listar_arquivos(PASTA)]
    assert nomes[-1] == "90_estatisticas.sql"


def test_estatisticas_da_silver_contam_as_linhas_da_carga(conn_teste, carregado, macro):
    """Toda tabela da silver sai da carga com ``reltuples`` igual às linhas que acabou de receber.

    Os testes são desfeitos, então o autovacuum acha a silver vazia e grava ``reltuples = 0``; sem o
    ANALYZE da carga, o planejador da gold estima 1 linha e trava em laços aninhados (issue #106).
    Tabela nova na silver sem ANALYZE também reprova aqui.
    """
    tabelas = [
        t
        for (t,) in conn_teste.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'silver' ORDER BY tablename"
        )
    ]
    assert "fato_indicador_municipal" in tabelas
    divergentes = {}
    for tabela in tabelas:
        estimadas = conn_teste.execute(
            "SELECT reltuples FROM pg_class WHERE oid = %s::regclass", (f"silver.{tabela}",)
        ).fetchone()[0]
        reais = contar(conn_teste, tabela=tabela)
        if estimadas != reais:
            divergentes[tabela] = (estimadas, reais)
    assert divergentes == {}
