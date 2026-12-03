"""Testes do coletor do IBGE Localidades (issue #9). Sem rede: ``responses`` + fixture real."""

import pytest

from src.ingestao import ibge
from src.ingestao.http import ErroColeta, calcular_hash, criar_sessao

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
