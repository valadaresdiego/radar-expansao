"""Testes das travas e fixtures de tests/conftest.py (issue #4)."""

from pathlib import Path

import pytest
import requests

from tests import travas

pytest_plugins = ["pytester"]

CONFTEST = Path(__file__).with_name("conftest.py")
URL_PROD = "postgresql://postgres:segredo123@db.exemplo.supabase.co:5432/postgres"
URL_TESTE = "postgresql://postgres@127.0.0.1:5433/radar_teste"


# --- helpers das travas ----------------------------------------------------------


def test_urls_iguais_sao_o_mesmo_banco():
    assert travas.mesmo_banco(URL_PROD, URL_PROD)


def test_mesmo_host_porta_banco_com_outra_senha_e_o_mesmo_banco():
    assert travas.mesmo_banco(URL_PROD, URL_PROD.replace("segredo123", "outra"))


def test_bancos_diferentes_passam():
    assert not travas.mesmo_banco(URL_TESTE, URL_PROD)
    travas.verificar_isolamento(URL_TESTE, URL_PROD)


@pytest.mark.parametrize("teste, prod", [(None, URL_PROD), (URL_TESTE, None), (None, None)])
def test_sem_uma_das_urls_nao_ha_o_que_comparar(teste, prod):
    travas.verificar_isolamento(teste, prod)


def test_igual_a_producao_levanta_erro_sem_mostrar_a_url():
    with pytest.raises(travas.ErroBancoDeProducao) as erro:
        travas.verificar_isolamento(URL_PROD, URL_PROD)
    assert "segredo123" not in str(erro.value)
    assert "supabase.co" not in str(erro.value)


# --- sessão inteira (pytester) ---------------------------------------------------


@pytest.fixture
def sessao(pytester, monkeypatch):
    """Sessão pytest isolada com o conftest real e um teste de integração mínimo."""
    pytester.makeini("[pytest]\nmarkers =\n    integracao: x\n")
    pytester.makeconftest(CONFTEST.read_text(encoding="utf-8"))
    pytester.makepyfile(
        test_banco="""
        import pytest

        @pytest.mark.integracao
        def test_usa_banco(conn_teste):
            assert conn_teste.execute("SELECT 1").fetchone() == (1,)

        def test_sem_banco():
            pass
        """
    )
    for nome in ("TEST_DB_URL", "SUPABASE_DB_URL"):
        monkeypatch.delenv(nome, raising=False)
    return pytester


def test_sem_test_db_url_integracao_vira_skip_com_motivo(sessao):
    resultado = sessao.runpytest("-rs")
    resultado.assert_outcomes(passed=1, skipped=1)
    resultado.stdout.fnmatch_lines(["*TEST_DB_URL vazia*"])


def test_banco_inacessivel_vira_skip_com_dica_do_docker(sessao, monkeypatch):
    monkeypatch.setenv("TEST_DB_URL", "postgresql://postgres@127.0.0.1:1/inexistente")
    resultado = sessao.runpytest("-rs")
    resultado.assert_outcomes(passed=1, skipped=1)
    resultado.stdout.fnmatch_lines(["*docker compose up -d --wait*"])


def test_test_db_url_igual_a_producao_aborta_a_sessao(sessao, monkeypatch):
    monkeypatch.setenv("TEST_DB_URL", URL_PROD)
    monkeypatch.setenv("SUPABASE_DB_URL", URL_PROD)
    resultado = sessao.runpytest()
    assert resultado.ret == 2
    resultado.stdout.fnmatch_lines(["*sessão abortada*"])
    assert "segredo123" not in resultado.stdout.str()
    assert "segredo123" not in resultado.stderr.str()
    assert "passed" not in resultado.stdout.str()  # nenhum teste rodou


# --- fixtures de arquivo e HTTP --------------------------------------------------


@pytest.fixture
def pasta_fixtures(tmp_path):
    """Sobrescreve a fixture do conftest: aponta para uma pasta temporária."""
    return tmp_path


def test_carregar_fixture_le_json(carregar_fixture, pasta_fixtures):
    (pasta_fixtures / "exemplo.json").write_text('{"a": [1, null]}', encoding="utf-8")
    assert carregar_fixture("exemplo") == {"a": [1, None]}


def test_carregar_fixture_inexistente_explica(carregar_fixture):
    with pytest.raises(FileNotFoundError, match="nao_existe"):
        carregar_fixture("nao_existe")


def test_mock_http_responde_o_registrado(mock_http):
    mock_http.get("https://exemplo.test/x", json={"ok": True})
    assert requests.get("https://exemplo.test/x", timeout=5).json() == {"ok": True}


def test_mock_http_bloqueia_requisicao_sem_mock(mock_http):
    with pytest.raises(requests.exceptions.ConnectionError):
        requests.get("https://exemplo.test/sem-mock", timeout=5)


def test_conn_teste_tem_teto_por_comando(conn_teste):
    """Issue #106: comando travado vira ``QueryCanceled`` em vez de parar a suíte."""
    assert conn_teste.execute("SHOW statement_timeout").fetchone()[0] == "1min"
