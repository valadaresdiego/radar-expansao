"""Espelho em Python da regra de limpeza de valores da silver (spec.md §4 item 4, §12).

A transformação é SQL (``sql/10_silver/``); este módulo não é usado pelo pipeline. Ele fixa
a regra em teste unitário sem banco (``tests/test_limpeza.py``), e o mesmo teste confere que
os ``.sql`` usam exatamente ``PADRAO_VALOR_NUMERICO``.

Regra: texto que não casa com o padrão vira ``None`` (NULL), nunca zero. Isso cobre os
símbolos do IBGE ``-``, ``..``, ``...``, ``X`` e vazio.
"""

import re
from decimal import Decimal

PADRAO_VALOR_NUMERICO = r"^-?\d+(\.\d+)?$"

# fullmatch: "$" do Python aceitaria "\n" no fim. ASCII: "\d" não aceita dígitos de outros alfabetos.
_VALOR_NUMERICO = re.compile(PADRAO_VALOR_NUMERICO, re.ASCII)


def limpar_valor(texto: str | None) -> Decimal | None:
    """``"6365"`` → ``Decimal("6365")``; ``"..."``, ``"-"``, ``"X"``, ``""`` ou ``None`` → ``None``."""
    if texto is None or not _VALOR_NUMERICO.fullmatch(texto):
        return None
    return Decimal(texto)
