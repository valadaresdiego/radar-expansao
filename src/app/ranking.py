"""Tabela e gráfico da página Ranking, montados a partir do DataFrame do ranking (spec.md §8).

A regra do ranking não fica aqui: notas, contribuições e posição vêm prontas de ``gold.fn_ranking``.
"""

import pandas as pd
import plotly.graph_objects as go

from src.app.formatacao import TRACO, eh_ausente, estilizar_tabela, formatar_nota, formatar_numero
from src.criterios import CRITERIOS, identificar_criterio_principal, rotular_motivo

TOP_TABELA = 10
TOP_DESTAQUE = 5
# Uma cor por critério (paleta segura para daltonismo, legível nos temas claro e escuro).
CORES_CRITERIOS = {
    "populacao": "#4C78A8",
    "pib_per_capita": "#F58518",
    "crescimento_pop": "#54A24B",
    "dinamismo": "#B279A2",
}


def montar_tabela_top(ranking: pd.DataFrame, limite: int = TOP_TABELA) -> pd.DataFrame:
    """Posição, município, UF, principal motivo, nota de cada critério e nota final, com os números como
    números: é por eles que o clique no cabeçalho ordena. O texto pt-BR vem de ``estilizar_top``."""
    linhas = []
    for _, linha in ranking.head(limite).iterrows():
        principal = identificar_criterio_principal(linha)
        registro = {
            "Posição": linha["posicao"],
            "Município": linha["nome"],
            "UF": linha["uf_sigla"],
            "Principal motivo": rotular_motivo(principal) if principal else TRACO,
        }
        for criterio in CRITERIOS.values():
            registro[criterio.nome] = linha[criterio.coluna_nota]
        registro["Nota final"] = linha["score"]
        linhas.append(registro)
    return pd.DataFrame(linhas)


def formatar_posicao(posicao) -> str:
    """``3`` → ``"★ 3º"``; fora do top 5, sem a estrela: ``"6º"``."""
    return f"{'★ ' if posicao <= TOP_DESTAQUE else ''}{int(posicao)}º"


def estilizar_top(tabela: pd.DataFrame):
    """Styler: números em pt-BR e fundo e negrito no top 5 (a estrela na posição cobre quem não vê a cor)."""
    colunas_nota = [*(criterio.nome for criterio in CRITERIOS.values()), "Nota final"]
    formatos = {"Posição": formatar_posicao, **dict.fromkeys(colunas_nota, formatar_nota)}

    def estilo(linha: pd.Series) -> list[str]:
        destaque = linha["Posição"] <= TOP_DESTAQUE
        return ["background-color: rgba(76, 120, 168, 0.18); font-weight: 600" if destaque else ""] * len(linha)

    return estilizar_tabela(tabela, formatos).apply(estilo, axis=1)


def montar_grafico(ranking: pd.DataFrame, limite: int = TOP_TABELA) -> go.Figure:
    """Barras horizontais empilhadas: cada segmento é a contribuição (nota × peso) de um critério.

    A soma dos segmentos de cada município é a nota final (spec.md §5.4: o score é a soma das
    contribuições já arredondadas).
    """
    topo = ranking.head(limite)
    nomes = [f"{int(p)}º {n} ({uf})" for p, n, uf in zip(topo["posicao"], topo["nome"], topo["uf_sigla"])]
    figura = go.Figure()
    for chave, criterio in CRITERIOS.items():
        contribuicoes = topo[criterio.coluna_contribuicao]
        figura.add_trace(
            go.Bar(
                name=criterio.nome,
                y=nomes,
                x=contribuicoes,
                orientation="h",
                marker_color=CORES_CRITERIOS[chave],
                customdata=[
                    [formatar_numero(nota, 1), formatar_numero(contrib, 1)]
                    for nota, contrib in zip(topo[criterio.coluna_nota], contribuicoes)
                ],
                hovertemplate=(
                    "<b>%{y}</b><br>" + criterio.nome + "<br>Nota do critério: %{customdata[0]}"
                    "<br>Contribuição: %{customdata[1]} pontos<extra></extra>"
                ),
            )
        )
    figura.add_trace(  # rótulo da nota final no fim de cada barra (sem segmento próprio)
        go.Scatter(
            y=nomes,
            x=topo["score"],
            mode="text",
            text=[formatar_numero(s, 1) for s in topo["score"]],
            textposition="middle right",
            showlegend=False,
            hoverinfo="skip",
            name="Nota final",
        )
    )
    figura.update_layout(
        barmode="stack",
        height=70 + 38 * len(nomes),
        margin={"l": 0, "r": 20, "t": 10, "b": 0},
        xaxis={"title": "Pontos da nota final (0 a 100)", "range": [0, 105], "tickformat": ",.0f"},
        yaxis={"autorange": "reversed", "title": None},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return figura


def montar_tabela_sem_dados(sem_dados: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Município": sem_dados["nome"],
            "UF": sem_dados["uf_sigla"],
            "População": sem_dados["populacao"],
            "Motivo": [m if not eh_ausente(m) else TRACO for m in sem_dados["motivo_exclusao"]],
        }
    )


def primeiro_valor(serie: pd.Series):
    """Primeiro valor não ausente da coluna (ou ``None``)."""
    validos = serie.dropna()
    return validos.iloc[0] if not validos.empty else None
