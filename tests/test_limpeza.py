"""Regra de limpeza da silver, ``silver.fn_valor_numerico``: ausente vira NULL, nunca zero (issues #14 e #147,
spec.md §4 item 4)."""

from decimal import Decimal

import pytest

from src.transformacao import runner


def limpar(conn, texto: str | None) -> Decimal | None:
    return conn.execute("SELECT silver.fn_valor_numerico(%s)", (texto,)).fetchone()[0]


@pytest.mark.parametrize(
    "texto",
    [
        "-", "..", "...", "X", "", None,  # símbolos do IBGE e vazio
        "1,5", " 6365", "6365 ", "6365\n", "1.", ".5", "+5", "1e3", "٣",
    ],
)
def test_ausente_ou_invalido_vira_null(conn_teste, texto):
    assert limpar(conn_teste, texto) is None


@pytest.mark.parametrize("texto", ["6365", "-0.32", "130197671", "0.47", "0"])
def test_numero_vira_numeric(conn_teste, texto):
    assert limpar(conn_teste, texto) == Decimal(texto)


def test_a_regra_existe_num_lugar_so():
    """Nenhum .sql da silver converte texto por conta própria."""
    for arquivo in runner.listar_arquivos("10_silver"):
        sql = arquivo.read_text(encoding="utf-8")
        assert "[0-9]" not in sql and r"\d" not in sql, arquivo.name
