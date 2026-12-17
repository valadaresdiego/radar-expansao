"""Página Ranking (issue #26; spec.md §8; PRD §7.3, C1 e C2).

Top 10 do filtro com a nota de cada critério, barras empilhadas das contribuições, lista
"sem dados suficientes" e o bloco "Como o ranking é calculado".

Cada bloco é uma função ``renderizar_*``, chamada no fim do arquivo. A montagem dos dados fica em
``src/app/`` (``ranking.py``, ``mapa.py``, ``exportacao.py``, ``pesos.py``). Nenhum peso nem a regra do
ranking ficam aqui: os números vêm de ``dados.ler_pesos()`` (``gold.pesos_ranking``) e das colunas de
``gold.fn_ranking``.

Pesos ajustáveis (#36, PRD R11): 4 sliders em %, que precisam somar 100%. Soma diferente de 100% é
bloqueada com mensagem e o ranking segue com os últimos pesos válidos (não normaliza). O recálculo é
``gold.fn_ranking(p_pesos => ...)`` via ``dados.calcular_ranking(pesos=...)``; o padrão vem do banco.
"""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

from datetime import datetime

import pandas as pd
import streamlit as st

from src.app import componentes, dados, formatacao, graficos
from src.app.exportacao import montar_csv, montar_nome_arquivo
from src.app.formatacao import TRACO, formatar_numero, formatar_peso
from src.app.mapa import montar_mapa
from src.app.pesos import (
    CHAVE_PESOS_RASCUNHO,
    CHAVE_PESOS_VALIDOS,
    chave_slider,
    eh_padrao,
    guardar_slider,
    inicializar_pesos,
    montar_pesos,
    montar_pesos_pct,
    pesos_para_banco,
    restaurar_pesos,
    soma_valida,
)
from src.app.ranking import (
    TOP_DESTAQUE,
    TOP_TABELA,
    estilizar_top,
    montar_grafico,
    montar_tabela_sem_dados,
    montar_tabela_top,
    primeiro_valor,
)
from src.criterios import CRITERIOS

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
    dia = hoje or datetime.now(formatacao.FUSO_BRASILIA).date()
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
    graficos.renderizar(montar_grafico(ranking))


def renderizar_fontes(ranking: pd.DataFrame) -> None:
    """Fonte e ano de referência de cada indicador (PRD R7)."""
    primeira = ranking.iloc[0]
    fonte_pop, fonte_pib = primeiro_valor(ranking["fonte_populacao"]), primeiro_valor(ranking["fonte_pib"])
    with st.container():
        st.caption(f"**{CRITERIOS['populacao'].nome}**: " + formatacao.legenda_fonte(fonte_pop, primeira["ano_populacao"]))
        st.caption(
            f"**{CRITERIOS['pib_per_capita'].nome}**: " + formatacao.legenda_fonte(fonte_pib, primeira["ano_pib"])
        )
        st.caption(
            f"**{CRITERIOS['crescimento_pop'].nome}**: período {primeiro_valor(ranking['janela_pop']) or TRACO} · "
            f"{formatacao.legenda_fonte(fonte_pop)}"
        )
        st.caption(
            f"**{CRITERIOS['dinamismo'].nome}**: período {primeiro_valor(ranking['janela_pib']) or TRACO} · "
            f"{formatacao.legenda_fonte(fonte_pib)}"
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
    tabela = formatacao.estilizar_tabela(montar_tabela_sem_dados(sem_dados), {"População": formatar_numero})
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
    graficos.renderizar(montar_mapa(ranking, malha))
    st.caption("Malha municipal: IBGE, API de Malhas v3 (geometria simplificada).")


def renderizar_como_calculado(pesos: pd.DataFrame, filtros: componentes.Filtros) -> None:
    """Bloco "Como o ranking é calculado": os pesos vêm de ``gold.pesos_ranking``, nunca do código."""
    st.subheader("Como o ranking é calculado")
    por_criterio = montar_pesos(pesos)
    if not por_criterio:
        st.warning("Os pesos do ranking não estão disponíveis agora, então não é possível detalhar o cálculo.")
        return

    faixa = formatacao.formatar_faixa_populacao(filtros.pop_min, filtros.pop_max)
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
