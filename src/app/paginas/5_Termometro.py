"""Termômetro: o cenário econômico (Selic, dólar, IPCA) e o veredito de expansão (issue #30).

Responde E1–E3 e C3 (PRD §8, R6, R7; spec.md §5.6, §5.7, §8). Lê só a gold: ``gold.termometro_*``,
``gold.contexto_macro`` (24 meses) e a fonte de cada série em ``gold.vw_fonte_indicador_macro`` (nunca bronze nem a camada intermediária).
"""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

import plotly.graph_objects as go
import psycopg
import streamlit as st

from src.app import componentes as comp
from src.app import dados, formatacao, graficos
from src.app.termometro import MESES_GRAFICO, grafico_dolar, grafico_ipca, grafico_selic, rotulo_mes
from src.config import ErroConfiguracao

# gold.termometro_sinal.indicador → (nome do indicador no catálogo, formatador do valor atual).
# É só o nome do indicador: o código da série vem de dados.ler_fontes_macro().
SINAIS = {
    "selic": ("selic_meta", lambda v: f"{formatacao.formatar_numero(v, 2)}% a.a."),
    "ipca_12m": ("ipca_12m", lambda v: formatacao.formatar_percentual(v, 2)),
    "dolar": ("dolar", lambda v: formatacao.formatar_moeda(v, 2)),
}
CORES_SINAL = {"favoravel": "green", "neutro": "gray", "desfavoravel": "red", None: "gray"}
ICONES_SINAL = {
    "favoravel": ":material/trending_down:",
    "neutro": ":material/trending_flat:",
    "desfavoravel": ":material/trending_up:",
    None: ":material/help:",
}


def fonte_de(fontes: dict, *indicadores: str) -> str | None:
    """Rótulos de fonte únicos, na ordem, juntados por ``, `` (``None`` se nenhum tem fonte)."""
    rotulos = list(dict.fromkeys(fontes[i] for i in indicadores if i in fontes))
    return ", ".join(rotulos) or None


def mostrar_veredito(veredito: dict) -> None:
    cor = comp.CORES_VEREDITO.get(veredito["veredito"], "gray")
    st.markdown(f"### Veredito do momento: :{cor}[**{veredito['veredito']}**]")
    st.caption(
        f"{formatacao.formatar_numero(veredito['favoraveis'])} sinal(is) favorável(is) e "
        f"{formatacao.formatar_numero(veredito['desfavoraveis'])} desfavorável(is) de 3, "
        f"com dados até {formatacao.formatar_data(veredito['data_referencia'])}."
    )


def mostrar_cartao(linha: dict, fontes: dict) -> None:
    indicador_fonte, formatar_valor = SINAIS[linha["indicador"]]
    sinal = None if formatacao.eh_ausente(linha["sinal"]) else linha["sinal"]
    unidade = linha["unidade_variacao"]
    with st.container(border=True):
        st.markdown(f"**{comp.TITULOS_SINAL.get(linha['indicador'], linha['indicador'])}**")
        variacao = None
        if not formatacao.eh_ausente(linha["variacao"]):
            sufixo = "%" if unidade == "%" else f" {unidade}"
            variacao = f"{formatacao.formatar_numero(linha['variacao'], 2, com_sinal=True)}{sufixo}"
        st.metric("Valor atual", formatar_valor(linha["valor_atual"]), delta=variacao, delta_color="off")
        st.badge(comp.ROTULOS_SINAL[sinal], color=CORES_SINAL[sinal], icon=ICONES_SINAL[sinal])
        st.write(
            f"Valor base: **{formatar_valor(linha['valor_base'])}** em {formatacao.formatar_data(linha['data_base'])}"
        )
        st.caption(linha["regra"])
        ano = None if formatacao.eh_ausente(linha["data_referencia"]) else linha["data_referencia"].year
        comp.renderizar_legenda_fonte(fontes.get(indicador_fonte), ano)


def mostrar_grafico(titulo: str, pergunta: str, fig: go.Figure, fonte: str | None) -> None:
    st.subheader(titulo)
    st.caption(pergunta)
    graficos.renderizar(fig)
    comp.renderizar_legenda_fonte(fonte)


st.set_page_config(page_title="Termômetro · Radar Expansão", layout="wide")
comp.iniciar_pagina()

st.title("Termômetro econômico")
st.write("Selic, inflação e dólar dizem se o momento é bom para abrir novas unidades.")

try:
    termometro = dados.ler_termometro()
    macro = dados.ler_contexto_macro(MESES_GRAFICO)
    fontes = dados.ler_fontes_macro()
except (psycopg.Error, ErroConfiguracao):
    comp.log.exception("Falha ao ler o termômetro")
    st.error(comp.MENSAGEM_ERRO_BANCO, icon=":material/cloud_off:")
    st.stop()

if termometro.veredito is None or termometro.sinais.empty:
    st.info("O termômetro ainda não tem dados. Ele aparece depois da primeira carga do pipeline.", icon=":material/info:")
else:
    mostrar_veredito(termometro.veredito)
    colunas = st.columns(3)
    for coluna, (_, linha) in zip(colunas, termometro.sinais.iterrows()):
        with coluna:
            mostrar_cartao(linha.to_dict(), fontes)

st.divider()
st.header(f"Últimos {MESES_GRAFICO} meses")

if macro.empty:
    st.info("Sem série mensal para exibir.", icon=":material/info:")
    st.stop()

ultimo = macro.iloc[-1]
if formatacao.eh_ausente(ultimo["ipca_mensal"]):
    st.info(
        f"O IPCA de {rotulo_mes(ultimo['mes'])} ainda não foi divulgado pelo IBGE (a divulgação sai por volta "
        "do dia 10 do mês seguinte). O gráfico mostra o último mês com dado.",
        icon=":material/schedule:",
    )

mostrar_grafico(
    "Selic meta", "A Selic subiu ou caiu? (E1)", grafico_selic(macro), fonte_de(fontes, "selic_meta")
)
mostrar_grafico(
    "Dólar", "O dólar subiu? Cotação de compra no fim e na média de cada mês (E3)", grafico_dolar(macro),
    fonte_de(fontes, "dolar"),
)
mostrar_grafico(
    "IPCA", "A inflação está acelerando ou desacelerando? (E2)", grafico_ipca(macro),
    fonte_de(fontes, "ipca_mensal", "ipca_12m"),
)
