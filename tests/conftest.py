"""Infraestrutura de testes (issue #4, spec.md §12).

Fixtures:
- ``banco_teste`` (sessão): conecta em ``TEST_DB_URL`` e aplica ``00_ddl/`` (idempotente, commitado).
- ``conn_teste`` (por teste): conexão numa transação sempre desfeita no fim.
- ``pilha_de_cenarios`` (por módulo): cenários que ficam montados entre os testes (issue #60).
- ``carregar_fixture(nome)``: lê ``tests/fixtures/<nome>.json``.
- ``mock_http``: ``responses`` ativo; requisição sem mock vira ``ConnectionError``.
- Cenários (sobre ``conn_teste``): ``carregado`` (silver das fixtures do IBGE), ``macro`` (IPCA e BCB) e
  ``silver_sintetica`` (5 municípios). Os helpers de gravação ficam em ``tests/apoio.py``.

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
from tests.apoio import (
    PASTA_FIXTURES,
    PilhaDeCenarios,
    carregar_macro,
    carregar_silver_ibge,
    carregar_silver_sintetica,
    conectar_teste,
)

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
        conn = conectar_teste(url)
    except psycopg.OperationalError:
        pytest.skip(travas.MOTIVO_BANCO_INACESSIVEL)
    with conn:
        runner.executar_pasta(conn, runner.PASTA_DDL)  # commit ao sair do "with"
    return url


@pytest.fixture
def conn_teste(banco_teste):
    """Conexão no banco de teste dentro de uma transação desfeita (ROLLBACK) no fim do teste.

    O runner aninha como savepoint. Nenhum teste precisa de DROP/TRUNCATE. Cada comando tem o teto
    ``TEMPO_MAXIMO_COMANDO`` (issue #106).
    """
    with conectar_teste(banco_teste) as conn, conn.transaction(force_rollback=True):
        yield conn


@pytest.fixture(scope="module")
def pilha_de_cenarios(banco_teste):
    """Cenários montados uma vez por módulo (issue #60). O módulo redefine ``conn_teste`` sobre ela."""
    with conectar_teste(banco_teste) as conn, conn.transaction(force_rollback=True):
        pilha = PilhaDeCenarios(conn)
        yield pilha
        pilha.desfazer()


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


# --- cenários de silver ---------------------------------------------------------------------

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
    return carregar_silver_ibge(conn_teste, pop_mg, pop_mt, censo_mg, pib_mg)


@pytest.fixture
def macro(conn_teste, carregar_fixture):
    """Bronze com IPCA 63 e 2265 e BCB 432 e 10813; 10_silver/ executada uma vez."""
    return carregar_macro(conn_teste, carregar_fixture)


@pytest.fixture
def silver_sintetica(conn_teste):
    """Calendário, dimensões, fatos e IPCA sintéticos na silver (banco de teste com silver vazia)."""
    return carregar_silver_sintetica(conn_teste)


@pytest.fixture
def sem_pastas_sql(monkeypatch, tmp_path):
    """Pastas de ``sql/`` vazias: o pipeline não roda nenhum .sql de silver, qualidade ou gold."""
    for pasta in ("10_silver", "20_gold", "90_qualidade"):
        (tmp_path / pasta).mkdir()
    monkeypatch.setattr(runner, "PASTA_SQL", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def sem_chave_groq(monkeypatch):
    """Nenhum teste chama a IA por acidente: o pipeline pula o resumo sem ``GROQ_API_KEY`` (spec.md §11.1)."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def sem_pausa_groq(monkeypatch):
    """Nenhum teste dorme de verdade entre chamadas ao Groq (a pausa de produção é de segundos)."""
    from src import config

    monkeypatch.setattr(config, "GROQ_PAUSA_SEGUNDOS", 0.0)
