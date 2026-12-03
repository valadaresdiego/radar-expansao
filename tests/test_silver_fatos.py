"""Testes da carga de silver.fato_indicador_municipal a partir da bronze do IBGE (issue #14).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.
Fixtures reais: 6579, 4709 e 5938 de MG (853 municípios) e 6579 de 5101837 (Boa Esperança do
Norte, MT), que vem com ``"2024": "..."``. A bronze é gravada com o mesmo SQL do coletor;
a Localidades é montada a partir dos municípios das próprias fixtures (a fixture
``ibge_localidades_br`` não tem MG nem MT) e a pasta ``10_silver/`` roda inteira.
"""

import copy
import json

import pytest
from psycopg.types.json import Jsonb

from src.ingestao import ibge, particionador
from src.ingestao.http import calcular_hash
from src.ingestao.particionador import Particao
from src.transformacao import runner

pytestmark = pytest.mark.integracao

PASTA = "10_silver"
TABELA = "fato_indicador_municipal"
BOA_ESPERANCA = "5101837"
ABADIA = "3100104"  # Abadia dos Dourados - MG, primeiro município das fixtures de MG
# uf_id -> (sigla, nome, regiao_id, regiao_sigla, regiao_nome)
UFS = {
    31: ("MG", "Minas Gerais", 3, "SE", "Sudeste"),
    51: ("MT", "Mato Grosso", 5, "CO", "Centro-Oeste"),
}


def nova_execucao(conn):
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'ibge', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


def series(payload) -> list[dict]:
    return [s for v in payload for r in v["resultados"] for s in r["series"]]


def gravar_localidades_de(conn, *payloads, excluir=()) -> None:
    """Grava na bronze uma resposta ``view=nivelado`` com os municípios das ``series`` dos payloads."""
    municipios = {}
    for payload in payloads:
        for s in series(payload):
            municipio_id = s["localidade"]["id"]
            if municipio_id in excluir:
                continue
            uf_id = int(municipio_id[:2])
            sigla, nome_uf, regiao_id, regiao_sigla, regiao_nome = UFS[uf_id]
            municipios[municipio_id] = {
                "municipio-id": int(municipio_id),
                "municipio-nome": s["localidade"]["nome"],
                "mesorregiao-id": None,
                "UF-id": uf_id,
                "UF-sigla": sigla,
                "UF-nome": nome_uf,
                "regiao-id": regiao_id,
                "regiao-sigla": regiao_sigla,
                "regiao-nome": regiao_nome,
            }
    payload = list(municipios.values())
    conn.execute(
        ibge.SQL_INSERIR_LOCALIDADES,
        (
            nova_execucao(conn),
            ibge.ENDPOINT_LOCALIDADES,
            Jsonb(ibge.PARAMETROS_LOCALIDADES),
            ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES + "?view=nivelado",
            200,
            Jsonb(payload),
            calcular_hash(json.dumps(payload, ensure_ascii=False).encode()),
        ),
    )


def gravar_agregado(conn, payload, agregado, variavel, uf_id=None, periodos=None, localidades=None):
    """Grava ``payload`` na bronze como a resposta de uma partição, como o coletor grava.

    Sem ``periodos``, usa os períodos do payload; sem ``localidades``, a UF (``N6[N3[uf]]``).
    """
    if periodos is None:
        periodos = "|".join(sorted({p for s in series(payload) for p in s["serie"]}))
    if localidades is None:
        localidades = particionador.localidades_uf(uf_id)
    particao = Particao(agregado, variavel, localidades, uf_id, periodos)
    endpoint, parametros, url = ibge.montar_url(particao)
    conn.execute(
        ibge.SQL_INSERIR_AGREGADO,
        (
            nova_execucao(conn),
            endpoint,
            Jsonb(parametros),
            url,
            200,
            Jsonb(payload),
            calcular_hash(json.dumps(payload, ensure_ascii=False).encode()),
            agregado,
            variavel,
            localidades,
            uf_id,
            None,
            periodos,
        ),
    )


def executar(conn, execucao_id=None):
    params = {"execucao_id": execucao_id} if execucao_id else {}
    return runner.executar_pasta(conn, PASTA, params)


def etapa(conn, execucao_id) -> tuple:
    """``(inseridas, atualizadas, descartadas, nulos)`` da etapa do fato nesta execução."""
    return conn.execute(
        "SELECT linhas_inseridas, linhas_atualizadas, linhas_descartadas, nulos"
        " FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'silver' AND tabela = %s AND status = 'sucesso'",
        (execucao_id, TABELA),
    ).fetchone()


def contar(conn, where: str = "true", params=()) -> int:
    return conn.execute(f"SELECT count(*) FROM silver.{TABELA} WHERE {where}", params).fetchone()[0]


def valor(conn, municipio_id, ano, indicador):
    linha = conn.execute(
        f"SELECT valor FROM silver.{TABELA} WHERE municipio_id = %s AND ano = %s AND indicador = %s",
        (municipio_id, ano, indicador),
    ).fetchone()
    assert linha is not None, f"sem linha para {municipio_id}/{ano}/{indicador}"
    return linha[0]


def nulos(estimada=0, censo=0, pib=0) -> dict:
    return {"pib": pib, "populacao_censo": censo, "populacao_estimada": estimada}


@pytest.fixture
def pop_mg(carregar_fixture):
    return carregar_fixture("ibge_6579_mg")


@pytest.fixture
def pop_mt(carregar_fixture):
    return carregar_fixture("ibge_6579_5101837")


@pytest.fixture
def censo_mg(carregar_fixture):
    return carregar_fixture("ibge_4709_mg")


@pytest.fixture
def pib_mg(carregar_fixture):
    return carregar_fixture("ibge_5938_mg")


@pytest.fixture
def carregado(conn_teste, pop_mg, pop_mt, censo_mg, pib_mg):
    """Bronze com as quatro fixtures e 10_silver/ executada uma vez; devolve o ``execucao_id``."""
    gravar_localidades_de(conn_teste, pop_mg, pop_mt)
    gravar_agregado(conn_teste, pop_mg, 6579, 9324, uf_id=31)
    gravar_agregado(conn_teste, pop_mt, 6579, 9324, uf_id=51, localidades=f"N6[{BOA_ESPERANCA}]")
    gravar_agregado(conn_teste, censo_mg, 4709, 93, uf_id=31)
    gravar_agregado(conn_teste, pib_mg, 5938, 37, uf_id=31)
    execucao_id = nova_execucao(conn_teste)
    executar(conn_teste, execucao_id)
    return execucao_id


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
