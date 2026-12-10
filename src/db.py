"""Conexão com o Postgres (Supabase em produção, Docker local nos testes) e registro em ``ops``.

Os helpers de ``ops`` (spec.md §3.5, §11) recebem ``conn`` e rodam um único comando cada.
Com a conexão em ``autocommit`` (como o pipeline abre), cada registro é confirmado na hora:
o ``rodando`` e a ``falha`` ficam gravados mesmo que a execução quebre depois.
"""

import logging
import uuid
from urllib.parse import urlsplit

import psycopg
from psycopg.types.json import Jsonb

from src import config

log = logging.getLogger(__name__)

TAMANHO_MAX_ERRO = 1000
TAMANHO_MAX_DETALHE_CHECAGEM = 500
# ``rodando`` há mais que isto = processo que morreu no meio (issue #84, spec.md §11). Tem de passar do
# maior ``timeout-minutes`` dos workflows (40 min).
MINUTOS_EXECUCAO_TRAVADA = 60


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


# --- ops: execuções, etapas e checagens (spec.md §3.5, §11; PRD R9) ----------------


def iniciar_execucao(conn: psycopg.Connection, gatilho: str, escopo: str, modo: str) -> uuid.UUID:
    """Abre o registro em ``ops.execucao`` com status ``rodando`` e devolve o ``execucao_id``."""
    execucao_id = conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES (%s, %s, %s) RETURNING execucao_id",
        (gatilho, escopo, modo),
    ).fetchone()[0]
    log.info("Execução %s iniciada (gatilho=%s, escopo=%s, modo=%s)", execucao_id, gatilho, escopo, modo)
    return execucao_id


def registrar_etapa(
    conn: psycopg.Connection,
    execucao_id,
    camada: str,
    tabela: str,
    status: str,
    *,
    linhas_inseridas: int = 0,
    linhas_atualizadas: int = 0,
    linhas_descartadas: int = 0,
    nulos: dict | None = None,
    duracao_ms: int | None = None,
    detalhe: str | None = None,
) -> int:
    """Grava uma linha em ``ops.execucao_etapa`` e devolve o ``id``."""
    return conn.execute(
        """
        INSERT INTO ops.execucao_etapa
            (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas,
             linhas_descartadas, nulos, duracao_ms, detalhe)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            execucao_id,
            camada,
            tabela,
            status,
            linhas_inseridas,
            linhas_atualizadas,
            linhas_descartadas,
            None if nulos is None else Jsonb(nulos),
            duracao_ms,
            detalhe,
        ),
    ).fetchone()[0]


def finalizar_execucao(conn: psycopg.Connection, execucao_id, status: str, erro: str | None = None) -> None:
    """Fecha o registro: ``status``, ``finalizado_em = now()`` e ``erro`` (truncado)."""
    if erro is not None:
        erro = erro[:TAMANHO_MAX_ERRO]
    conn.execute(
        "UPDATE ops.execucao SET status = %s, finalizado_em = now(), erro = %s WHERE execucao_id = %s",
        (status, erro, execucao_id),
    )
    log.info("Execução %s finalizada: %s", execucao_id, status)


def encerrar_execucoes_travadas(conn: psycopg.Connection) -> int:
    """Fecha como ``falha`` as execuções ``rodando`` há mais de ``MINUTOS_EXECUCAO_TRAVADA``. Devolve quantas.

    O processo delas morreu sem registrar o fim (timeout do Actions, queda de conexão). ``finalizado_em``
    fica NULL, porque a hora do fim não é conhecida.
    """
    travadas = conn.execute(
        "UPDATE ops.execucao SET status = 'falha', erro = %s"
        " WHERE status = 'rodando' AND iniciado_em < now() - make_interval(mins => %s)"
        " RETURNING execucao_id",
        (
            f"Execução interrompida: sem registro do fim depois de {MINUTOS_EXECUCAO_TRAVADA} minutos",
            MINUTOS_EXECUCAO_TRAVADA,
        ),
    ).fetchall()
    for (execucao_id,) in travadas:
        log.warning("Execução %s estava travada em rodando; marcada como falha", execucao_id)
    return len(travadas)


def registrar_checagens(conn: psycopg.Connection, execucao_id, camada: str, resultados) -> None:
    """Grava em ``ops.checagem_qualidade`` as checagens devolvidas pelo runner (``ResultadoChecagem``).

    Usado para a gold, fora da transação dela: o ROLLBACK não apaga o registro da falha (spec.md §11).
    """
    if not resultados:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou, detalhe)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (
                    execucao_id,
                    camada,
                    r.checagem,
                    r.bloqueante,
                    r.passou,
                    None if r.detalhe is None else r.detalhe[:TAMANHO_MAX_DETALHE_CHECAGEM],
                )
                for r in resultados
            ],
        )


def contar_checagens_bloqueantes_falhas(conn: psycopg.Connection, execucao_id, camada: str) -> int:
    """Quantas checagens bloqueantes da ``camada`` falharam nesta execução."""
    return conn.execute(
        "SELECT count(*) FROM ops.checagem_qualidade"
        " WHERE execucao_id = %s AND camada = %s AND bloqueante AND NOT passou",
        (execucao_id, camada),
    ).fetchone()[0]
