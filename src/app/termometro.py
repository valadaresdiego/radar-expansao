"""Gráficos mensais da página Termômetro, a partir de ``gold.contexto_macro`` (spec.md §8)."""

import plotly.graph_objects as go

from src.app import formatacao as f

MESES_GRAFICO = 24
ABREVIACAO_MES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
COR_PRINCIPAL = "#1f77b4"
COR_SECUNDARIA = "#ff7f0e"
COR_BARRAS = "#6baed6"


def rotulo_mes(mes) -> str:
    return f"{ABREVIACAO_MES[mes.month - 1]}/{mes.year}"


def sem_nan(serie) -> list:
    """Lista para o plotly com ausente como ``None`` (lacuna no gráfico, nunca zero)."""
    return [None if f.eh_ausente(v) else float(v) for v in serie]


def ajustar_layout(fig: go.Figure, titulo_y: str, rotulos: list[str]) -> go.Figure:
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
        yaxis={"title": titulo_y, "tickformat": ",.2f"},
        xaxis={"type": "category", "categoryarray": rotulos, "tickangle": -45},
        hovermode="x unified",
        height=340,
    )
    return fig


def grafico_selic(macro) -> go.Figure:
    rotulos = [rotulo_mes(m) for m in macro["mes"]]
    fig = go.Figure(
        go.Scatter(
            x=rotulos, y=sem_nan(macro["selic_meta"]), name="Selic meta", mode="lines+markers",
            line={"color": COR_PRINCIPAL, "shape": "hv"}, hovertemplate="%{y:,.2f}% a.a.",
        )
    )
    return ajustar_layout(fig, "% ao ano", rotulos)


def grafico_dolar(macro) -> go.Figure:
    rotulos = [rotulo_mes(m) for m in macro["mes"]]
    fig = go.Figure()
    fig.add_scatter(
        x=rotulos, y=sem_nan(macro["dolar_fim_mes"]), name="Fim do mês", mode="lines+markers",
        line={"color": COR_PRINCIPAL}, hovertemplate="R$ %{y:,.4f}",
    )
    fig.add_scatter(
        x=rotulos, y=sem_nan(macro["dolar_media"]), name="Média do mês", mode="lines",
        line={"color": COR_SECUNDARIA, "dash": "dash"}, hovertemplate="R$ %{y:,.4f}",
    )
    return ajustar_layout(fig, "R$ por US$", rotulos)


def grafico_ipca(macro) -> go.Figure:
    rotulos = [rotulo_mes(m) for m in macro["mes"]]
    fig = go.Figure()
    fig.add_bar(
        x=rotulos, y=sem_nan(macro["ipca_mensal"]), name="IPCA do mês", marker_color=COR_BARRAS,
        hovertemplate="%{y:,.2f}%",
    )
    fig.add_scatter(
        x=rotulos, y=sem_nan(macro["ipca_12m"]), name="Acumulado em 12 meses", mode="lines+markers",
        line={"color": COR_SECUNDARIA}, hovertemplate="%{y:,.2f}%",
    )
    return ajustar_layout(fig, "% (variação do IPCA)", rotulos)
