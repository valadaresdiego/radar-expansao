"""Testes de src/config.py: padrões, tipos, ordem de leitura e obrigatórias. Sem rede."""

import importlib
import logging
import sys
import types

import dotenv
import pytest

from src import config

VARIAVEIS = (
    "SUPABASE_DB_URL",
    "SUPABASE_DB_URL_APP",
    "IBGE_LIMITE_VALORES",
    "IBGE_PAUSA_SEGUNDOS",
    "HTTP_TIMEOUT",
    "LOG_LEVEL",
    "TEST_DB_URL",
    "GROQ_API_KEY",
    "GROQ_MODELO",
    "GROQ_PAUSA_SEGUNDOS",
    "GROQ_TETO_SEGUNDOS",
)

URL_SECRETA = "postgresql://usuario:senha-super-secreta@host.exemplo:5432/postgres"


@pytest.fixture
def recarregar(monkeypatch):
    """Ambiente limpo, sem .env e sem Streamlit; devolve uma função que reimporta o config."""
    for nome in VARIAVEIS:
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    monkeypatch.delitem(sys.modules, "streamlit", raising=False)
    nivel_original = logging.getLogger().level

    def _recarregar(**env):
        for nome, valor in env.items():
            monkeypatch.setenv(nome, valor)
        return importlib.reload(config)

    yield _recarregar

    monkeypatch.undo()
    importlib.reload(config)
    logging.getLogger().setLevel(nivel_original)


def instalar_streamlit_falso(monkeypatch, secrets):
    falso = types.ModuleType("streamlit")
    falso.secrets = secrets
    monkeypatch.setitem(sys.modules, "streamlit", falso)


def test_padroes_quando_nada_definido(recarregar):
    cfg = recarregar()
    assert cfg.IBGE_LIMITE_VALORES == 20000
    assert cfg.IBGE_PAUSA_SEGUNDOS == 0.5
    assert cfg.HTTP_TIMEOUT == 120
    assert cfg.LOG_LEVEL == "INFO"


def test_groq_opcional_modelo_padrao_e_chave_so_quando_definida(recarregar, monkeypatch):
    cfg = recarregar()
    assert cfg.GROQ_MODELO == "openai/gpt-oss-120b"
    assert (cfg.GROQ_PAUSA_SEGUNDOS, cfg.GROQ_TETO_SEGUNDOS) == (20.0, 600)
    assert cfg.ler_groq_api_key() is None  # opcional: sem chave não é erro
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    assert cfg.ler_groq_api_key() == "chave-falsa-de-teste"
    assert recarregar(GROQ_MODELO="openai/gpt-oss-20b").GROQ_MODELO == "openai/gpt-oss-20b"
    outro = recarregar(GROQ_PAUSA_SEGUNDOS="7.5", GROQ_TETO_SEGUNDOS="90")
    assert (outro.GROQ_PAUSA_SEGUNDOS, outro.GROQ_TETO_SEGUNDOS) == (7.5, 90)


def test_converte_tipos(recarregar):
    cfg = recarregar(
        IBGE_LIMITE_VALORES="15000",
        IBGE_PAUSA_SEGUNDOS="1.25",
        HTTP_TIMEOUT="30",
        LOG_LEVEL="debug",
    )
    assert cfg.IBGE_LIMITE_VALORES == 15000 and isinstance(cfg.IBGE_LIMITE_VALORES, int)
    assert cfg.IBGE_PAUSA_SEGUNDOS == 1.25 and isinstance(cfg.IBGE_PAUSA_SEGUNDOS, float)
    assert cfg.HTTP_TIMEOUT == 30 and isinstance(cfg.HTTP_TIMEOUT, int)
    assert cfg.LOG_LEVEL == "DEBUG"


def test_configura_logging_com_log_level(recarregar):
    recarregar(LOG_LEVEL="WARNING")
    assert logging.getLogger().level == logging.WARNING


def test_valor_vazio_usa_padrao(recarregar):
    cfg = recarregar(HTTP_TIMEOUT="", IBGE_LIMITE_VALORES="   ")
    assert cfg.HTTP_TIMEOUT == 120
    assert cfg.IBGE_LIMITE_VALORES == 20000


@pytest.mark.parametrize(
    ("nome", "valor"),
    [
        ("IBGE_LIMITE_VALORES", "vinte mil"),
        ("HTTP_TIMEOUT", "1.5"),
        ("IBGE_PAUSA_SEGUNDOS", "0,5"),
        ("LOG_LEVEL", "TRACE"),
    ],
)
def test_valor_invalido_gera_erro_com_nome_e_sem_valor(recarregar, nome, valor):
    # O reload recria a classe ErroConfiguracao; compara pelo nome.
    with pytest.raises(RuntimeError) as erro:
        recarregar(**{nome: valor})
    assert type(erro.value).__name__ == "ErroConfiguracao"
    assert nome in str(erro.value)
    assert valor not in str(erro.value)


@pytest.mark.parametrize("nome", ["SUPABASE_DB_URL", "TEST_DB_URL"])
def test_obrigatoria_ausente_gera_erro_claro(recarregar, nome):
    cfg = recarregar()
    with pytest.raises(cfg.ErroConfiguracao, match=nome):
        getattr(cfg, nome)


def test_obrigatoria_presente(recarregar):
    cfg = recarregar(SUPABASE_DB_URL=URL_SECRETA)
    assert cfg.SUPABASE_DB_URL == URL_SECRETA


def test_importar_config_nao_exige_obrigatorias(recarregar):
    """O app publicado só tem SUPABASE_DB_URL_APP: importar o config não pode falhar."""
    cfg = recarregar(SUPABASE_DB_URL_APP=URL_SECRETA)
    assert cfg.SUPABASE_DB_URL_APP == URL_SECRETA


def test_db_url_app_vazia_usa_supabase_db_url(recarregar):
    cfg = recarregar(SUPABASE_DB_URL=URL_SECRETA, SUPABASE_DB_URL_APP="")
    assert cfg.SUPABASE_DB_URL_APP == URL_SECRETA


def test_db_url_app_tem_precedencia(recarregar):
    url_app = "postgresql://radar_app:outra@host.exemplo:5432/postgres"
    cfg = recarregar(SUPABASE_DB_URL=URL_SECRETA, SUPABASE_DB_URL_APP=url_app)
    assert cfg.SUPABASE_DB_URL_APP == url_app


def test_db_url_app_ausente_sem_fallback_gera_erro(recarregar):
    cfg = recarregar()
    with pytest.raises(cfg.ErroConfiguracao, match="SUPABASE_DB_URL_APP"):
        _ = cfg.SUPABASE_DB_URL_APP


def test_le_st_secrets_quando_variavel_ausente(recarregar, monkeypatch):
    instalar_streamlit_falso(monkeypatch, {"SUPABASE_DB_URL_APP": URL_SECRETA, "HTTP_TIMEOUT": 45})
    cfg = recarregar()
    assert cfg.SUPABASE_DB_URL_APP == URL_SECRETA
    assert cfg.HTTP_TIMEOUT == 45


def test_ambiente_tem_precedencia_sobre_st_secrets(recarregar, monkeypatch):
    instalar_streamlit_falso(monkeypatch, {"HTTP_TIMEOUT": 45})
    cfg = recarregar(HTTP_TIMEOUT="60")
    assert cfg.HTTP_TIMEOUT == 60


def test_st_secrets_sem_arquivo_cai_no_padrao(recarregar, monkeypatch):
    class SecretsSemArquivo:
        def get(self, nome):
            raise FileNotFoundError("No secrets found")

    instalar_streamlit_falso(monkeypatch, SecretsSemArquivo())
    cfg = recarregar()
    assert cfg.HTTP_TIMEOUT == 120
    with pytest.raises(cfg.ErroConfiguracao, match="SUPABASE_DB_URL"):
        _ = cfg.SUPABASE_DB_URL


def test_atributo_inexistente_gera_attribute_error(recarregar):
    cfg = recarregar()
    with pytest.raises(AttributeError):
        _ = cfg.NAO_EXISTE
