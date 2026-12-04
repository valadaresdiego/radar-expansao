"""Página Ranking (issue #26; spec.md §8; PRD §7.3, C1 e C2).

Top 10 do filtro com a nota de cada critério, barras empilhadas das contribuições, lista
"sem dados suficientes" e o bloco "Como o ranking é calculado".

Cada bloco é uma função ``renderizar_*``: as issues #36 (pesos ajustáveis), #37 (CSV) e #38 (mapa)
acrescentam blocos chamados no fim do arquivo. Nenhum peso nem a regra do ranking ficam aqui: os
números vêm de ``dados.ler_pesos()`` (``gold.pesos_ranking``) e das colunas de ``gold.fn_ranking``.
"""

import pandas as pd
import plotly.graph_objects as go
import raiz  # noqa: F401  (põe a raiz do repositório no sys.path)
import streamlit as st

from src.app import componentes, dados
from src.app.componentes import CRITERIOS, formatar_numero, formatar_peso

TOP_TABELA = 10
TOP_DESTAQUE = 5
TRACO = componentes.TRACO

# Uma cor por critério (paleta segura para daltonismo, legível nos temas claro e escuro).
CORES_CRITERIOS = {
    "populacao": "#4C78A8",
    "pib_per_capita": "#F58518",
    "crescimento_pop": "#54A24B",
    "dinamismo": "#B279A2",
}


# --- Montagem dos dados da tela (sem Streamlit: fácil de reaproveitar nas extensões) -----------


def montar_tabela_top(ranking: pd.DataFrame, limite: int = TOP_TABELA) -> pd.DataFrame:
    """Tabela exibida: posição, município, UF, principal motivo, nota de cada critério e nota final."""
    linhas = []
    for _, linha in ranking.head(limite).iterrows():
        principal = componentes.identificar_criterio_principal(linha)
        registro = {
            "Posição": f"{'★ ' if linha['posicao'] <= TOP_DESTAQUE else ''}{int(linha['posicao'])}º",
            "Município": linha["nome"],
            "UF": linha["uf_sigla"],
            "Principal motivo": CRITERIOS[principal].nome if principal else TRACO,
        }
        for criterio in CRITERIOS.values():
            registro[criterio.nome] = formatar_numero(linha[criterio.coluna_nota], 1)
        registro["Nota final"] = formatar_numero(linha["score"], 1)
        linhas.append(registro)
    return pd.DataFrame(linhas)


def destacar_top(tabela: pd.DataFrame):
    """Styler: fundo e negrito nas linhas do top 5 (a estrela na posição cobre quem não vê a cor)."""

    def estilo(linha: pd.Series) -> list[str]:
        destaque = linha.name < TOP_DESTAQUE
        return ["background-color: rgba(76, 120, 168, 0.18); font-weight: 600" if destaque else ""] * len(linha)

    return tabela.style.apply(estilo, axis=1)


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
        separators=",.",  # decimal vírgula, milhar ponto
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
            "População": [formatar_numero(p) for p in sem_dados["populacao"]],
            "Motivo": [m if not componentes.eh_ausente(m) else TRACO for m in sem_dados["motivo_exclusao"]],
        }
    )


def primeiro_valor(serie: pd.Series):
    """Primeiro valor não ausente da coluna (ou ``None``)."""
    validos = serie.dropna()
    return validos.iloc[0] if not validos.empty else None


# --- Blocos da página --------------------------------------------------------------------------


def renderizar_tabela(ranking: pd.DataFrame) -> None:
    st.subheader("Cidades prioritárias")
    st.caption(
        f"Top {TOP_TABELA} do filtro. As {TOP_DESTAQUE} primeiras (★) estão destacadas. "
        "Cada nota vai de 0 a 100 e compara a cidade com as demais elegíveis do filtro."
    )
    tabela = montar_tabela_top(ranking)
    st.dataframe(destacar_top(tabela), hide_index=True, width="stretch")


def renderizar_grafico(ranking: pd.DataFrame) -> None:
    st.subheader("De onde vem a nota")
    st.caption("Cada cor é quanto um critério soma à nota final (nota do critério × peso). A soma das cores é a nota final.")
    st.plotly_chart(montar_grafico(ranking), width="stretch", config={"displayModeBar": False})


def renderizar_fontes(ranking: pd.DataFrame) -> None:
    """Fonte e ano de referência de cada indicador (PRD R7)."""
    primeira = ranking.iloc[0]
    fonte_pop, fonte_pib = primeiro_valor(ranking["fonte_populacao"]), primeiro_valor(ranking["fonte_pib"])
    with st.container():
        st.caption(f"**{CRITERIOS['populacao'].nome}**: " + componentes.legenda_fonte(fonte_pop, primeira["ano_populacao"]))
        st.caption(
            f"**{CRITERIOS['pib_per_capita'].nome}**: " + componentes.legenda_fonte(fonte_pib, primeira["ano_pib"])
        )
        st.caption(
            f"**{CRITERIOS['crescimento_pop'].nome}**: período {primeiro_valor(ranking['janela_pop']) or TRACO} · "
            f"{componentes.legenda_fonte(fonte_pop)}"
        )
        st.caption(
            f"**{CRITERIOS['dinamismo'].nome}**: período {primeiro_valor(ranking['janela_pib']) or TRACO} · "
            f"{componentes.legenda_fonte(fonte_pib)}"
        )


def renderizar_sem_dados(sem_dados: pd.DataFrame) -> None:
    st.subheader("Sem dados suficientes")
    if sem_dados.empty:
        st.caption("Todos os municípios do filtro têm os quatro indicadores.")
        return
    st.caption(
        f"{len(sem_dados)} município(s) do filtro ficam fora do ranking porque falta algum indicador. "
        "Eles não recebem nota zero: simplesmente não são comparados."
    )
    st.dataframe(montar_tabela_sem_dados(sem_dados), hide_index=True, width="stretch")


def montar_pesos(pesos: pd.DataFrame) -> dict[str, float]:
    """``{criterio: peso}`` de ``gold.pesos_ranking`` (só critérios conhecidos)."""
    return {c: float(p) for c, p in zip(pesos["criterio"], pesos["peso"]) if c in CRITERIOS}


def renderizar_como_calculado(pesos: pd.DataFrame, filtros: componentes.Filtros) -> None:
    """Bloco "Como o ranking é calculado": os pesos vêm de ``gold.pesos_ranking``, nunca do código."""
    st.subheader("Como o ranking é calculado")
    por_criterio = montar_pesos(pesos)
    if not por_criterio:
        st.warning("Os pesos do ranking não estão disponíveis agora, então não é possível detalhar o cálculo.")
        return

    faixa = componentes.formatar_faixa_populacao(filtros.pop_min, filtros.pop_max)
    st.markdown(
        "**1. Quem entra.** Municípios do filtro escolhido, com "
        f"**{faixa}** e com os quatro indicadores disponíveis. Quem não tem algum indicador aparece na "
        "lista \"Sem dados suficientes\", nunca com nota zero."
    )
    linhas = [
        f"- **{c.nome}** ({formatar_peso(por_criterio.get(chave))}): {c.indicador}. {c.descricao}"
        for chave, c in CRITERIOS.items()
    ]
    st.markdown("**2. Os quatro critérios e seus pesos.**\n" + "\n".join(linhas))
    st.markdown(
        "**3. Nota de 0 a 100 por critério.** Dentro do grupo de municípios que entram, cada critério vira "
        "uma nota pela posição da cidade: a melhor fica com 100 e a pior com 0 (percentil). Cidades empatadas "
        "recebem a mesma nota."
    )
    formula = " + ".join(f"{formatar_peso(por_criterio.get(chave))} × nota de {c.nome.lower()}" for chave, c in CRITERIOS.items())
    st.markdown(f"**4. Nota final.** Soma das notas multiplicadas pelos pesos: {formula}. Vai de 0 a 100.")
    st.markdown(
        "**5. Limitações.**\n"
        "- O ranking não mede concorrência: uma cidade bem colocada pode já ter muitas academias.\n"
        "- O PIB municipal sai com cerca de 2 anos de atraso; o ano de cada indicador aparece na tela.\n"
        "- PIB per capita não é renda das famílias: cidades com indústria ou energia de grande porte "
        "podem parecer mais ricas do que são.\n"
        "- É um filtro inicial, não a decisão final: a visita de campo continua necessária."
    )


# --- Página ------------------------------------------------------------------------------------

st.set_page_config(page_title="Ranking · Radar Expansão", layout="wide")
filtros = componentes.iniciar_pagina()

st.title("Ranking de expansão")
st.caption("Quais cidades abrir primeiro e por quê.")

ranking = dados.calcular_ranking(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max)
sem_dados = dados.ler_sem_dados(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max)
pesos = dados.ler_pesos()

if ranking.empty:
    componentes.renderizar_filtro_vazio()
else:
    renderizar_tabela(ranking)
    renderizar_grafico(ranking)
    renderizar_fontes(ranking)
renderizar_sem_dados(sem_dados)
renderizar_como_calculado(pesos, filtros)
