"""Busca, tabela e gráficos da página Municípios (issues #28 e #39; spec.md §8)."""

import re
import unicodedata

import pandas as pd
import plotly.graph_objects as go

from src.app import formatacao as f
from src.criterios import CRITERIOS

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
    return f.formatar_percentual(valor, 2, com_sinal=True)


def formatar_taxa(valor) -> str:
    """Taxa em % ao ano com sinal; ausente → ``—`` (sem o sufixo)."""
    texto = f.formatar_percentual(valor, 2, com_sinal=True)
    return texto if texto == f.TRACO else f"{texto} ao ano"


def formatar_janela(valor) -> str:
    return f"Janela: {f.TRACO if f.eh_ausente(valor) else valor}"


def tem_dados_suficientes(linha) -> bool:
    valor = linha["dados_suficientes"]
    return not f.eh_ausente(valor) and bool(valor)


def descrever_situacao(linha) -> str:
    if tem_dados_suficientes(linha):
        return "Completo"
    motivo = linha["motivo_exclusao"]
    return f"Sem dados suficientes: {motivo}" if not f.eh_ausente(motivo) else "Sem dados suficientes"


FORMATOS_TABELA = {
    "População": f.formatar_numero,
    "Ano da população": f.formatar_ano,
    "PIB (R$ mil)": f.formatar_numero,
    "Ano do PIB": f.formatar_ano,
    "PIB per capita": f.formatar_moeda,
    "Crescimento pop. (% ao ano)": formatar_taxa_tabela,
    "Dinamismo (% ao ano)": formatar_taxa_tabela,
}


def preparar_tabela(df: pd.DataFrame):
    """Styler da tabela: números para ordenar, pt-BR na tela; ausente aparece como ``—``, nunca zero."""
    tabela = df[list(COLUNAS_TABELA)].rename(columns=COLUNAS_TABELA)
    tabela["Situação"] = df.apply(descrever_situacao, axis=1)
    return f.estilizar_tabela(tabela, FORMATOS_TABELA)


def achar_quebra_de_base(serie: pd.DataFrame) -> tuple[int | None, str | None]:
    """Primeiro ano da base metodológica mais recente (ADR-4) e seu rótulo, ou ``(None, None)`` se a base não muda."""
    base = serie.dropna(subset=["base_populacao"])
    if base.empty or base["base_populacao"].nunique() < 2:
        return None, None
    ultima = base["base_populacao"].iloc[-1]
    return int(base[base["base_populacao"] == ultima]["ano"].min()), ultima


def preparar_grafico(fig: go.Figure, titulo_y: str) -> go.Figure:
    fig.update_layout(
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
    return f.TRACO if f.eh_ausente(valor) else f"P{f.formatar_numero(valor)}"


def montar_tabela_percentis(percentis: pd.DataFrame):
    """Styler: linhas = critérios do ranking; colunas = UF, região e Brasil. Ausente aparece como ``—``."""
    tabela = {}
    for _, p in percentis.iterrows():
        tabela[ROTULOS_RECORTE.get(p["recorte_tipo"], p["recorte"])] = [
            p[criterio.coluna_nota] for criterio in CRITERIOS.values()
        ]
    tabela = pd.DataFrame(tabela, index=[criterio.nome for criterio in CRITERIOS.values()]).rename_axis("Critério")
    return f.estilizar_tabela(tabela, dict.fromkeys(tabela.columns, formatar_percentil))
