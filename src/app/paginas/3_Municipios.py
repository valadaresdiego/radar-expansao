"""Municípios: tabela pesquisável de ``gold.indicadores_municipio`` e cartão do município (issue #28)."""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

import re
import unicodedata

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.app import componentes as c
from src.app import dados
from src.criterios import CRITERIOS

SEPARADORES_PT_BR = ",."  # plotly: decimal "," e milhar "."
ROTULOS_ORIGEM = {"estimativa": "Estimativa", "censo": "Censo", "interpolada": "Interpolada"}
SIMBOLOS_ORIGEM = {"estimativa": "circle", "censo": "diamond", "interpolada": "circle-open"}
ROTULOS_RECORTE = {"uf": "Na UF", "regiao": "Na região", "brasil": "No Brasil"}

# Coluna de ``gold.indicadores_municipio`` → cabeçalho na tabela.
COLUNAS_TABELA = {
    "nome": "Município",
    "uf_sigla": "UF",
    "populacao": "População",
    "ano_populacao": "Ano da população",
    "pib_mil_reais": "PIB (R$ mil)",
    "ano_pib": "Ano do PIB",
    "pib_per_capita": "PIB per capita",
    "cagr_pop_pct": "Crescimento pop. (% ao ano)",
    "cresc_real_pib_pc_pct": "Dinamismo (% ao ano)",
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


def formatar_taxa_tabela(valor) -> str:
    return c.formatar_percentual(valor, 2, com_sinal=True)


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


FORMATOS_TABELA = {
    "População": c.formatar_numero,
    "Ano da população": c.formatar_ano,
    "PIB (R$ mil)": c.formatar_numero,
    "Ano do PIB": c.formatar_ano,
    "PIB per capita": c.formatar_moeda,
    "Crescimento pop. (% ao ano)": formatar_taxa_tabela,
    "Dinamismo (% ao ano)": formatar_taxa_tabela,
}


def preparar_tabela(df: pd.DataFrame):
    """Styler da tabela: números para ordenar, pt-BR na tela; ausente aparece como ``—``, nunca zero."""
    tabela = df[list(COLUNAS_TABELA)].rename(columns=COLUNAS_TABELA)
    tabela["Situação"] = df.apply(descrever_situacao, axis=1)
    return c.estilizar_tabela(tabela, FORMATOS_TABELA)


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


def achar_quebra_de_base(serie: pd.DataFrame) -> tuple[int | None, str | None]:
    """Primeiro ano da base metodológica mais recente (ADR-4) e seu rótulo, ou ``(None, None)`` se a base não muda."""
    base = serie.dropna(subset=["base_populacao"])
    if base.empty or base["base_populacao"].nunique() < 2:
        return None, None
    ultima = base["base_populacao"].iloc[-1]
    return int(base[base["base_populacao"] == ultima]["ano"].min()), ultima


def preparar_grafico(fig: go.Figure, titulo_y: str) -> go.Figure:
    fig.update_layout(
        separators=SEPARADORES_PT_BR,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        height=340,
        yaxis_title=titulo_y,
        xaxis={"tickformat": "d", "title": None},
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def montar_grafico_populacao(serie: pd.DataFrame) -> go.Figure:
    pop = serie.dropna(subset=["populacao"])
    fig = go.Figure(go.Scatter(x=pop["ano"], y=pop["populacao"], mode="lines", line={"width": 2}, name="População",
                               hoverinfo="skip"))
    for origem, grupo in pop.groupby("origem_populacao"):
        fig.add_trace(go.Scatter(
            x=grupo["ano"], y=grupo["populacao"], mode="markers", name=ROTULOS_ORIGEM.get(origem, origem),
            marker={"symbol": SIMBOLOS_ORIGEM.get(origem, "circle"), "size": 9, "line": {"width": 1.5}},
            hovertemplate="%{x}: %{y:,.0f} hab.<extra>" + ROTULOS_ORIGEM.get(origem, origem) + "</extra>",
        ))
    ano_quebra, base = achar_quebra_de_base(pop)
    if ano_quebra is not None:
        fig.add_vline(x=ano_quebra, line_dash="dash", line_width=1,
                      annotation_text=f"Quebra de base: {base}", annotation_position="top left")
    return preparar_grafico(fig, "Habitantes")


def montar_grafico_pib(serie: pd.DataFrame, uf_sigla: str) -> go.Figure:
    pib = serie.dropna(subset=["pib_per_capita"])
    fig = go.Figure(go.Scatter(
        x=pib["ano"], y=pib["pib_per_capita"], mode="lines+markers", name="Município",
        hovertemplate="%{x}: R$ %{y:,.0f}<extra>Município</extra>",
    ))
    uf = serie.dropna(subset=["pib_pc_uf"])
    fig.add_trace(go.Scatter(
        x=uf["ano"], y=uf["pib_pc_uf"], mode="lines", name=f"Média da UF {uf_sigla}", line={"dash": "dot"},
        hovertemplate="%{x}: R$ %{y:,.0f}<extra>Média da UF</extra>",
    ))
    ano_quebra, base = achar_quebra_de_base(serie)
    if ano_quebra is not None:
        fig.add_vline(x=ano_quebra, line_dash="dash", line_width=1,
                      annotation_text=f"Quebra de base da população: {base}", annotation_position="top left")
    return preparar_grafico(fig, "PIB per capita (R$)")


def formatar_percentil(valor) -> str:
    return c.TRACO if c.eh_ausente(valor) else f"P{c.formatar_numero(valor)}"


def montar_tabela_percentis(percentis: pd.DataFrame):
    """Styler: linhas = critérios do ranking; colunas = UF, região e Brasil. Ausente aparece como ``—``."""
    tabela = {}
    for _, p in percentis.iterrows():
        tabela[ROTULOS_RECORTE.get(p["recorte_tipo"], p["recorte"])] = [
            p[criterio.coluna_nota] for criterio in CRITERIOS.values()
        ]
    tabela = pd.DataFrame(tabela, index=[criterio.nome for criterio in CRITERIOS.values()]).rename_axis("Critério")
    return c.estilizar_tabela(tabela, dict.fromkeys(tabela.columns, formatar_percentil))


def renderizar_percentis(linha) -> None:
    st.subheader("Posição em cada critério")
    percentis = dados.ler_percentis_municipio(linha["municipio_id"])
    if percentis.empty:
        st.caption("Sem percentis: o município está fora do ranking da faixa padrão de população.")
        return
    c.renderizar_tabela(montar_tabela_percentis(percentis), hide_index=False)
    st.caption(
        "Percentil de 0 a 100 entre os municípios do recorte no ranking da faixa padrão "
        "(P90 = acima de 90% deles); quanto maior, melhor."
    )


def renderizar_comparacao_uf(linha) -> None:
    st.subheader(f"Comparação com a média da UF {linha['uf_sigla']}")
    pc, pc_uf = linha["pib_per_capita"], linha["pib_pc_uf"]
    colunas = st.columns(3)
    colunas[0].metric("PIB per capita do município", c.formatar_moeda(pc))
    colunas[1].metric("PIB per capita médio da UF", c.formatar_moeda(pc_uf))
    if c.eh_ausente(pc) or c.eh_ausente(pc_uf) or pc_uf == 0:
        colunas[2].metric("Diferença para a UF", c.TRACO)
    else:
        colunas[2].metric("Diferença para a UF", c.formatar_percentual((pc / pc_uf - 1) * 100, 1, com_sinal=True))
    c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
    st.caption("Média da UF ponderada: soma do PIB dividida pela soma da população dos municípios com os dois dados (spec §5.2).")


def renderizar_series(linha) -> None:
    st.subheader("Série histórica")
    serie = dados.ler_serie_municipio(linha["municipio_id"])
    if serie.empty or (serie["populacao"].isna().all() and serie["pib_per_capita"].isna().all()):
        st.info("Sem série histórica de população e PIB para este município.", icon=":material/info:")
        return
    esquerda, direita = st.columns(2)
    with esquerda:
        st.markdown("**População**")
        if serie["populacao"].isna().all():
            st.caption("Sem população na série.")
        else:
            st.plotly_chart(montar_grafico_populacao(serie), width="stretch", config={"displayModeBar": False})
            c.renderizar_legenda_fonte(linha["fonte_populacao"], linha["ano_populacao"])
    with direita:
        st.markdown("**PIB per capita**")
        if serie["pib_per_capita"].isna().all():
            st.caption("Sem PIB na série.")
        else:
            st.plotly_chart(montar_grafico_pib(serie, linha["uf_sigla"]), width="stretch", config={"displayModeBar": False})
            c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
    st.caption(
        "Estimativas até 2021 partem do Censo 2010; de 2024 em diante, do Censo 2022 (ADR-4): compare a "
        "tendência dentro de cada base, não o salto entre elas. O ano do Censo é o ponto losango; "
        "os anos sem estimativa entre o Censo e a próxima são interpolados (círculo vazado)."
    )
    renderizar_comparacao_uf(linha)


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
    renderizar_percentis(linha)
    renderizar_series(linha)


st.set_page_config(page_title="Municípios · Radar Expansão", layout="wide")
filtros = c.iniciar_pagina()

st.title("Municípios")
st.caption("Indicadores de cada município, respeitando os filtros da barra lateral.")

indicadores = dados.ler_indicadores(uf=filtros.uf, regiao=filtros.regiao)
na_faixa = filtrar_por_populacao(indicadores, filtros.pop_min, filtros.pop_max)
busca = st.text_input(
    "Buscar município por nome",
    placeholder="Ex.: sao jose (com ou sem acento)",
    help="A busca vale para a região e a UF da barra lateral e ignora a faixa de população.",
).strip()
# Quem busca pelo nome quer aquela cidade, mesmo fora da faixa (ex.: Belo Horizonte no filtro padrão).
visiveis = filtrar_por_nome(indicadores, busca) if busca else na_faixa

if visiveis.empty:
    if busca and not indicadores.empty:
        st.info(
            f"Nenhum município com “{busca}” no nome neste recorte. Confira a grafia ou troque a região e a UF "
            "na barra lateral.",
            icon=":material/search_off:",
        )
    else:
        c.renderizar_filtro_vazio()
    st.stop()

fora = len(visiveis.index.difference(na_faixa.index))
st.caption(
    f"{c.formatar_numero(len(visiveis))} município(s)"
    + (f", {c.formatar_numero(fora)} fora da faixa de população do filtro." if fora else ".")
)
c.renderizar_tabela(preparar_tabela(visiveis))

ids = visiveis["municipio_id"].tolist()
rotulos = dict(zip(visiveis["municipio_id"], visiveis["nome"] + " (" + visiveis["uf_sigla"].fillna(c.TRACO) + ")"))
escolhido = st.selectbox("Município selecionado", ids, format_func=rotulos.get)
renderizar_cartao(visiveis[visiveis["municipio_id"] == escolhido].iloc[0])
