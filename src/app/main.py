"""Menu lateral do app (issue #103) e página Início: teste dos 30 segundos (spec.md §8, issue #25).

Este arquivo roda em todas as páginas: monta o menu e entrega a vez à página aberta.

Início, sem nenhum clique: veredito do termômetro, as 5 cidades prioritárias do recorte com a nota final
e o principal motivo de cada uma, e a data dos dados (banner de frescor, desenhado por
``componentes.iniciar_pagina``). Os pesos mostrados vêm de ``gold.pesos_ranking``.
"""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

from typing import NamedTuple

import pandas as pd
import streamlit as st

from src.app import recarga

recarga.descartar_modulos_antigos()  # antes dos módulos que podem estar antigos depois de um deploy (issue #158)

from src.app import componentes, dados, formatacao
from src.criterios import CRITERIOS, identificar_criterio_principal

TOP_N = 5


class Pagina(NamedTuple):
    arquivo: str  # dentro de src/app/paginas/
    url: str  # caminho na URL pública; já foi compartilhado, não muda
    nome: str  # título no menu lateral e nos links da Início
    icone: str
    descricao: str  # o que a página responde


# Não renomeie a pasta para "pages": o Streamlit voltaria a montar o menu pelos nomes dos arquivos.
PAGINAS = (
    Pagina("1_Ranking.py", "Ranking", "Ranking", ":material/leaderboard:", "como cada cidade chegou à nota"),
    Pagina("2_Mercado_da_UF.py", "Mercado_da_UF", "Mercado da UF", ":material/bar_chart:", "maiores, mais dinâmicas e mais ricas"),
    Pagina("3_Municipios.py", "Municipios", "Municípios", ":material/location_city:", "busque uma cidade e veja os indicadores"),
    Pagina("4_Brasil_por_Regiao.py", "Brasil_por_Regiao", "Brasil por região", ":material/map:", "onde há mais cidades de renda alta"),
    Pagina("5_Termometro.py", "Termometro", "Termômetro", ":material/thermostat:", "o cenário econômico em detalhe"),
    Pagina("6_Status.py", "Status", "Status do pipeline", ":material/sync:", "quando os dados foram atualizados"),
)


def descrever_recorte(filtros: componentes.Filtros, regioes: dict[str, str]) -> str:
    """``"MG"``, ``"Sudeste"`` ou ``"Brasil"``, conforme o filtro."""
    if filtros.uf:
        return filtros.uf
    if filtros.regiao:
        return regioes.get(filtros.regiao, filtros.regiao)
    return "Brasil"


def montar_motivo(linha: pd.Series) -> str:
    """"Destaque: poder de compra (PIB per capita, nota 87 de 100)": o critério de maior contribuição da
    cidade e o indicador que puxou a nota, em linguagem simples (issue #83)."""
    chave = identificar_criterio_principal(linha)
    if chave is None:
        return formatacao.TRACO
    criterio = CRITERIOS[chave]
    nota = formatacao.formatar_numero(linha.get(criterio.coluna_nota), 0)
    return f"Destaque: {criterio.nome.lower()} ({criterio.indicador_curto}, nota {nota} de 100)"


def montar_resumo_sinais(sinais: pd.DataFrame) -> str:
    """"Selic meta: Favorável · IPCA acumulado em 12 meses: Neutro · Dólar (câmbio livre): Sem dado"."""
    partes = []
    for _, sinal in sinais.iterrows():
        titulo = componentes.TITULOS_SINAL.get(sinal["indicador"], sinal["indicador"])
        rotulo = componentes.ROTULOS_SINAL.get(None if formatacao.eh_ausente(sinal["sinal"]) else sinal["sinal"])
        partes.append(f"{titulo}: {rotulo}")
    return " · ".join(partes)


def renderizar_veredito() -> None:
    termometro = dados.ler_termometro()
    veredito = termometro.veredito
    if veredito is None:
        st.info("O termômetro ainda não tem veredito: o pipeline não rodou até o fim.", icon=":material/info:")
        return
    cor = componentes.CORES_VEREDITO.get(veredito["veredito"], "gray")
    st.caption("Momento para expandir?")
    st.markdown(f"## :{cor}[{veredito['veredito']}]")
    st.write(
        f"Sinais: {formatacao.formatar_numero(veredito['favoraveis'])} favorável(is) e "
        f"{formatacao.formatar_numero(veredito['desfavoraveis'])} desfavorável(is) de 3. "
        f"{montar_resumo_sinais(termometro.sinais)}."
    )


def resumo_vale_para(resumo: dict, ranking: pd.DataFrame) -> bool:
    """O resumo só vale se as cidades que ele recebeu são as do top 5 atual (gold nova, IA que falhou)."""
    antigos = [c.get("nome") for c in (resumo.get("entrada") or {}).get("ranking", [])]
    return antigos == list(ranking.head(TOP_N)["nome"])


def renderizar_resumo_ia(filtros: componentes.Filtros, ranking: pd.DataFrame) -> None:
    """Resumo por IA do recorte (PRD R15): só na faixa padrão, com selo e data; sem resumo, nada aparece."""
    if not filtros.faixa_padrao:
        return
    resumo = dados.ler_resumo_ia(*filtros.recorte)
    if resumo is None or not resumo_vale_para(resumo, ranking):
        return
    with st.container(border=True):
        st.markdown(resumo["texto"].replace("$", r"\$"))  # "$" abriria uma fórmula (LaTeX) no Markdown
        gerado_em = formatacao.formatar_data_hora(resumo["gerado_em"])
        st.caption(f":violet-badge[:material/auto_awesome: Gerado por IA] em {gerado_em}")


def renderizar_pesos() -> None:
    pesos = dados.ler_pesos()
    if pesos.empty:
        return
    partes = [
        f"{CRITERIOS[linha.criterio].nome} {formatacao.formatar_peso(linha.peso)}"
        for linha in pesos.itertuples()
        if linha.criterio in CRITERIOS
    ]
    st.caption(f"Nota final de 0 a 100 = soma das notas de cada critério vezes o peso: {'; '.join(partes)}.")


def renderizar_top(filtros: componentes.Filtros) -> None:
    regioes = componentes.listar_regioes(dados.ler_recortes())
    recorte = descrever_recorte(filtros, regioes)
    faixa = formatacao.formatar_faixa_populacao(filtros.pop_min, filtros.pop_max)
    st.subheader(f"Cidades para priorizar: {recorte}")
    st.caption(f"{faixa}.")

    ranking = dados.calcular_ranking(filtros.uf, filtros.regiao, filtros.pop_min, filtros.pop_max)
    if ranking.empty:
        componentes.renderizar_filtro_vazio()
        return

    renderizar_resumo_ia(filtros, ranking)
    for _, linha in ranking.head(TOP_N).iterrows():
        with st.container(border=True):
            c_pos, c_nome, c_nota, c_motivo = st.columns([1, 4, 2, 6], vertical_alignment="center")
            c_pos.markdown(f"### {formatacao.formatar_numero(linha['posicao'])}º")
            c_nome.markdown(f"**{linha['nome']}** ({linha['uf_sigla']})")
            c_nome.caption(f"{formatacao.formatar_numero(linha['populacao'])} habitantes")
            c_nota.metric("Nota final", formatacao.formatar_numero(linha["score"], 1))
            c_motivo.write(montar_motivo(linha))
    renderizar_pesos()


def montar_pagina(pagina: Pagina):
    return st.Page(f"paginas/{pagina.arquivo}", title=pagina.nome, icon=pagina.icone, url_path=pagina.url)


def renderizar_links() -> None:
    st.markdown("**Quer ir mais fundo?**")
    for pagina in PAGINAS:
        st.page_link(montar_pagina(pagina), label=f"{pagina.nome}: {pagina.descricao}")


def renderizar_inicio() -> None:
    st.set_page_config(page_title="Radar Expansão", page_icon=":material/radar:", layout="wide")
    filtros = componentes.iniciar_pagina()

    st.title("Radar Expansão")
    renderizar_veredito()
    renderizar_top(filtros)
    renderizar_links()


inicio = st.Page(renderizar_inicio, title="Início", icon=":material/home:", default=True)
st.navigation([inicio, *map(montar_pagina, PAGINAS)]).run()
