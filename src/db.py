"""Conexão com o Postgres (Supabase em produção, Docker local nos testes).

Os helpers de ``ops.execucao`` entram depois que as tabelas ``ops`` existirem (issue #12).
"""

import logging
from urllib.parse import urlsplit

import psycopg

from src import config

log = logging.getLogger(__name__)


def descrever_url(url: str) -> str:
    """Resumo seguro para log: ``host:porta/banco``, sem usuário nem senha."""
    try:
        partes = urlsplit(url)
        host = partes.hostname or "?"
        porta = partes.port or 5432
    except ValueError:
        return "<url inválida>"
    banco = partes.path.lstrip("/") or "?"
    return f"{host}:{porta}/{banco}"


def conectar(url: str | None = None, **kwargs) -> psycopg.Connection:
    """Abre uma conexão ``psycopg`` 3. Sem ``url``, usa ``SUPABASE_DB_URL``.

    ``kwargs`` vão direto para ``psycopg.connect`` (por exemplo ``autocommit=True``).
    """
    if url is None:
        url = config.SUPABASE_DB_URL
    log.debug("Conectando ao banco em %s", descrever_url(url))
    return psycopg.connect(url, **kwargs)
