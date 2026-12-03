"""Regra de limpeza de valores da silver: ausente vira None, nunca zero (issue #14, spec.md §4 item 4)."""

from decimal import Decimal

import pytest

from src.transformacao import limpeza, runner

ARQUIVOS_COM_A_REGRA = (
    "10_silver/11_fato_indicador_municipal.sql",
    "10_silver/12_fato_indicador_macro.sql",
)


@pytest.mark.parametrize(
    "texto",
    [
        "-", "..", "...", "X", "", None,  # símbolos do IBGE e vazio
        "1,5", " 6365", "6365 ", "6365\n", "1.", ".5", "+5", "1e3", "٣",
    ],
)
def test_ausente_ou_invalido_vira_none(texto):
    assert limpeza.limpar_valor(texto) is None


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("6365", Decimal("6365")),
        ("-0.32", Decimal("-0.32")),
        ("130197671", Decimal("130197671")),
        ("0.47", Decimal("0.47")),
    ],
)
def test_numero_vira_decimal(texto, esperado):
    valor = limpeza.limpar_valor(texto)
    assert isinstance(valor, Decimal)
    assert valor == esperado


@pytest.mark.parametrize("simbolo", ["-", "..", "...", "X", ""])
def test_simbolo_nunca_vira_zero(simbolo):
    assert limpeza.limpar_valor(simbolo) != 0


@pytest.mark.parametrize("arquivo", ARQUIVOS_COM_A_REGRA)
def test_sql_usa_a_mesma_regex(arquivo):
    sql = (runner.PASTA_SQL / arquivo).read_text(encoding="utf-8")
    assert f"~ '{limpeza.PADRAO_VALOR_NUMERICO}'" in sql
