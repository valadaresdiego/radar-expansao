"""Testes dos coletores do IBGE: Localidades (issue #9) e Agregados (issue #10).

Sem rede: ``responses`` + fixtures reais em ``tests/fixtures/``.
"""

import json

import pytest
import requests
from psycopg.types.json import Jsonb

from src.ingestao import ibge
from src.ingestao.http import ErroColeta, calcular_hash, criar_sessao
from src.ingestao.particionador import Particao

URL = ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES
URL_COMPLETA = URL + "?view=nivelado"


@pytest.fixture
def corpo_fixture(pasta_fixtures) -> bytes:
    return (pasta_fixtures / "ibge_localidades_br.json").read_bytes()


@pytest.fixture
def execucao_id(conn_teste):
    return conn_teste.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


def contar(conn) -> int:
    return conn.execute("SELECT count(*) FROM bronze.ibge_localidades").fetchone()[0]


def test_grava_uma_linha_com_todas_as_colunas(
    conn_teste, mock_http, corpo_fixture, carregar_fixture, execucao_id
):
    mock_http.get(URL, body=corpo_fixture, status=200, content_type="application/json")

    inseridas = ibge.coletar_localidades(conn_teste, execucao_id, sessao=criar_sessao(0))

    assert inseridas == 1
    linha = conn_teste.execute(
        "SELECT execucao_id, fonte, endpoint, parametros, url, coletado_em, http_status,"
        " payload, payload_hash FROM bronze.ibge_localidades"
    ).fetchone()
    assert all(valor is not None for valor in linha)
    assert linha[0] == execucao_id
    assert linha[1] == "IBGE"
    assert linha[2] == "/api/v1/localidades/municipios"
    assert linha[3] == {"view": "nivelado"}
    assert linha[4] == URL_COMPLETA
    assert linha[6] == 200
    assert linha[7] == carregar_fixture("ibge_localidades_br")  # sem transformação
    assert linha[8] == calcular_hash(corpo_fixture)


def test_segunda_execucao_com_mesmo_payload_grava_zero(
    conn_teste, mock_http, corpo_fixture, execucao_id
):
    mock_http.get(URL, body=corpo_fixture, status=200, content_type="application/json")

    assert ibge.coletar_localidades(conn_teste, execucao_id) == 1
    assert ibge.coletar_localidades(conn_teste, execucao_id) == 0
    assert contar(conn_teste) == 1


def test_payload_diferente_gera_nova_linha(conn_teste, mock_http, corpo_fixture, execucao_id):
    mock_http.get(URL, body=corpo_fixture, status=200, content_type="application/json")
    mock_http.get(URL, body=b"[]", status=200, content_type="application/json")

    assert ibge.coletar_localidades(conn_teste, execucao_id) == 1
    assert ibge.coletar_localidades(conn_teste, execucao_id) == 1
    assert contar(conn_teste) == 2


@pytest.mark.parametrize("status", [404, 500])
def test_erro_http_propaga_erro_coleta_e_nao_grava(conn_teste, mock_http, execucao_id, status):
    mock_http.get(URL, body="falhou", status=status)

    with pytest.raises(ErroColeta) as erro:
        ibge.coletar_localidades(conn_teste, execucao_id, sessao=criar_sessao(0))

    assert erro.value.status == status
    assert contar(conn_teste) == 0


# --- IBGE Agregados (issue #10) ------------------------------------------------------

BASE_AGREGADOS = ibge.IBGE_URL_BASE + ibge.ENDPOINT_AGREGADOS


def url_enviada(url: str) -> str:
    """URL como o ``requests`` a envia (o ``|`` do caminho vira ``%7C``); é a que o mock casa."""
    return requests.Request("GET", url).prepare().url


def url_dados(agregado, variavel, periodos, localidades, classificacao=None) -> str:
    url = f"{BASE_AGREGADOS}/{agregado}/periodos/{periodos}/variaveis/{variavel}?localidades={localidades}"
    if classificacao:
        url += f"&classificacao={classificacao}"
    return url_enviada(url)


def corpo(pasta_fixtures, nome: str) -> bytes:
    return (pasta_fixtures / f"{nome}.json").read_bytes()


def gravar_localidades(conn, execucao_id, mesorregioes: dict[int, dict[int, int]]) -> None:
    """Localidades na bronze com ``{uf_id: {mesorregiao_id: n_municipios}}`` (entrada do particionador)."""
    payload = [
        {"municipio-id": uf_id * 100000 + i, "UF-id": uf_id, "mesorregiao-id": meso}
        for uf_id, mesos in mesorregioes.items()
        for meso, n in mesos.items()
        for i in range(n)
    ]
    texto = json.dumps(payload)
    conn.execute(
        "INSERT INTO bronze.ibge_localidades"
        " (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash)"
        " VALUES (%s, 'IBGE', %s, %s, %s, 200, %s, %s)",
        (execucao_id, ibge.ENDPOINT_LOCALIDADES, Jsonb(ibge.PARAMETROS_LOCALIDADES), URL_COMPLETA,
         Jsonb(payload), calcular_hash(texto.encode())),
    )


def linhas_agregados(conn):
    return conn.execute(
        "SELECT agregado, variavel, localidades, uf_id, mesorregiao_id, periodos"
        " FROM bronze.ibge_agregados ORDER BY id"
    ).fetchall()


def coletar(conn, execucao_id, indicador, periodos=None):
    return ibge.coletar_agregado(
        conn, execucao_id, indicador, periodos, sessao=criar_sessao(0), pausa=0
    )


# Montagem de URL (spec.md §2.2), sem banco


def test_url_municipal_igual_a_spec():
    endpoint, parametros, url = ibge.montar_url(Particao(6579, 9324, "N6[N3[31]]", 31, "2024|2025|2026"))
    assert endpoint == "/api/v3/agregados/6579/periodos/2024|2025|2026/variaveis/9324"
    assert parametros == {"localidades": "N6[N3[31]]"}
    assert url == (
        "https://servicodados.ibge.gov.br/api/v3/agregados/6579/periodos/2024|2025|2026"
        "/variaveis/9324?localidades=N6[N3[31]]"
    )


def test_url_ipca_tem_n1_e_classificacao_da_particao():
    _, parametros, url = ibge.montar_url(
        Particao(7060, 63, "N1[all]", None, "202609|202610", classificacao="315[7169]")
    )
    assert parametros == {"localidades": "N1[all]", "classificacao": "315[7169]"}
    assert url.endswith("/7060/periodos/202609|202610/variaveis/63?localidades=N1[all]&classificacao=315[7169]")


def test_url_n1_sem_classificacao_nao_tem_o_parametro():
    _, parametros, url = ibge.montar_url(Particao(7060, 63, "N1[all]", None, "202609|202610"))
    assert parametros == {"localidades": "N1[all]"}
    assert "classificacao" not in url
    assert url.endswith("/variaveis/63?localidades=N1[all]")


def test_ler_indicador_ibge_traz_a_classificacao(conn_teste):
    assert ibge.ler_indicador_ibge(conn_teste, "ipca_mensal").classificacao == "315[7169]"
    assert ibge.ler_indicador_ibge(conn_teste, "ipca_12m").classificacao == "315[7169]"
    assert ibge.ler_indicador_ibge(conn_teste, "pib").classificacao is None


def test_url_mesorregiao():
    _, _, url = ibge.montar_url(Particao(6579, 9324, "N6[N7[3101]]", 31, "2026", 3101))
    assert url.endswith("/variaveis/9324?localidades=N6[N7[3101]]")


def test_listar_periodos(mock_http, pasta_fixtures):
    mock_http.get(f"{BASE_AGREGADOS}/6579/periodos", body=corpo(pasta_fixtures, "ibge_6579_periodos"),
                  content_type="application/json")
    periodos = ibge.listar_periodos(6579, sessao=criar_sessao(0))
    assert periodos[:3] == ["2001", "2002", "2003"]
    assert "2007" not in periodos and "2010" not in periodos and "2022" not in periodos
    assert periodos[-3:] == ["2024", "2025", "2026"]


@pytest.mark.parametrize("status, divide", [(500, True), (404, False), (503, False)])
def test_deve_dividir_por_status(status, divide):
    assert ibge.deve_dividir(ErroColeta("u", status, "x")) is divide


def test_deve_dividir_no_timeout():
    try:
        raise ErroColeta("u", None, "Timeout") from requests.ReadTimeout()
    except ErroColeta as erro:
        assert ibge.deve_dividir(erro)


# Coleta com banco (TEST_DB_URL)


@pytest.mark.parametrize(
    "indicador, fixture, periodos",
    [
        ("populacao_estimada", "ibge_6579_mg", "2024|2025|2026"),
        ("populacao_censo", "ibge_4709_mg", "2022"),
        ("pib", "ibge_5938_mg", "2023"),
    ],
)
def test_coleta_municipal_grava_payload_sem_transformacao(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, execucao_id, indicador, fixture, periodos
):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 500, 3102: 353}})
    agregado, variavel = int(fixture.split("_")[1]), {"ibge_6579_mg": 9324, "ibge_4709_mg": 93, "ibge_5938_mg": 37}[fixture]
    url = url_dados(agregado, variavel, periodos, "N6[N3[31]]")
    mock_http.get(url, body=corpo(pasta_fixtures, fixture), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, indicador, periodos.split("|"))

    assert (resultado.inseridas, resultado.chamadas, resultado.falhas) == (1, 1, [])
    linha = conn_teste.execute(
        "SELECT execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash,"
        " agregado, variavel, localidades, uf_id, mesorregiao_id, periodos FROM bronze.ibge_agregados"
    ).fetchone()
    assert linha[0] == execucao_id
    assert linha[1] == "IBGE"
    assert linha[2] == f"/api/v3/agregados/{agregado}/periodos/{periodos}/variaveis/{variavel}"
    assert linha[3] == {"localidades": "N6[N3[31]]"}
    assert linha[4] == url
    assert linha[5] == 200
    assert linha[6] == carregar_fixture(fixture)  # sem transformação
    assert linha[7] == calcular_hash(corpo(pasta_fixtures, fixture))
    assert linha[8:] == (agregado, variavel, "N6[N3[31]]", 31, None, periodos)


def test_reexecucao_com_mesmas_respostas_nao_cria_linhas(conn_teste, mock_http, pasta_fixtures, execucao_id):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 853}})
    mock_http.get(url_dados(6579, 9324, "2024|2025|2026", "N6[N3[31]]"),
                  body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")

    primeira = coletar(conn_teste, execucao_id, "populacao_estimada", ["2024", "2025", "2026"])
    segunda = coletar(conn_teste, execucao_id, "populacao_estimada", ["2024", "2025", "2026"])

    assert (primeira.inseridas, segunda.inseridas) == (1, 0)
    assert len(linhas_agregados(conn_teste)) == 1


@pytest.mark.parametrize("indicador, variavel", [("ipca_mensal", 63), ("ipca_12m", 2265)])
def test_ipca_uma_chamada_por_variavel_n1_com_classificacao(
    conn_teste, mock_http, pasta_fixtures, execucao_id, indicador, variavel
):
    # Macro não lê a Localidades: a bronze vazia não atrapalha.
    meses = ["202609", "202610"]
    mock_http.get(url_dados(7060, variavel, "202609|202610", "N1[all]", "315[7169]"),
                  body=corpo(pasta_fixtures, "ibge_7060_br"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, indicador, meses)

    assert (resultado.inseridas, resultado.chamadas) == (1, 1)
    assert linhas_agregados(conn_teste) == [(7060, variavel, "N1[all]", None, None, "202609|202610")]
    parametros = conn_teste.execute("SELECT parametros FROM bronze.ibge_agregados").fetchone()[0]
    assert parametros == {"localidades": "N1[all]", "classificacao": "315[7169]"}


def test_coletor_usa_a_classificacao_do_banco(conn_teste, mock_http, pasta_fixtures, execucao_id):
    conn_teste.execute(
        "UPDATE silver.dim_indicador SET classificacao = '315[7170]' WHERE indicador = 'ipca_mensal'"
    )
    mock_http.get(url_dados(7060, 63, "202609|202610", "N1[all]", "315[7170]"),
                  body=corpo(pasta_fixtures, "ibge_7060_br"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, "ipca_mensal", ["202609", "202610"])

    assert (resultado.inseridas, resultado.chamadas) == (1, 1)
    parametros = conn_teste.execute("SELECT parametros FROM bronze.ibge_agregados").fetchone()[0]
    assert parametros == {"localidades": "N1[all]", "classificacao": "315[7170]"}


def test_500_na_particao_cheia_bissecta_os_periodos(conn_teste, mock_http, pasta_fixtures, execucao_id):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 853}})
    cheia = url_dados(6579, 9324, "2021|2024|2025|2026", "N6[N3[31]]")
    mock_http.get(cheia, body="Internal server error", status=500)
    for metade in ("2021|2024", "2025|2026"):
        mock_http.get(url_dados(6579, 9324, metade, "N6[N3[31]]"),
                      body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, "populacao_estimada", ["2021", "2024", "2025", "2026"])

    assert [c.request.url for c in mock_http.calls] == [
        cheia,
        url_dados(6579, 9324, "2021|2024", "N6[N3[31]]"),
        url_dados(6579, 9324, "2025|2026", "N6[N3[31]]"),
    ]
    assert (resultado.inseridas, resultado.chamadas, resultado.falhas) == (2, 3, [])
    assert [linha[5] for linha in linhas_agregados(conn_teste)] == ["2021|2024", "2025|2026"]


def test_timeout_tambem_bissecta(conn_teste, mock_http, pasta_fixtures, execucao_id):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 853}})
    mock_http.get(url_dados(6579, 9324, "2025|2026", "N6[N3[31]]"), body=requests.ReadTimeout())
    for periodo in ("2025", "2026"):
        mock_http.get(url_dados(6579, 9324, periodo, "N6[N3[31]]"),
                      body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, "populacao_estimada", ["2025", "2026"])

    assert (resultado.inseridas, resultado.chamadas, resultado.falhas) == (2, 3, [])


def test_500_num_periodo_unico_cai_para_mesorregioes(conn_teste, mock_http, pasta_fixtures, execucao_id):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 500, 3102: 353}})
    uf = url_dados(5938, 37, "2023", "N6[N3[31]]")
    mock_http.get(uf, body="Internal server error", status=500)
    for meso in (3101, 3102):
        mock_http.get(url_dados(5938, 37, "2023", f"N6[N7[{meso}]]"),
                      body=corpo(pasta_fixtures, "ibge_5938_mg"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, "pib", ["2023"])

    assert [c.request.url for c in mock_http.calls] == [
        uf,
        url_dados(5938, 37, "2023", "N6[N7[3101]]"),
        url_dados(5938, 37, "2023", "N6[N7[3102]]"),
    ]
    assert resultado.falhas == []
    assert linhas_agregados(conn_teste) == [
        (5938, 37, "N6[N7[3101]]", 31, 3101, "2023"),
        (5938, 37, "N6[N7[3102]]", 31, 3102, "2023"),
    ]


def test_falha_definitiva_de_uma_particao_nao_interrompe_as_outras(
    conn_teste, mock_http, pasta_fixtures, execucao_id
):
    # AC (12) falha em tudo, inclusive na mesorregião; MG (31) responde normalmente.
    gravar_localidades(conn_teste, execucao_id, {12: {1201: 22}, 31: {3101: 853}})
    mock_http.get(url_dados(6579, 9324, "2026", "N6[N3[12]]"), body="erro", status=500)
    mesorregiao_ac = url_dados(6579, 9324, "2026", "N6[N7[1201]]")
    mock_http.get(mesorregiao_ac, body="erro", status=500)
    mock_http.get(url_dados(6579, 9324, "2026", "N6[N3[31]]"),
                  body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, "populacao_estimada", ["2026"])

    assert resultado.inseridas == 1
    assert len(resultado.falhas) == 1
    falha = resultado.falhas[0]
    assert (falha.particao.uf_id, falha.particao.mesorregiao_id, falha.status) == (12, 1201, 500)
    assert falha.url == ibge.montar_url(falha.particao)[2]
    assert linhas_agregados(conn_teste) == [(6579, 9324, "N6[N3[31]]", 31, None, "2026")]


def test_erro_nao_divisivel_vira_falha_sem_bissecao(conn_teste, mock_http, execucao_id):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 853}})
    mock_http.get(url_dados(6579, 9324, "2025|2026", "N6[N3[31]]"), body="nao achei", status=404)

    resultado = coletar(conn_teste, execucao_id, "populacao_estimada", ["2025", "2026"])

    assert resultado.chamadas == 1
    assert [f.status for f in resultado.falhas] == [404]


def test_carga_completa_consulta_metadados_e_periodos(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, execucao_id
):
    gravar_localidades(conn_teste, execucao_id, {53: {5301: 1}})  # DF: todos os anos numa chamada
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", body=corpo(pasta_fixtures, "ibge_6579_metadados"),
                  content_type="application/json")
    mock_http.get(f"{BASE_AGREGADOS}/6579/periodos", body=corpo(pasta_fixtures, "ibge_6579_periodos"),
                  content_type="application/json")
    todos = "|".join(p["id"] for p in carregar_fixture("ibge_6579_periodos"))
    mock_http.get(url_dados(6579, 9324, todos, "N6[N3[53]]"),
                  body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")

    resultado = coletar(conn_teste, execucao_id, "populacao_estimada")

    assert (resultado.inseridas, resultado.chamadas, resultado.falhas, resultado.avisos) == (1, 1, [], [])
    assert linhas_agregados(conn_teste)[0][5] == todos


def test_metadados_avisa_mudanca_de_unidade_e_variavel_sumida(conn_teste, mock_http, carregar_fixture, caplog):
    indicador = ibge.ler_indicador_ibge(conn_teste, "populacao_estimada")
    metadados = carregar_fixture("ibge_6579_metadados")
    metadados["variaveis"][0]["unidade"] = "Habitantes"
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", json=metadados)
    sem_variavel = {**metadados, "variaveis": []}
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", json=sem_variavel)

    with caplog.at_level("WARNING", logger="src.ingestao.ibge"):
        avisos_unidade = ibge.conferir_metadados(conn_teste, indicador)
        avisos_sumiu = ibge.conferir_metadados(conn_teste, indicador)

    assert len(avisos_unidade) == 1 and "Habitantes" in avisos_unidade[0]
    assert len(avisos_sumiu) == 1 and "não existe mais" in avisos_sumiu[0]
    assert "Habitantes" in caplog.text


def test_metadados_avisa_mudanca_de_nome_desde_a_ultima_coleta(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, execucao_id
):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 853}})
    mock_http.get(url_dados(6579, 9324, "2026", "N6[N3[31]]"),
                  body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")
    coletar(conn_teste, execucao_id, "populacao_estimada", ["2026"])
    metadados = carregar_fixture("ibge_6579_metadados")
    metadados["variaveis"][0]["nome"] = "População residente estimada (revisada)"
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", json=metadados)

    avisos = ibge.conferir_metadados(conn_teste, ibge.ler_indicador_ibge(conn_teste, "populacao_estimada"))

    assert len(avisos) == 1 and "mudou" in avisos[0]


def test_metadados_ignora_unidade_vazia_no_payload(conn_teste, mock_http, pasta_fixtures, execucao_id):
    """Issue #44: a 7060 começa em 2020-01, então o acumulado em 12 meses de 2020 vem "..." e,
    com o recorte começando nesses meses, a API devolve ``unidade: ""``. Não é mudança de unidade."""
    meses_2020 = [f"2020{mes:02d}" for mes in range(1, 13)]
    mock_http.get(url_dados(7060, 2265, "|".join(meses_2020), "N1[all]", "315[7169]"),
                  body=corpo(pasta_fixtures, "ibge_7060_2265_br"), content_type="application/json")
    coletar(conn_teste, execucao_id, "ipca_12m", meses_2020)
    mock_http.get(f"{BASE_AGREGADOS}/7060/metadados", body=corpo(pasta_fixtures, "ibge_7060_metadados"),
                  content_type="application/json")

    avisos = ibge.conferir_metadados(conn_teste, ibge.ler_indicador_ibge(conn_teste, "ipca_12m"))

    assert avisos == []


def test_metadados_avisa_unidade_preenchida_diferente_da_ultima_coleta(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, execucao_id
):
    gravar_localidades(conn_teste, execucao_id, {31: {3101: 853}})
    mock_http.get(url_dados(6579, 9324, "2026", "N6[N3[31]]"),
                  body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")
    coletar(conn_teste, execucao_id, "populacao_estimada", ["2026"])  # payload com unidade "Pessoas"
    metadados = carregar_fixture("ibge_6579_metadados")
    metadados["variaveis"][0]["unidade"] = "Habitantes"
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", json=metadados)

    avisos = ibge.conferir_metadados(conn_teste, ibge.ler_indicador_ibge(conn_teste, "populacao_estimada"))

    assert any("mudou" in aviso and "Habitantes" in aviso for aviso in avisos)


def test_pausa_entre_chamadas(conn_teste, mock_http, pasta_fixtures, execucao_id, monkeypatch):
    gravar_localidades(conn_teste, execucao_id, {12: {1201: 22}, 31: {3101: 853}})
    for uf in (12, 31):
        mock_http.get(url_dados(6579, 9324, "2026", f"N6[N3[{uf}]]"),
                      body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")
    pausas = []
    monkeypatch.setattr(ibge.time, "sleep", pausas.append)

    ibge.coletar_agregado(conn_teste, execucao_id, "populacao_estimada", ["2026"], pausa=0.5)

    assert pausas == [0.5]  # 2 chamadas, 1 pausa


def test_indicador_que_nao_e_do_ibge_levanta(conn_teste, execucao_id):
    with pytest.raises(ValueError, match="não é do IBGE"):
        ibge.coletar_agregado(conn_teste, execucao_id, "selic_meta", ["2026"])


def test_municipal_sem_localidades_na_bronze_levanta(conn_teste, execucao_id):
    with pytest.raises(ValueError, match="coletar_localidades"):
        ibge.coletar_agregado(conn_teste, execucao_id, "populacao_estimada", ["2026"])
