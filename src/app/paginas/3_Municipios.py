"""Municípios: tabela pesquisável de ``gold.indicadores_municipio`` e cartão do município (issue #28)."""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

import streamlit as st

from src.app import componentes as c
from src.app import dados, formatacao, graficos
from src.app.municipios import (
    filtrar_por_nome,
    filtrar_por_populacao,
    formatar_janela,
    formatar_taxa,
    montar_grafico_pib,
    montar_grafico_populacao,
    montar_tabela_percentis,
    preparar_tabela,
    tem_dados_suficientes,
)


def renderizar_situacao_ranking(linha) -> None:
    posicoes = dados.ler_posicoes_municipio(linha["municipio_id"])
    st.subheader("Situação no ranking")
    if posicoes.empty:
        if tem_dados_suficientes(linha):
            st.info(
                "Fora do ranking da faixa padrão de população: tem dados completos, mas a população "
                f"({formatacao.formatar_numero(linha['populacao'])}) está fora da faixa elegível.",
                icon=":material/info:",
            )
        else:
            motivo = linha["motivo_exclusao"]
            st.warning(
                "Fora do ranking: " + (motivo if not formatacao.eh_ausente(motivo) else "dados insuficientes"),
                icon=":material/block:",
            )
        return
    rotulos = {"uf": f"na UF {linha['uf_sigla']}", "regiao": "na região", "brasil": "no Brasil"}
    colunas = st.columns(len(posicoes))
    for coluna, (_, p) in zip(colunas, posicoes.iterrows()):
        coluna.metric(
            f"Posição {rotulos.get(p['recorte_tipo'], p['recorte'])}",
            f"{formatacao.formatar_numero(p['posicao'])}º de {formatacao.formatar_numero(p['total_recorte'])}",
            help=f"Nota final {formatacao.formatar_numero(p['score'], 1)} (0 a 100)",
        )
    st.caption("Ranking da faixa padrão de população (spec §5.5).")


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
    colunas[0].metric("PIB per capita do município", formatacao.formatar_moeda(pc))
    colunas[1].metric("PIB per capita médio da UF", formatacao.formatar_moeda(pc_uf))
    if formatacao.eh_ausente(pc) or formatacao.eh_ausente(pc_uf) or pc_uf == 0:
        colunas[2].metric("Diferença para a UF", formatacao.TRACO)
    else:
        colunas[2].metric("Diferença para a UF", formatacao.formatar_percentual((pc / pc_uf - 1) * 100, 1, com_sinal=True))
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
            graficos.renderizar(montar_grafico_populacao(serie))
            c.renderizar_legenda_fonte(linha["fonte_populacao"], linha["ano_populacao"])
    with direita:
        st.markdown("**PIB per capita**")
        if serie["pib_per_capita"].isna().all():
            st.caption("Sem PIB na série.")
        else:
            graficos.renderizar(montar_grafico_pib(serie, linha["uf_sigla"]))
            c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
    st.caption(
        "Estimativas até 2021 partem do Censo 2010; de 2024 em diante, do Censo 2022 (ADR-4): compare a "
        "tendência dentro de cada base, não o salto entre elas. O ano do Censo é o ponto losango; "
        "os anos sem estimativa entre o Censo e a próxima são interpolados (círculo vazado)."
    )
    renderizar_comparacao_uf(linha)


def renderizar_cartao(linha) -> None:
    st.header(f"{linha['nome']} ({linha['uf_sigla']})")
    if not formatacao.eh_ausente(linha["motivo_exclusao"]):
        st.warning(f"Dados incompletos: {linha['motivo_exclusao']}", icon=":material/warning:")
    colunas = st.columns(5)
    with colunas[0]:
        st.metric("População", formatacao.formatar_numero(linha["populacao"]))
        c.renderizar_legenda_fonte(linha["fonte_populacao"], linha["ano_populacao"])
    with colunas[1]:
        st.metric("PIB (R$ mil)", formatacao.formatar_numero(linha["pib_mil_reais"]))
        c.renderizar_legenda_fonte(linha["fonte_pib"], linha["ano_pib"])
    with colunas[2]:
        st.metric("PIB per capita", formatacao.formatar_moeda(linha["pib_per_capita"]))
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
    f"{formatacao.formatar_numero(len(visiveis))} município(s)"
    + (f", {formatacao.formatar_numero(fora)} fora da faixa de população do filtro." if fora else ".")
)
c.renderizar_tabela(preparar_tabela(visiveis))

ids = visiveis["municipio_id"].tolist()
rotulos = dict(zip(visiveis["municipio_id"], visiveis["nome"] + " (" + visiveis["uf_sigla"].fillna(formatacao.TRACO) + ")"))
escolhido = st.selectbox("Município selecionado", ids, format_func=rotulos.get)
renderizar_cartao(visiveis[visiveis["municipio_id"] == escolhido].iloc[0])
