import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.app import componentes, dados

OPCAO_PERCENTUAL = "% dos municípios"
OPCAO_CONTAGEM = "Quantidade de municípios"
COR_BARRAS = "#1f77b4"
COR_DESTAQUE = "#ff7f0e"


def montar_frase(regioes: pd.DataFrame, por_percentual: bool) -> str | None:
    """Frase-resposta da pergunta M5, a partir da região no topo da ordenação escolhida."""
    if regioes.empty:
        return None
    topo = regioes.iloc[0]
    nome = topo["regiao_nome"]
    alto = componentes.formatar_numero(topo["municipios_pib_pc_alto"])
    total = componentes.formatar_numero(topo["municipios"])
    if por_percentual:
        pct = componentes.formatar_percentual(topo["pct_pib_pc_alto"])
        return (
            f"**{nome}** concentra {pct} dos seus municípios com PIB per capita alto "
            f"({alto} de {total}), a maior proporção do Brasil."
        )
    return f"**{nome}** tem o maior número de municípios com PIB per capita alto: {alto} (de {total})."


def ordenar_regioes(regioes: pd.DataFrame, por_percentual: bool) -> pd.DataFrame:
    coluna = "pct_pib_pc_alto" if por_percentual else "municipios_pib_pc_alto"
    return regioes.sort_values([coluna, "regiao_nome"], ascending=[False, True], na_position="last").reset_index(drop=True)


def montar_grafico(regioes: pd.DataFrame, por_percentual: bool) -> go.Figure:
    coluna = "pct_pib_pc_alto" if por_percentual else "municipios_pib_pc_alto"
    valores = regioes[coluna]
    textos = [
        f"{componentes.formatar_percentual(p)} ({componentes.formatar_numero(n)} de {componentes.formatar_numero(m)})"
        for p, n, m in zip(regioes["pct_pib_pc_alto"], regioes["municipios_pib_pc_alto"], regioes["municipios"])
    ]
    cores = [COR_DESTAQUE if i == 0 else COR_BARRAS for i in range(len(regioes))]
    figura = go.Figure(
        go.Bar(
            x=valores,
            y=regioes["regiao_nome"],
            orientation="h",
            marker_color=cores,
            text=textos,
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y}<br>%{text}<extra></extra>",
        )
    )
    figura.update_layout(
        separators=",.",  # decimal vírgula, milhar ponto
        xaxis_title="% de municípios com PIB per capita alto" if por_percentual else "Municípios com PIB per capita alto",
        xaxis_ticksuffix="%" if por_percentual else "",
        xaxis_tickformat=",.0f",
        yaxis={"autorange": "reversed", "title": None},
        margin={"l": 10, "r": 120, "t": 10, "b": 10},
        height=380,
        showlegend=False,
    )
    return figura


def renderizar_corte(corte: dict | None) -> None:
    if corte is None or componentes.eh_ausente(corte.get("corte_pib_per_capita")):
        st.caption("O corte de PIB per capita alto não está disponível agora.")
        return
    ano = corte.get("ano_pib")
    ano_txt = "" if componentes.eh_ausente(ano) else f" em {int(ano)}"
    st.info(
        f"PIB per capita alto = a partir do percentil 75 nacional "
        f"({componentes.formatar_moeda(corte['corte_pib_per_capita'])}{ano_txt}). "
        "Ou seja, o quarto de municípios do país com maior PIB per capita.",
        icon=":material/info:",
    )


st.set_page_config(page_title="Brasil por região · Radar Expansão", layout="wide")
componentes.iniciar_pagina()

st.title("Brasil por região")
st.caption("Qual região concentra mais municípios com PIB per capita alto? Visão nacional: os filtros da barra lateral não se aplicam.")

regioes = dados.ler_regiao_pib_alto()
corte = dados.ler_corte_pib_pc_alto()

if regioes.empty:
    st.warning("Ainda não há dados de PIB per capita por região.", icon=":material/database_off:")
    st.stop()

escolha = st.radio("Ordenar e medir por", [OPCAO_PERCENTUAL, OPCAO_CONTAGEM], horizontal=True)
por_percentual = escolha == OPCAO_PERCENTUAL
regioes = ordenar_regioes(regioes, por_percentual)

st.subheader(montar_frase(regioes, por_percentual))
renderizar_corte(corte)
st.plotly_chart(montar_grafico(regioes, por_percentual), width="stretch")

tabela = pd.DataFrame(
    {
        "Região": regioes["regiao_nome"],
        "Municípios com PIB per capita": regioes["municipios"],
        "Com PIB per capita alto": regioes["municipios_pib_pc_alto"],
        "% com PIB per capita alto": regioes["pct_pib_pc_alto"],
    }
)
formatos = {
    "Municípios com PIB per capita": componentes.formatar_numero,
    "Com PIB per capita alto": componentes.formatar_numero,
    "% com PIB per capita alto": componentes.formatar_percentual,
}
componentes.renderizar_tabela(componentes.estilizar_tabela(tabela, formatos))
st.caption("Só entram municípios com PIB per capita calculado (população e PIB disponíveis).")

if corte is None:
    componentes.renderizar_legenda_fonte(None, None)
else:
    componentes.renderizar_legenda_fonte(corte.get("fonte_pib"), corte.get("ano_pib"))
