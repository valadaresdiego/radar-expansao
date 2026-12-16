"""Mercado da UF: as perguntas M1–M4 do PRD numa tela (spec.md §8, issue #27).

Tudo vem de ``gold.indicadores_municipio`` (``dados.ler_indicadores``, uma leitura só).

- M1, M2 e M3 olham todos os municípios do recorte, sem o filtro de faixa de população.
- M4 ("cidades médias") usa a faixa de população do filtro (padrão 100–500 mil).
- Recorte: UF escolhida; com UF = "Todas", a região escolhida; sem região, o Brasil. O título dos
  blocos acompanha. ``pib_pc_uf`` é a média da UF de cada município, então a linha de referência
  do M4 só aparece com uma UF escolhida; nos outros recortes a coluna fica na tabela.
"""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.app import componentes, dados

TOP = 10
COR_BARRA = "#2a6f97"
COR_REFERENCIA = "#c1121f"
SEPARADORES_PT_BR = ",."  # plotly: decimal "," e milhar "."


def descrever_recorte(filtros: componentes.Filtros, recortes: pd.DataFrame) -> str:
    """``"MG"``, ``"Sudeste"`` ou ``"Brasil"``, conforme o filtro."""
    if filtros.uf:
        return filtros.uf
    if filtros.regiao:
        nomes = componentes.listar_regioes(recortes)
        return nomes.get(filtros.regiao, filtros.regiao)
    return "Brasil"


def escolher_fonte(df: pd.DataFrame, coluna_fonte: str, coluna_ano: str) -> tuple[str | None, object]:
    """Fonte mais frequente e o ano mais recente do recorte (R7)."""
    fontes = df[coluna_fonte].dropna()
    ano = df[coluna_ano].dropna()
    return (fontes.mode().iloc[0] if not fontes.empty else None), (ano.max() if not ano.empty else None)


def rotular_municipios(df: pd.DataFrame, varias_ufs: bool) -> pd.Series:
    """Nome do município; com mais de uma UF no recorte, ``Nome (UF)``."""
    if varias_ufs:
        return df["nome"] + " (" + df["uf_sigla"] + ")"
    return df["nome"]


def desenhar_barras(df: pd.DataFrame, coluna: str, formatador, rotulos: pd.Series, referencia=None) -> None:
    """Barras horizontais, maior em cima, com o valor formatado em pt-BR ao lado da barra."""
    textos = [formatador(valor) for valor in df[coluna]]
    fig = go.Figure(
        go.Bar(
            x=df[coluna].tolist(),
            y=rotulos.tolist(),
            orientation="h",
            text=textos,
            textposition="outside",
            cliponaxis=False,
            marker_color=COR_BARRA,
            hovertemplate="%{y}: %{text}<extra></extra>",
        )
    )
    if referencia is not None:
        fig.add_vline(
            x=referencia[0],
            line_dash="dash",
            line_color=COR_REFERENCIA,
            annotation_text=referencia[1],
            annotation_position="top",
            annotation_font_color=COR_REFERENCIA,
        )
    fig.update_layout(
        separators=SEPARADORES_PT_BR,
        yaxis={"autorange": "reversed", "title": None},
        xaxis={"title": None, "showgrid": True, "rangemode": "tozero"},
        margin={"l": 0, "r": 40, "t": 30 if referencia else 10, "b": 10},
        height=max(260, 34 * len(df) + 70),
        showlegend=False,
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def desenhar_bloco(
    titulo: str,
    df: pd.DataFrame,
    coluna: str,
    formatador,
    colunas_tabela: dict[str, tuple[str, object]],
    fonte: tuple[str | None, object],
    varias_ufs: bool,
    referencia=None,
    nota: str | None = None,
) -> None:
    """Título em forma de pergunta, barras, tabela recolhida e legenda de fonte e ano."""
    st.subheader(titulo)
    rotulos = rotular_municipios(df, varias_ufs)
    desenhar_barras(df, coluna, formatador, rotulos, referencia)
    tabela = pd.DataFrame({"Município": rotulos.to_numpy()})
    if varias_ufs:
        tabela["UF"] = df["uf_sigla"].to_numpy()
    formatos = {}
    for rotulo, (origem, formatar) in colunas_tabela.items():
        if formatar is texto:
            tabela[rotulo] = [texto(valor) for valor in df[origem]]
        else:  # número: vai como número (ordena certo) e aparece em pt-BR
            tabela[rotulo] = df[origem].to_numpy()
            formatos[rotulo] = formatar
    with st.expander("Ver tabela"):
        componentes.renderizar_tabela(componentes.estilizar_tabela(tabela, formatos))
    if nota:
        st.caption(nota)
    componentes.renderizar_legenda_fonte(*fonte)


def numero(valor) -> str:
    return componentes.formatar_numero(valor)


def percentual2(valor) -> str:
    return componentes.formatar_percentual(valor, 2)


def moeda(valor) -> str:
    return componentes.formatar_moeda(valor)


def texto(valor) -> str:
    return componentes.TRACO if componentes.eh_ausente(valor) else str(valor)


st.set_page_config(page_title="Mercado da UF · Radar Expansão", layout="wide")
filtros = componentes.iniciar_pagina()

st.title("Mercado da UF")
recortes = dados.ler_recortes()
recorte = descrever_recorte(filtros, recortes)
escopo = "no Brasil" if recorte == "Brasil" else f"em {recorte}" if filtros.uf else f"na região {recorte}"
st.caption(f"Recorte: {recorte}. Mude a UF ou a região na barra lateral.")

indicadores = dados.ler_indicadores(uf=filtros.uf, regiao=filtros.regiao)
if indicadores.empty:
    componentes.renderizar_filtro_vazio()
    st.stop()

varias_ufs = indicadores["uf_sigla"].nunique() > 1
esquerda, direita = st.columns(2, gap="large")

# M1 ------------------------------------------------------------------------------------------
with esquerda:
    populosos = indicadores.dropna(subset=["populacao"]).nlargest(TOP, "populacao")
    titulo = f"Quais são os {TOP} municípios mais populosos {escopo}?"
    if populosos.empty:
        st.subheader(titulo)
        st.info("Nenhum município com população informada neste recorte.")
    else:
        desenhar_bloco(
            titulo, populosos, "populacao", numero,
            {"População": ("populacao", numero), "Ano": ("ano_populacao", componentes.formatar_ano)},
            escolher_fonte(populosos, "fonte_populacao", "ano_populacao"),
            varias_ufs,
        )

# M2 ------------------------------------------------------------------------------------------
with direita:
    crescimento = indicadores.dropna(subset=["cagr_pop_pct"]).nlargest(TOP, "cagr_pop_pct")
    titulo = f"Quais {TOP} municípios mais cresceram em população {escopo}?"
    if crescimento.empty:
        st.subheader(titulo)
        st.info("Nenhum município com crescimento calculado neste recorte.")
    else:
        janelas = sorted(crescimento["janela_pop"].dropna().unique())
        desenhar_bloco(
            titulo, crescimento, "cagr_pop_pct", percentual2,
            {
                "Crescimento ao ano": ("cagr_pop_pct", percentual2),
                "Janela": ("janela_pop", texto),
                "População": ("populacao", numero),
            },
            escolher_fonte(crescimento, "fonte_populacao", "ano_populacao"),
            varias_ufs,
            nota=("Crescimento anual composto (CAGR). Janela: " + "; ".join(janelas) + ".") if janelas else None,
        )

esquerda, direita = st.columns(2, gap="large")

# M3 ------------------------------------------------------------------------------------------
with esquerda:
    ricos = indicadores.dropna(subset=["pib_per_capita"]).nlargest(TOP, "pib_per_capita")
    titulo = f"Quais {TOP} municípios têm o maior PIB per capita {escopo}?"
    if ricos.empty:
        st.subheader(titulo)
        st.info("Nenhum município com PIB per capita neste recorte.")
    else:
        desenhar_bloco(
            titulo, ricos, "pib_per_capita", moeda,
            {"PIB per capita": ("pib_per_capita", moeda), "Ano do PIB": ("ano_pib", componentes.formatar_ano)},
            escolher_fonte(ricos, "fonte_pib", "ano_pib"),
            varias_ufs,
        )

# M4 ------------------------------------------------------------------------------------------
with direita:
    faixa = componentes.formatar_faixa_populacao(filtros.pop_min, filtros.pop_max)
    sufixo = "da UF" if filtros.uf else f"de cada UF {escopo}" if recorte != "Brasil" else "de cada UF"
    titulo = f"Quais cidades médias ({faixa}) têm PIB per capita acima da média {sufixo}?"
    medias = indicadores[
        indicadores["populacao"].between(filtros.pop_min, filtros.pop_max) & (indicadores["acima_media_uf"] == True)
    ].sort_values(["pib_per_capita", "nome"], ascending=[False, True])
    if medias.empty:
        st.subheader(titulo)
        st.info(
            "Nenhuma cidade média acima da média neste recorte. "
            "Amplie a faixa de população ou escolha outra UF ou região na barra lateral.",
            icon=":material/filter_alt_off:",
        )
    else:
        total = len(medias)
        medias = medias.head(TOP)
        referencia = None
        if filtros.uf and medias["pib_pc_uf"].notna().any():
            media_uf = float(medias["pib_pc_uf"].dropna().iloc[0])
            referencia = (media_uf, f"Média de {filtros.uf}: {moeda(media_uf)}")
        desenhar_bloco(
            titulo, medias, "pib_per_capita", moeda,
            {
                "PIB per capita": ("pib_per_capita", moeda),
                "Média da UF": ("pib_pc_uf", moeda),
                "População": ("populacao", numero),
                "Ano do PIB": ("ano_pib", componentes.formatar_ano),
            },
            escolher_fonte(medias, "fonte_pib", "ano_pib"),
            varias_ufs,
            referencia=referencia,
            nota=(
                f"{componentes.formatar_numero(total)} cidades atendem ao critério"
                + (f"; o gráfico mostra as {TOP} de maior PIB per capita." if total > TOP else ".")
                + " A média da UF é ponderada pela população."
            ),
        )
