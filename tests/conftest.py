"""Infraestrutura de testes (issue #4, spec.md §12).

Fixtures:
- ``banco_teste`` (sessão): conecta em ``TEST_DB_URL`` e aplica ``00_ddl/`` (idempotente, commitado).
- ``conn_teste`` (por teste): conexão numa transação sempre desfeita no fim.
- ``carregar_fixture(nome)``: lê ``tests/fixtures/<nome>.json``.
- ``mock_http``: ``responses`` ativo; requisição sem mock vira ``ConnectionError``.

Travas: ``TEST_DB_URL`` vazia ou banco fora do ar → testes ``integracao`` viram skip com motivo;
``TEST_DB_URL`` igual a ``SUPABASE_DB_URL`` → a sessão inteira aborta.
"""

import json
from pathlib import Path

import psycopg
import pytest
import responses

from src import config
from src.transformacao import runner
from tests import travas

PASTA_FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIXTURES_DE_BANCO = {"banco_teste", "conn_teste"}


def pytest_sessionstart(session):
    try:
        travas.verificar_ambiente()
    except travas.ErroBancoDeProducao as erro:
        pytest.exit(str(erro), returncode=2)


def pytest_collection_modifyitems(items):
    """Todo teste que usa o banco recebe o marcador ``integracao``, mesmo se esquecerem de marcar."""
    for item in items:
        if FIXTURES_DE_BANCO & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.integracao)


@pytest.fixture(scope="session")
def banco_teste() -> str:
    """URL do banco de teste, com a DDL aplicada. Pula se não há URL ou o banco não responde."""
    url = config.ler_variavel("TEST_DB_URL")
    if url is None:
        pytest.skip(travas.MOTIVO_SEM_URL)
    try:
        travas.verificar_ambiente()
    except travas.ErroBancoDeProducao as erro:
        pytest.exit(str(erro), returncode=2)
    try:
        conn = psycopg.connect(url, connect_timeout=5)
    except psycopg.OperationalError:
        pytest.skip(travas.MOTIVO_BANCO_INACESSIVEL)
    with conn:
        runner.executar_pasta(conn, runner.PASTA_DDL)  # commit ao sair do "with"
    return url


@pytest.fixture
def conn_teste(banco_teste):
    """Conexão no banco de teste dentro de uma transação desfeita (ROLLBACK) no fim do teste.

    O runner aninha como savepoint. Nenhum teste precisa de DROP/TRUNCATE.
    """
    with psycopg.connect(banco_teste, connect_timeout=5) as conn:
        with conn.transaction(force_rollback=True):
            yield conn


@pytest.fixture
def pasta_fixtures() -> Path:
    return PASTA_FIXTURES


@pytest.fixture
def carregar_fixture(pasta_fixtures):
    """``carregar_fixture("ibge_6579_mg")`` devolve o JSON de ``tests/fixtures/ibge_6579_mg.json``."""

    def carregar(nome: str):
        caminho = pasta_fixtures / f"{nome}.json"
        if not caminho.is_file():
            raise FileNotFoundError(f"Fixture não encontrada: {caminho}")
        return json.loads(caminho.read_text(encoding="utf-8"))

    return carregar


@pytest.fixture
def mock_http():
    """``responses.RequestsMock``: URL sem mock levanta ``ConnectionError``; mock não usado falha no fim."""
    with responses.RequestsMock() as mock:
        yield mock
