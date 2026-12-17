"""Testes de src/ingestao/http.py: sucesso, retry, timeout, 500 e 406. Sem rede."""

import hashlib

import pytest
import requests
import responses

from src.ingestao import http
from src.ingestao.http import ErroColeta, calcular_hash, criar_sessao, obter_json

URL = "https://servicodados.ibge.gov.br/api/v3/agregados/6579"


@pytest.fixture
def sessao():
    """Sessão com o mesmo retry de produção, mas backoff zerado."""
    return criar_sessao(backoff_fator=0)


@responses.activate
def test_200_devolve_json_corpo_e_metadados(sessao):
    responses.add(responses.GET, URL, json=[{"id": 1}], status=200)
    r = obter_json(URL, {"a": "b"}, sessao=sessao)
    assert r.http_status == 200
    assert r.json == [{"id": 1}]
    assert r.corpo == b'[{"id": 1}]'
    assert r.url == URL + "?a=b"
    assert r.duracao_segundos >= 0


@responses.activate
def test_503_503_200_tem_sucesso_apos_retry(sessao):
    responses.add(responses.GET, URL, status=503)
    responses.add(responses.GET, URL, status=503)
    responses.add(responses.GET, URL, json={"ok": True}, status=200)
    r = obter_json(URL, sessao=sessao)
    assert r.json == {"ok": True}
    assert len(responses.calls) == 3


@responses.activate
@pytest.mark.parametrize("status", [520, 522, 524])
def test_erro_de_cdn_e_repetido(sessao, status):
    """Issue #180: em 17/12/2026 o IBGE respondeu 522 por mais de 30 minutos."""
    responses.add(responses.GET, URL, status=status, body=f"error code: {status}")
    responses.add(responses.GET, URL, json={"ok": True})
    assert obter_json(URL, sessao=sessao).json == {"ok": True}
    assert len(responses.calls) == 2


@responses.activate
def test_503_persistente_esgota_retries_e_levanta_erro(sessao):
    responses.add(responses.GET, URL, status=503, body="indisponível")
    with pytest.raises(ErroColeta) as exc:
        obter_json(URL, sessao=sessao)
    assert exc.value.status == 503
    assert len(responses.calls) == 1 + http.TENTATIVAS


@responses.activate
def test_timeout_vira_erro_coleta_sem_status(sessao):
    responses.add(responses.GET, URL, body=requests.Timeout("lento"))
    with pytest.raises(ErroColeta) as exc:
        obter_json(URL, sessao=sessao)
    assert exc.value.status is None
    assert exc.value.url == URL
    assert "Timeout" in exc.value.mensagem


@responses.activate
def test_erro_de_conexao_vira_erro_coleta_sem_status(sessao):
    responses.add(responses.GET, URL, body=requests.ConnectionError("caiu"))
    with pytest.raises(ErroColeta) as exc:
        obter_json(URL, sessao=sessao)
    assert exc.value.status is None


@responses.activate
def test_500_nao_e_repetido_e_vira_erro_com_status_500(sessao):
    responses.add(responses.GET, URL, status=500, body="Internal server error")
    with pytest.raises(ErroColeta) as exc:
        obter_json(URL, sessao=sessao)
    assert exc.value.status == 500
    assert len(responses.calls) == 1


@responses.activate
def test_406_traz_a_mensagem_da_api(sessao):
    url = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.10813/dados"
    msg = "Filtro inválido. A janela máxima é de 10 anos."
    responses.add(responses.GET, url, status=406, body=msg)
    with pytest.raises(ErroColeta) as exc:
        obter_json(url, {"formato": "json"}, sessao=sessao)
    assert exc.value.status == 406
    assert msg in exc.value.mensagem
    assert len(responses.calls) == 1


@responses.activate
def test_200_com_html_e_repetido_ate_vir_json(sessao):
    """Issue #186: em 17/12/2026 o BCB respondeu 200 com um corpo que não era JSON."""
    responses.add(responses.GET, URL, body="<html>", status=200, content_type="text/html")
    responses.add(responses.GET, URL, body="", status=200)
    responses.add(responses.GET, URL, json={"ok": True}, status=200)
    assert obter_json(URL, sessao=sessao).json == {"ok": True}
    assert len(responses.calls) == 3


@responses.activate
def test_200_sempre_invalido_esgota_e_explica_o_corpo(sessao):
    corpo = "<html>\n::warning::Manutenção\x00 " + "x" * 500
    responses.add(responses.GET, URL, body=corpo, status=200, content_type="text/html; charset=utf-8")
    with pytest.raises(ErroColeta) as exc:
        obter_json(URL, sessao=sessao)
    assert exc.value.status == 200
    assert len(responses.calls) == 1 + http.TENTATIVAS
    mensagem = exc.value.mensagem
    assert mensagem.startswith("Resposta não é JSON (Content-Type: text/html; charset=utf-8): <html> ::warning::Manutenção x")
    assert "\n" not in mensagem and "\x00" not in mensagem
    assert len(mensagem) <= http.TAMANHO_MAX_MENSAGEM


@responses.activate
def test_200_vazio_diz_corpo_vazio(sessao):
    responses.add(responses.GET, URL, body="", status=200)
    with pytest.raises(ErroColeta, match="corpo vazio"):
        obter_json(URL, sessao=sessao)


@responses.activate
def test_200_invalido_espera_o_mesmo_backoff_do_retry(monkeypatch):
    esperas = []
    monkeypatch.setattr(http.time, "sleep", esperas.append)
    responses.add(responses.GET, URL, body="<html>", status=200)
    with pytest.raises(ErroColeta):
        obter_json(URL, sessao=criar_sessao())
    assert esperas == [0, 2, 4]


@responses.activate
def test_post_com_200_invalido_nao_e_repetido():
    responses.add(responses.POST, URL, body="<html>", status=200)
    with pytest.raises(ErroColeta) as exc:
        http.postar_json(URL, {}, sessao=http.criar_sessao_api(backoff_fator=0))
    assert exc.value.status == 200
    assert len(responses.calls) == 1


@responses.activate
def test_usa_http_timeout_da_config(sessao, monkeypatch):
    monkeypatch.setattr(http.config, "HTTP_TIMEOUT", 7)
    responses.add(responses.GET, URL, json={}, status=200)
    obter_json(URL, sessao=sessao)
    assert responses.calls[0].request.req_kwargs["timeout"] == 7


def test_politica_de_retry_da_sessao():
    adaptador = criar_sessao().get_adapter("https://exemplo.org")
    retry = adaptador.max_retries
    assert retry.total == 3
    assert set(retry.status_forcelist) == {429, 502, 503, 504, 520, 522, 524}
    assert 500 not in retry.status_forcelist
    assert retry.allowed_methods == frozenset({"GET"})
    # urllib3 2.x: 0 s antes da 1a repetição, depois 2 s e 4 s
    esperas = []
    for _ in range(3):
        retry = retry.increment(method="GET", url="/", error=OSError("x"))
        esperas.append(retry.get_backoff_time())
    assert esperas == [0, 2, 4]


def test_calcular_hash_e_sha256_hex():
    assert calcular_hash(b"abc") == hashlib.sha256(b"abc").hexdigest()
    assert len(calcular_hash(b"")) == 64
