"""Travas de segurança do banco de teste (spec.md §12), separadas do conftest para serem testáveis.

Nenhuma mensagem daqui traz a URL: ela pode ter usuário e senha.
"""

from src import config, db

MOTIVO_SEM_URL = "TEST_DB_URL vazia: testes de integração (SQL) não rodam. Veja README, seção Testes"
MOTIVO_BANCO_INACESSIVEL = (
    "banco de teste inacessível em TEST_DB_URL: suba o Postgres local com 'docker compose up -d --wait'"
)
MENSAGEM_PRODUCAO = (
    "TEST_DB_URL aponta para o mesmo banco de SUPABASE_DB_URL. "
    "Os testes nunca rodam em produção: sessão abortada. Corrija o .env."
)


class ErroBancoDeProducao(RuntimeError):
    """TEST_DB_URL e SUPABASE_DB_URL apontam para o mesmo banco."""


def mesmo_banco(url_a: str, url_b: str) -> bool:
    """Igual como texto ou com o mesmo ``host:porta/banco`` (credenciais diferentes não enganam)."""
    return url_a == url_b or db.descrever_url(url_a) == db.descrever_url(url_b)


def verificar_isolamento(url_teste: str | None, url_producao: str | None) -> None:
    """Levanta ``ErroBancoDeProducao`` se os dois bancos coincidem. Sem uma das URLs, não há o que comparar."""
    if url_teste and url_producao and mesmo_banco(url_teste, url_producao):
        raise ErroBancoDeProducao(MENSAGEM_PRODUCAO)


def verificar_ambiente() -> None:
    verificar_isolamento(config.ler_variavel("TEST_DB_URL"), config.ler_variavel("SUPABASE_DB_URL"))
