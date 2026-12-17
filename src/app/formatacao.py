"""Formatadores pt-BR do dashboard, sem desenhar nada na tela (spec.md §8).

``1.234,5``, percentual com 1 casa, datas em horário de Brasília, legenda "Fonte · ano" (R7) e
``estilizar_tabela``, que ordena número como número e mostra o texto pt-BR (issue #80). Ausente aparece
como ``—``, nunca zero.
"""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pandas as pd
from pandas.io.formats.style import Styler

TRACO = "—"  # valor ausente na tela: nunca zero (AGENTS.md "Nunca")
FUSO_BRASILIA = ZoneInfo("America/Sao_Paulo")


def eh_ausente(valor) -> bool:
    """``None``, ``NaN``, ``NaT`` e ``pd.NA`` contam como ausentes."""
    if valor is None:
        return True
    try:
        return bool(pd.isna(valor))
    except (TypeError, ValueError):
        return False


def formatar_numero(valor, casas: int = 0, com_sinal: bool = False) -> str:
    """``1234.5`` → ``"1.234,5"`` (com ``casas=1``). Ausente → ``"—"``. ``-0,0`` vira ``0,0``."""
    if eh_ausente(valor):
        return TRACO
    numero = round(float(valor), casas)
    if numero == 0:
        numero = 0.0  # tira o sinal de -0.0
    texto = f"{numero:{'+' if com_sinal and numero != 0 else ''},.{casas}f}"
    return texto.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def formatar_percentual(valor, casas: int = 1, com_sinal: bool = False) -> str:
    """Valor já em pontos percentuais: ``12.34`` → ``"12,3%"``. Ausente → ``"—"``."""
    texto = formatar_numero(valor, casas, com_sinal)
    return texto if texto == TRACO else f"{texto}%"


def formatar_peso(peso) -> str:
    """Peso de ``gold.pesos_ranking`` (0–1) em percentual, com as casas necessárias (até 2, pois o
    peso é ``numeric(5,4)``): ``0.2`` → ``"20%"``; ``0.125`` → ``"12,5%"``; ``0.0001`` → ``"0,01%"``."""
    if eh_ausente(peso):
        return TRACO
    percentual = round(float(peso) * 100, 2)
    casas = next(n for n in (0, 1, 2) if round(percentual, n) == percentual)
    return formatar_percentual(percentual, casas)


def formatar_moeda(valor, casas: int = 0) -> str:
    """``45123.4`` → ``"R$ 45.123"``. Ausente → ``"—"``."""
    texto = formatar_numero(valor, casas)
    return texto if texto == TRACO else f"R$ {texto}"


def formatar_nota(valor) -> str:
    """Nota ou percentil de 0 a 100 com 1 casa: ``78.34`` → ``"78,3"``. Ausente → ``"—"``."""
    return formatar_numero(valor, 1)


def formatar_ano(valor) -> str:
    """``2025`` → ``"2025"`` (ano não leva separador de milhar). Ausente → ``"—"``."""
    return TRACO if eh_ausente(valor) else str(int(valor))


def formatar_data(valor) -> str:
    """``date``/``datetime`` → ``"03/12/2026"`` (instantes com fuso são convertidos para Brasília)."""
    if eh_ausente(valor):
        return TRACO
    if isinstance(valor, datetime):
        valor = converter_para_brasilia(valor)
    return valor.strftime("%d/%m/%Y")


def formatar_data_hora(valor) -> str:
    """Instante → ``"03/12/2026 às 09:15"`` no horário de Brasília."""
    if eh_ausente(valor):
        return TRACO
    return converter_para_brasilia(valor).strftime("%d/%m/%Y às %H:%M")


def converter_para_brasilia(instante: datetime) -> datetime:
    """``timestamptz`` (UTC) → horário de Brasília. Sem fuso, assume UTC (convenção do banco)."""
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(FUSO_BRASILIA)


def formatar_faixa_populacao(pop_min: int, pop_max: int) -> str:
    """``(100000, 500000)`` → ``"100 mil a 500 mil habitantes"``."""
    return f"{formatar_numero(pop_min / 1000)} mil a {formatar_numero(pop_max / 1000)} mil habitantes"


def legenda_fonte(fonte: str | None, ano=None) -> str:
    """Legenda "Fonte · ano" de um indicador (R7): ``"Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023"``."""
    partes = [f"Fonte: {fonte}" if fonte else "Fonte não informada"]
    if not eh_ausente(ano):
        try:
            partes.append(f"ano {int(ano)}")  # 2023, numpy.int64 ou 2023.0 (coluna com nulos)
        except (TypeError, ValueError):
            partes.append(f"ano {ano}")
    return " · ".join(partes)


def estilizar_tabela(tabela: pd.DataFrame, formatos: Mapping[str, Callable[[object], str]]) -> Styler:
    """Tabela para o ``st.dataframe`` que ordena número como número e mostra o texto pt-BR (issue #80).

    Cada coluna de ``formatos`` vai ao navegador como ``float`` (o clique no cabeçalho ordena pelo
    valor) e aparece como o texto do formatador, via ``Styler.format``: ``"1.000"``, ``"R$ 31.418"``,
    ``"+1,56%"``. Ausente continua ``NaN`` no dado, nunca zero, e aparece como ``—`` (mostre com
    ``renderizar_tabela``). As demais colunas seguem como vieram. Coluna com texto em vez de número
    levanta erro: formate só na exibição.

    Não combine com ``st.column_config.NumberColumn(format=...)`` nessas colunas: com ``format`` o
    Streamlit ignora o texto do ``Styler``. O resultado aceita ``.apply`` (destaque de linhas).
    """
    dados = tabela.copy()
    for coluna in formatos:
        dados[coluna] = pd.to_numeric(dados[coluna]).astype("float64")
    return dados.style.format(dict(formatos))
