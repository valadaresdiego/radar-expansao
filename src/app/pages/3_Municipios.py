"""Municípios: tabela pesquisável de ``gold.indicadores_municipio`` e cartão do município (issue #28)."""

import re
import unicodedata

import pandas as pd
import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)
import streamlit as st

from src.app import componentes as c
from src.app import dados

COLUNAS_TABELA = {
    "nome": "Município",
    "uf_sigla": "UF",
    "populacao_fmt": "População",
    "ano_populacao_fmt": "Ano da população",
    "pib_fmt": "PIB (R$ mil)",
    "ano_pib_fmt": "Ano do PIB",
    "pib_pc_fmt": "PIB per capita",
    "cagr_fmt": "Crescimento pop. (% ao ano)",
    "dinamismo_fmt": "Dinamismo (% ao ano)",
    "situacao": "Situação",
}


def normalizar_texto(texto: str) -> str:
    """Minúsculas, sem acento e com espaços simples: ``"São  José"`` → ``"sao jose"``."""
    sem_acento = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


def filtrar_por_nome(df: pd.DataFrame, busca: str) -> pd.DataFrame:
    termo = normalizar_texto(busca)
    if not termo:
        return df
    return df[df["nome"].map(normalizar_texto).str.contains(termo, regex=False)]


def filtrar_por_populacao(df: pd.DataFrame, pop_min: int, pop_max: int) -> pd.DataFrame:
    """Faixa global. Município sem população fica na lista (como em ``ler_sem_dados``): sem o
    número não dá para dizer que está fora da faixa, e some-lo esconderia justamente quem não tem dado."""
    dentro = df["populacao"].between(pop_min, pop_max) | df["populacao"].isna()
    return df[dentro]


def formatar_ano(valor) -> str:
    return c.TRACO if c.eh_ausente(valor) else str(int(valor))


def formatar_taxa(valor) -> str:
    """Taxa em % ao ano com sinal; ausente → ``—`` (sem o sufixo)."""
    texto = c.formatar_percentual(valor, 2, com_sinal=True)
    return texto if texto == c.TRACO else f"{texto} ao ano"


def formatar_janela(valor) -> str:
    return f"Janela: {c.TRACO if c.eh_ausente(valor) else valor}"


def tem_dados_suficientes(linha) -> bool:
    valor = linha["dados_suficientes"]
    return not c.eh_ausente(valor) and bool(valor)


def descrever_situacao(linha) -> str:
    if tem_dados_suficientes(linha):
        return "Completo"
    motivo = linha["motivo_exclusao"]
    return f"Sem dados suficientes: {motivo}" if not c.eh_ausente(motivo) else "Sem dados suficientes"


def preparar_tabela(df: pd.DataFrame) -> pd.DataFrame:
    """Texto pt-BR por coluna; ausente vira ``—``, nunca zero."""
    t = pd.DataFrame(index=df.index)
    t["nome"], t["uf_sigla"] = df["nome"], df["uf_sigla"]
    t["populacao_fmt"] = df["populacao"].map(c.formatar_numero)
    t["ano_populacao_fmt"] = df["ano_populacao"].map(formatar_ano)
    t["pib_fmt"] = df["pib_mil_reais"].map(c.formatar_numero)
    t["ano_pib_fmt"] = df["ano_pib"].map(formatar_ano)
    t["pib_pc_fmt"] = df["pib_per_capita"].map(c.formatar_moeda)
    t["cagr_fmt"] = df["cagr_pop_pct"].map(lambda v: c.formatar_percentual(v, 2, com_sinal=True))
    t["dinamismo_fmt"] = df["cresc_real_pib_pc_pct"].map(lambda v: c.formatar_percentual(v, 2, com_sinal=True))
    t["situacao"] = df.apply(descrever_situacao, axis=1)
    return t


def renderizar_situacao_ranking(linha) -> None:
    posicoes = dados.ler_posicoes_municipio(linha["municipio_id"])
    st.subheader("Situação no ranking")
    if posicoes.empty:
        if tem_dados_suficientes(linha):
            st.info(
                "Fora do ranking da faixa padrão de população: tem dados completos, mas a população "
                f"({c.formatar_numero(linha['populacao'])}) está fora da faixa elegível.",
                icon=":material/info:",
            )
        else:
            motivo = linha["motivo_exclusao"]
            st.warning(
                "Fora do ranking: " + (motivo if not c.eh_ausente(motivo) else "dados insuficientes"),
                icon=":material/block:",
            )
        return
    rotulos = {"uf": f"na UF {linha['uf_sigla']}", "regiao": "na região", "brasil": "no Brasil"}
    colunas = st.columns(len(posicoes))
    for coluna, (_, p) in zip(colunas, posicoes.iterrows()):
        coluna.metric(
            f"Posição {rotulos.get(p['recorte_tipo'], p['recorte'])}",
            f"{c.formatar_numero(p['posicao'])}º de {c.formatar_numero(p['total_recorte'])}",
            help=f"Nota final {c.formatar_numero(p['score'], 1)} (0 a 100)",
        )
    st.caption("Ranking da faixa padrão de população (spec §5.5).")


def renderizar_cartao(linha) -> None:
    st.header(f"{linha['nome']} ({linha['uf_sigla']})")
    if not c.eh_ausente(linha["motivo_exclusao"]):
        st.warning(f"Dados incompletos: {linha['motivo_exclusao']}", icon=":material/warning:")
    colunas = st.columns(5)
    with colunas[0]:
        st.metric("População", c.formatar_numero(linha["populacao"]))
        c.renderizar_legenda_fonte(linha["fonte_populacao"], linha["ano_populacao"])
    with colunas[1]:
        st.metric("PIB (R$ mil)", c.formatar_numero(linha["pib_mil_reais"]))
        c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
    with colunas[2]:
        st.metric("PIB per capita", c.formatar_moeda(linha["pib_per_capita"]))
        c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
    with colunas[3]:
        st.metric("Crescimento da população", formatar_taxa(linha["cagr_pop_pct"]))
        c.renderizar_legenda_fonte(linha["fonte_populacao"], linha["ano_populacao"])
        st.caption(formatar_janela(linha["janela_pop"]))
    with colunas[4]:
        st.metric("Dinamismo (PIB per capita real)", formatar_taxa(linha["cresc_real_pib_pc_pct"]))
        c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
        st.caption(formatar_janela(linha["janela_pib"]))
    renderizar_situacao_ranking(linha)


st.set_page_config(page_title="Municípios · Radar Expansão", layout="wide")
filtros = c.iniciar_pagina()

st.title("Municípios")
st.caption("Indicadores de cada município, respeitando os filtros da barra lateral.")

indicadores = dados.ler_indicadores(uf=filtros.uf, regiao=filtros.regiao)
indicadores = filtrar_por_populacao(indicadores, filtros.pop_min, filtros.pop_max)
busca = st.text_input("Buscar município por nome", placeholder="Ex.: sao jose (com ou sem acento)")
visiveis = filtrar_por_nome(indicadores, busca)

if visiveis.empty:
    c.renderizar_filtro_vazio()
    st.stop()

st.caption(f"{c.formatar_numero(len(visiveis))} município(s).")
st.dataframe(
    preparar_tabela(visiveis).rename(columns=COLUNAS_TABELA),
    hide_index=True,
    width="stretch",
)

ids = visiveis["municipio_id"].tolist()
rotulos = dict(zip(visiveis["municipio_id"], visiveis["nome"] + " (" + visiveis["uf_sigla"].fillna(c.TRACO) + ")"))
escolhido = st.selectbox("Município selecionado", ids, format_func=rotulos.get)
renderizar_cartao(visiveis[visiveis["municipio_id"] == escolhido].iloc[0])
