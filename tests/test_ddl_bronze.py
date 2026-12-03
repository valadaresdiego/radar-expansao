"""Testes da DDL da camada bronze, 03_bronze.sql (issue #5).

Integração contra TEST_DB_URL (nunca produção), em transação sempre desfeita.
"""

import json

import psycopg
import pytest

from src.transformacao import runner


pytestmark = pytest.mark.integracao  # conn_teste vem do conftest (#4)


# tabela -> (constraint única, colunas próprias da partição, valores da partição, índice)
TABELAS = {
    "ibge_localidades": {
        "constraint": "ibge_localidades_payload_hash_uk",
        "fonte": "IBGE",
        "proprias": {},
        "indice": "ibge_localidades_coletado_em_idx",
    },
    "ibge_agregados": {
        "constraint": "ibge_agregados_particao_hash_uk",
        "fonte": "IBGE",
        "proprias": {
            "agregado": 6579,
            "variavel": 9324,
            "localidades": "N6[N3[31]]",
            "uf_id": 31,
            "periodos": "2024|2025|2026",
        },
        "indice": "ibge_agregados_particao_coletado_em_idx",
    },
    "bcb_sgs": {
        "constraint": "bcb_sgs_particao_hash_uk",
        "fonte": "BCB",
        "proprias": {
            "serie_codigo": 432,
            "data_inicial": "2024-01-01",
            "data_final": "2026-12-03",
        },
        "indice": "bcb_sgs_particao_coletado_em_idx",
    },
}

TODAS = list(TABELAS)


def criar_execucao(conn) -> str:
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


def inserir(conn, tabela: str, execucao_id, payload: dict, hash_: str, fonte: str | None = None):
    """INSERT ... ON CONFLICT DO NOTHING na tabela bronze; devolve quantas linhas entraram."""
    cfg = TABELAS[tabela]
    colunas = {
        "execucao_id": execucao_id,
        "fonte": fonte or cfg["fonte"],
        "endpoint": "/teste",
        "parametros": json.dumps({"k": "v"}),
        "url": "https://exemplo.test/teste?k=v",
        "http_status": 200,
        "payload": json.dumps(payload),
        "payload_hash": hash_,
        **cfg["proprias"],
    }
    nomes = ", ".join(colunas)
    marcadores = ", ".join(["%s"] * len(colunas))
    cursor = conn.execute(
        f"INSERT INTO bronze.{tabela} ({nomes}) VALUES ({marcadores})"  # noqa: S608 - nomes fixos do teste
        f" ON CONFLICT ON CONSTRAINT {cfg['constraint']} DO NOTHING",
        list(colunas.values()),
    )
    return cursor.rowcount


def contar(conn, tabela: str) -> int:
    return conn.execute(f"SELECT count(*) FROM bronze.{tabela}").fetchone()[0]  # noqa: S608


@pytest.mark.parametrize("tabela", TODAS)
def test_ddl_roda_duas_vezes_e_cria_a_tabela(conn_teste, tabela):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    assert conn_teste.execute("SELECT to_regclass(%s)", (f"bronze.{tabela}",)).fetchone()[0]
    assert conn_teste.execute(
        "SELECT 1 FROM pg_indexes WHERE schemaname = 'bronze' AND indexname = %s",
        (TABELAS[tabela]["indice"],),
    ).fetchone()


@pytest.mark.parametrize("tabela", TODAS)
def test_mesmo_payload_duas_vezes_gera_uma_linha(conn_teste, tabela):
    execucao_id = criar_execucao(conn_teste)
    assert inserir(conn_teste, tabela, execucao_id, {"v": 1}, "hash-a") == 1
    assert inserir(conn_teste, tabela, execucao_id, {"v": 1}, "hash-a") == 0
    assert contar(conn_teste, tabela) == 1


@pytest.mark.parametrize("tabela", TODAS)
def test_payload_diferente_na_mesma_particao_gera_duas_linhas(conn_teste, tabela):
    execucao_id = criar_execucao(conn_teste)
    inserir(conn_teste, tabela, execucao_id, {"v": 1}, "hash-a")
    inserir(conn_teste, tabela, execucao_id, {"v": 2}, "hash-b")
    assert contar(conn_teste, tabela) == 2


@pytest.mark.parametrize("tabela", TODAS)
def test_coletado_em_tem_padrao_agora(conn_teste, tabela):
    inserir(conn_teste, tabela, criar_execucao(conn_teste), {"v": 1}, "hash-a")
    (preenchido,) = conn_teste.execute(
        f"SELECT coletado_em IS NOT NULL FROM bronze.{tabela}"  # noqa: S608
    ).fetchone()
    assert preenchido


@pytest.mark.parametrize("tabela", TODAS)
def test_fonte_invalida_e_recusada(conn_teste, tabela):
    execucao_id = criar_execucao(conn_teste)
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn_teste.transaction():
            inserir(conn_teste, tabela, execucao_id, {"v": 1}, "hash-a", fonte="IPEA")


@pytest.mark.parametrize("tabela", TODAS)
def test_execucao_inexistente_e_recusada(conn_teste, tabela):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with conn_teste.transaction():
            inserir(
                conn_teste, tabela, "00000000-0000-0000-0000-000000000000", {"v": 1}, "hash-a"
            )


@pytest.mark.parametrize("tabela", TODAS)
def test_payload_hash_e_obrigatorio(conn_teste, tabela):
    execucao_id = criar_execucao(conn_teste)
    with pytest.raises(psycopg.errors.NotNullViolation):
        with conn_teste.transaction():
            inserir(conn_teste, tabela, execucao_id, {"v": 1}, None)
