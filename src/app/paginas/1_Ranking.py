"""Página Ranking (issue #26; spec.md §8; PRD §7.3, C1 e C2).

Top 10 do filtro com a nota de cada critério, barras empilhadas das contribuições, lista
"sem dados suficientes" e o bloco "Como o ranking é calculado".

Cada bloco é uma função ``renderizar_*``: as issues #36 (pesos ajustáveis), #37 (CSV) e #38 (mapa)
acrescentam blocos chamados no fim do arquivo. Nenhum peso nem a regra do ranking ficam aqui: os
números vêm de ``dados.ler_pesos()`` (``gold.pesos_ranking``) e das colunas de ``gold.fn_ranking``.

Pesos ajustáveis (#36, PRD R11): 4 sliders em %, que precisam somar 100%. Soma diferente de 100% é
bloqueada com mensagem e o ranking segue com os últimos pesos válidos (não normaliza). O recálculo é
``gold.fn_ranking(p_pesos => ...)`` via ``dados.calcular_ranking(pesos=...)``; o padrão vem do banco.
"""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.app import componentes, dados
from src.app.componentes import formatar_numero, formatar_peso
from src.criterios import CRITERIOS, identificar_criterio_principal, rotular_motivo

TOP_TABELA = 10
TOP_DESTAQUE = 5
TRACO = componentes.TRACO

COR_FORA_DO_RANKING = "#BDBDBD"  # cinza neutro, legível nos temas claro e escuro (mapa, issue #38)
ALTURA_MAPA = 560

# Uma cor por critério (paleta segura para daltonismo, legível nos temas claro e escuro).
CORES_CRITERIOS = {
    "populacao": "#4C78A8",
    "pib_per_capita": "#F58518",
    "crescimento_pop": "#54A24B",
    "dinamismo": "#B279A2",
}


# --- Montagem dos dados da tela (sem Streamlit: fácil de reaproveitar nas extensões) -----------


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
    formatos = {"Posição": formatar_posicao, **dict.fromkeys(colunas_nota, componentes.formatar_nota)}

    def estilo(linha: pd.Series) -> list[str]:
        destaque = linha["Posição"] <= TOP_DESTAQUE
        return ["background-color: rgba(76, 120, 168, 0.18); font-weight: 600" if destaque else ""] * len(linha)

    return componentes.estilizar_tabela(tabela, formatos).apply(estilo, axis=1)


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
            "População": sem_dados["populacao"],
            "Motivo": [m if not componentes.eh_ausente(m) else TRACO for m in sem_dados["motivo_exclusao"]],
        }
    )


def montar_mapa(ranking: pd.DataFrame, malha: pd.DataFrame) -> go.Figure:
    """Choropleth dos municípios da ``malha`` (o recorte do filtro), sem mapa base externo.

    Quem está em ``ranking`` (o mesmo DataFrame da tela) é colorido pela nota final (0 a 100); os demais
    municípios do recorte (fora da faixa ou sem dados) ficam em cinza. Cada grupo vira uma camada com as
    próprias geometrias, para cada polígono ser enviado ao navegador uma vez só.
    """
    por_id = ranking.drop_duplicates("municipio_id").set_index("municipio_id")
    no_ranking = malha["municipio_id"].isin(por_id.index)
    figura = go.Figure()

    def geojson(linhas: pd.DataFrame) -> dict:
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": mid,
                    "properties": {},
                    "geometry": componentes.orientar_geometria_d3(geo),  # anel externo horário (#105)
                }
                for mid, geo in zip(linhas["municipio_id"], linhas["geometria"])
            ],
        }

    fora = malha[~no_ranking]
    if not fora.empty:
        figura.add_trace(
            go.Choropleth(
                geojson=geojson(fora),
                locations=fora["municipio_id"],
                z=[0] * len(fora),
                colorscale=[[0, COR_FORA_DO_RANKING], [1, COR_FORA_DO_RANKING]],
                showscale=False,
                marker={"line": {"color": "white", "width": 0.5}},
                customdata=[[n, uf] for n, uf in zip(fora["nome"], fora["uf_sigla"])],
                hovertemplate="<b>%{customdata[0]} (%{customdata[1]})</b><br>Fora do ranking<extra></extra>",
                name="Fora do ranking",
            )
        )
    dentro = malha[no_ranking]
    if not dentro.empty:
        linhas = por_id.loc[dentro["municipio_id"]]
        figura.add_trace(
            go.Choropleth(
                geojson=geojson(dentro),
                locations=dentro["municipio_id"],
                z=linhas["score"].astype(float),
                zmin=0,
                zmax=100,
                colorscale="Viridis",
                colorbar={"title": {"text": "Nota final"}, "thickness": 14},
                marker={"line": {"color": "white", "width": 0.5}},
                customdata=[
                    [n, uf, f"{int(pos)}º", formatar_numero(score, 1)]
                    for n, uf, pos, score in zip(
                        dentro["nome"], dentro["uf_sigla"], linhas["posicao"], linhas["score"]
                    )
                ],
                hovertemplate=(
                    "<b>%{customdata[0]} (%{customdata[1]})</b><br>Posição: %{customdata[2]}"
                    "<br>Nota final: %{customdata[3]}<extra></extra>"
                ),
                name="Nota final",
            )
        )
    figura.update_geos(fitbounds="locations", visible=False, bgcolor="rgba(0,0,0,0)")
    figura.update_layout(
        separators=",.",
        height=ALTURA_MAPA,
        margin={"l": 0, "r": 0, "t": 10, "b": 0},
        paper_bgcolor="rgba(0,0,0,0)",
        showlegend=False,
    )
    return figura


def primeiro_valor(serie: pd.Series):
    """Primeiro valor não ausente da coluna (ou ``None``)."""
    validos = serie.dropna()
    return validos.iloc[0] if not validos.empty else None


# --- Exportação em CSV (issue #37; PRD R12) -----------------------------------------------------

# Colunas depois das que a tela mostra: valor, ano e fonte de cada indicador (R7).
# (cabeçalho, coluna do ranking, casas decimais; ``None`` = texto, ``0`` = inteiro)
COLUNAS_COMPLEMENTO = (
    ("População", "populacao", 0),
    ("Ano da população", "ano_populacao", 0),
    ("Fonte da população", "fonte_populacao", None),
    ("PIB per capita (R$)", "pib_per_capita", 2),
    ("Ano do PIB", "ano_pib", 0),
    ("Fonte do PIB", "fonte_pib", None),
    ("Crescimento populacional (% ao ano)", "cagr_pop_pct", 2),
    ("Período do crescimento populacional", "janela_pop", None),
    ("Crescimento real do PIB per capita (% ao ano)", "cresc_real_pib_pc_pct", 2),
    ("Período do crescimento do PIB per capita", "janela_pib", None),
)


def montar_tabela_csv(ranking: pd.DataFrame) -> pd.DataFrame:
    """Ranking completo do filtro, na ordem da tela, com tipos nativos (número é número, ausente é ``NA``).

    As primeiras colunas são as da tabela da tela (mesmos cabeçalhos, mesma ordem, notas com 1 casa),
    mas ``Posição`` é numérica (sem "º" nem "★"); o destaque vira a coluna final ``Top 5``.
    """
    ranking = ranking.sort_values("posicao", kind="stable")
    saida = pd.DataFrame(index=ranking.index)
    saida["Posição"] = ranking["posicao"].astype("Int64")
    saida["Município"] = ranking["nome"]
    saida["UF"] = ranking["uf_sigla"]
    saida["Principal motivo"] = [
        rotular_motivo(p) if (p := identificar_criterio_principal(linha)) else pd.NA
        for _, linha in ranking.iterrows()
    ]
    for criterio in CRITERIOS.values():
        saida[criterio.nome] = pd.to_numeric(ranking[criterio.coluna_nota]).round(1)
    saida["Nota final"] = pd.to_numeric(ranking["score"]).round(1)
    for cabecalho, coluna, casas in COLUNAS_COMPLEMENTO:
        if casas is None:
            saida[cabecalho] = ranking[coluna]
        elif casas == 0:
            saida[cabecalho] = pd.to_numeric(ranking[coluna]).round(0).astype("Int64")
        else:
            saida[cabecalho] = pd.to_numeric(ranking[coluna]).round(casas)
    saida["Top 5"] = ["Sim" if p <= TOP_DESTAQUE else "Não" for p in ranking["posicao"]]
    return saida.reset_index(drop=True)


def montar_csv(ranking: pd.DataFrame) -> bytes:
    """CSV para o Excel em pt-BR: UTF-8 com BOM, ``;`` como separador, ``,`` decimal, sem milhar e sem índice.

    Valor ausente vira célula vazia (nunca zero).
    """
    texto = montar_tabela_csv(ranking).to_csv(
        sep=";", decimal=",", index=False, na_rep="", lineterminator="\r\n"
    )
    return texto.encode("utf-8-sig")


def montar_nome_arquivo(uf: str | None, regiao: str | None, pop_min: int, pop_max: int, dia) -> str:
    """``ranking_MG_100-500mil_2026-12-03.csv``: recorte (UF, sigla da região ou ``BR``), faixa em mil e data."""
    recorte = uf or regiao or "BR"
    return f"ranking_{recorte}_{pop_min // 1000}-{pop_max // 1000}mil_{dia.isoformat()}.csv"


# --- Blocos da página --------------------------------------------------------------------------


def renderizar_tabela(ranking: pd.DataFrame) -> None:
    st.subheader("Cidades prioritárias")
    st.caption(
        f"Top {TOP_TABELA} do filtro. As {TOP_DESTAQUE} primeiras (★) estão destacadas. "
        "Cada nota vai de 0 a 100 e compara a cidade com as demais elegíveis do filtro."
    )
    tabela = montar_tabela_top(ranking)
    componentes.renderizar_tabela(estilizar_top(tabela))


def renderizar_exportacao(ranking: pd.DataFrame, filtros: componentes.Filtros, hoje=None) -> None:
    """Botão que baixa o ranking completo do filtro (o mesmo DataFrame da tabela) em CSV (R12)."""
    if ranking.empty:
        return
    dia = hoje or datetime.now(componentes.FUSO_BRASILIA).date()
    st.download_button(
        f"Baixar ranking completo em CSV ({len(ranking)} municípios)",
        data=montar_csv(ranking),
        file_name=montar_nome_arquivo(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max, dia),
        mime="text/csv",
        on_click="ignore",
        icon=":material/download:",
        help="Mesmas colunas da tabela, mais valor, ano e fonte de cada indicador. Abre no Excel em português.",
    )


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
    tabela = componentes.estilizar_tabela(montar_tabela_sem_dados(sem_dados), {"População": formatar_numero})
    componentes.renderizar_tabela(tabela)


def renderizar_mapa(ranking: pd.DataFrame, filtros: componentes.Filtros) -> None:
    """Mapa dos municípios do filtro coloridos pela nota do ranking da tela (issue #38, PRD R13).

    Usa o mesmo ``ranking`` das demais seções, então segue o filtro e (nas issues #36/#37) os pesos.
    Brasil inteiro (5,6 mil polígonos) não é desenhado: pede uma região ou UF.
    """
    st.subheader("Mapa do ranking")
    if not filtros.uf and not filtros.regiao:
        st.info("Escolha uma região ou uma UF no filtro para ver o mapa. O Brasil inteiro tem mais de 5 mil municípios e deixaria a página lenta.")
        return
    malha = dados.ler_malha(filtros.uf, filtros.regiao)
    if malha.empty:
        st.info("A malha dos municípios ainda não foi carregada, então o mapa não está disponível.")
        return
    st.caption(
        "Cada município é colorido pela nota final (quanto mais claro, maior). "
        "Cinza: fora do ranking (população fora da faixa ou dados insuficientes)."
    )
    st.plotly_chart(montar_mapa(ranking, malha), width="stretch", config={"displayModeBar": False})
    st.caption("Malha municipal: IBGE, API de Malhas v3 (geometria simplificada).")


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


# --- Ajuste de pesos (R11) ---------------------------------------------------------------------

# Chaves persistentes do session_state (sem widget, para o Streamlit não apagá-las ao trocar de página).
CHAVE_PESOS_RASCUNHO = "ranking_pesos_rascunho_pct"  # o que os sliders mostram: {criterio: % }
CHAVE_PESOS_VALIDOS = "ranking_pesos_validos_pct"  # últimos pesos que somavam 100%: {criterio: %}
TOLERANCIA_PCT = 0.01  # soma e comparação com o padrão, em pontos percentuais


def chave_slider(criterio: str) -> str:
    return f"_widget_ranking_peso_{criterio}"


def montar_pesos_pct(pesos: pd.DataFrame) -> dict[str, float]:
    """Pesos de ``gold.pesos_ranking`` em % (0–100), na ordem de ``CRITERIOS``."""
    por_criterio = montar_pesos(pesos)
    return {c: round(por_criterio[c] * 100, 4) for c in CRITERIOS if c in por_criterio}


def soma_valida(pesos_pct: dict[str, float]) -> bool:
    return abs(sum(pesos_pct.values()) - 100) <= TOLERANCIA_PCT


def eh_padrao(pesos_pct: dict[str, float], padrao_pct: dict[str, float]) -> bool:
    return all(abs(pesos_pct[c] - padrao_pct[c]) <= TOLERANCIA_PCT for c in padrao_pct)


def pesos_para_banco(pesos_pct: dict[str, float]) -> dict[str, float]:
    """% → fração 0–1 no formato de ``p_pesos`` de ``gold.fn_ranking``."""
    return {c: round(p / 100, 4) for c, p in pesos_pct.items()}


def inicializar_pesos(estado, padrao_pct: dict[str, float]) -> None:
    """Primeira visita (ou depois de "Voltar ao padrão"): rascunho e válidos = padrão do banco."""
    if set(estado.get(CHAVE_PESOS_RASCUNHO) or {}) != set(padrao_pct):
        estado[CHAVE_PESOS_RASCUNHO] = dict(padrao_pct)
    if set(estado.get(CHAVE_PESOS_VALIDOS) or {}) != set(padrao_pct):
        estado[CHAVE_PESOS_VALIDOS] = dict(padrao_pct)


def restaurar_pesos(estado, padrao_pct: dict[str, float]) -> None:
    estado[CHAVE_PESOS_RASCUNHO] = dict(padrao_pct)
    estado[CHAVE_PESOS_VALIDOS] = dict(padrao_pct)


def guardar_slider(criterio: str) -> None:
    """Callback dos sliders: atualiza o rascunho e, se somar 100%, também os pesos válidos."""
    estado = st.session_state
    estado[CHAVE_PESOS_RASCUNHO] = {**estado[CHAVE_PESOS_RASCUNHO], criterio: float(estado[chave_slider(criterio)])}
    if soma_valida(estado[CHAVE_PESOS_RASCUNHO]):
        estado[CHAVE_PESOS_VALIDOS] = dict(estado[CHAVE_PESOS_RASCUNHO])


def renderizar_ajuste_pesos(pesos: pd.DataFrame) -> dict[str, float] | None:
    """Sliders de peso (em %) num expander. Devolve os pesos em uso (fração 0–1) ou ``None`` se são os padrão.

    O padrão vem de ``gold.pesos_ranking`` (``pesos``); nada fixo aqui. Soma ≠ 100% → mensagem e o
    ranking continua com os últimos pesos válidos.
    """
    padrao_pct = montar_pesos_pct(pesos)
    if not padrao_pct:
        return None  # sem pesos no banco: o bloco "Como o ranking é calculado" já avisa
    estado = st.session_state
    inicializar_pesos(estado, padrao_pct)
    rascunho, validos = estado[CHAVE_PESOS_RASCUNHO], estado[CHAVE_PESOS_VALIDOS]
    personalizado = not eh_padrao(validos, padrao_pct)

    with st.expander("Ajustar pesos", expanded=personalizado or not soma_valida(rascunho)):
        st.caption(
            "Teste outros pesos para os quatro critérios. Eles precisam somar 100%; o ranking, o gráfico e "
            "a explicação abaixo são recalculados na hora."
        )
        for criterio, info in CRITERIOS.items():
            estado[chave_slider(criterio)] = rascunho[criterio]  # o widget recebe o valor persistente
            st.slider(
                info.nome, min_value=0.0, max_value=100.0, step=1.0, format="%g%%",
                key=chave_slider(criterio), on_change=guardar_slider, args=(criterio,),
            )
        soma = sum(rascunho.values())
        if soma_valida(rascunho):
            st.caption(f"Soma dos pesos: {formatar_peso(soma / 100)}")
        else:
            st.error(
                f"Os pesos somam {formatar_peso(soma / 100)}, e precisam somar 100%. Enquanto isso, o ranking "
                "continua com os últimos pesos válidos."
            )
        st.button("Voltar ao padrão", on_click=restaurar_pesos, args=(estado, padrao_pct))

    if not personalizado:
        return None
    padrao_texto = " · ".join(f"{CRITERIOS[c].nome} {formatar_peso(p / 100)}" for c, p in padrao_pct.items())
    st.warning(
        "**Pesos personalizados.** Este ranking não usa os pesos padrão do projeto "
        f"({padrao_texto}). Use \"Voltar ao padrão\" para restaurá-los."
    )
    return pesos_para_banco(validos)


# --- Página ------------------------------------------------------------------------------------

st.set_page_config(page_title="Ranking · Radar Expansão", layout="wide")
filtros = componentes.iniciar_pagina()

st.title("Ranking de expansão")
st.caption("Quais cidades abrir primeiro e por quê.")

pesos = dados.ler_pesos()
pesos_personalizados = renderizar_ajuste_pesos(pesos)
if pesos_personalizados:  # o bloco "Como o ranking é calculado" reflete os pesos em uso
    pesos = pd.DataFrame({"criterio": list(pesos_personalizados), "peso": list(pesos_personalizados.values())})
ranking = dados.calcular_ranking(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max, pesos_personalizados)
sem_dados = dados.ler_sem_dados(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max)

if ranking.empty:
    componentes.renderizar_filtro_vazio()
else:
    renderizar_tabela(ranking)
    renderizar_grafico(ranking)
    renderizar_fontes(ranking)
    renderizar_exportacao(ranking, filtros)
    renderizar_mapa(ranking, filtros)
renderizar_sem_dados(sem_dados)
renderizar_como_calculado(pesos, filtros)
