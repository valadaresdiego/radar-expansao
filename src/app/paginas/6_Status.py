"""Status do pipeline (PRD R9; spec.md §8, §11; issue #31).

Única página que lê ``ops`` além da gold (e ``pg_database_size``). Não lê as camadas brutas. Todo SQL
fica em ``src/app/dados.py``. Mostra qualquer checagem gravada em ``ops.checagem_qualidade``, sem
lista fixa de nomes.
"""

import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)

import json
import logging

import pandas as pd
import psycopg
import streamlit as st

from src.app import componentes, dados, formatacao
from src.config import ErroConfiguracao

log = logging.getLogger(__name__)

LIMITE_BANCO_MB = 500  # Supabase free (spec.md §13.3)
ALERTA_BANCO = 0.8  # acima de 80% do limite, avisa
# "travada" não existe em ops: dados.ler_execucoes a deriva de uma "rodando" antiga (issue #84)
ROTULOS_STATUS = {
    "sucesso": "Sucesso", "parcial": "Parcial", "falha": "Falha", "rodando": "Rodando",
    "travada": "Possivelmente travada",
}
CORES_STATUS = {
    "sucesso": "#1b7f3b", "parcial": "#b26a00", "falha": "#c62828", "rodando": "#1565c0", "travada": "#c62828",
}
ROTULOS_GATILHO = {"agenda": "Agenda", "manual": "Manual"}
ROTULOS_ESCOPO = {"bcb": "BCB", "ibge": "IBGE", "todas": "Todas"}
ROTULOS_MODO = {"incremental": "Incremental", "full": "Completa", "sem_coleta": "Sem coleta"}


def formatar_duracao(segundos) -> str:
    if formatacao.eh_ausente(segundos):
        return formatacao.TRACO
    total = round(float(segundos))
    minutos, resto = divmod(total, 60)
    return f"{minutos} min {resto:02d} s" if minutos else f"{resto} s"


def formatar_nulos(nulos) -> str:
    """``{"populacao_estimada": 1}`` → ``"populacao_estimada: 1"``. Ausente → ``—``."""
    if nulos is None:
        return formatacao.TRACO
    if isinstance(nulos, str):
        try:
            nulos = json.loads(nulos)
        except ValueError:
            return nulos
    if not isinstance(nulos, dict) or not nulos:
        return formatacao.TRACO
    return "; ".join(f"{chave}: {formatacao.formatar_numero(valor)}" for chave, valor in nulos.items())


def rotulo(mapa: dict, valor) -> str:
    return formatacao.TRACO if formatacao.eh_ausente(valor) else mapa.get(valor, str(valor))


def pintar_status(coluna: pd.Series) -> list[str]:
    cores = {ROTULOS_STATUS[k]: v for k, v in CORES_STATUS.items()}
    return [f"color: white; background-color: {cores[v]}" if v in cores else "" for v in coluna]


def descrever_execucao(linha) -> str:
    return (
        f"{formatacao.formatar_data_hora(linha['iniciado_em'])} · "
        f"{rotulo(ROTULOS_ESCOPO, linha['escopo'])} · {rotulo(ROTULOS_STATUS, linha['status'])}"
    )


def renderizar_resumo() -> None:
    frescor = dados.ler_frescor()
    tamanho_mb = dados.ler_tamanho_banco() / (1024 * 1024)
    uso = tamanho_mb / LIMITE_BANCO_MB
    col_sucesso, col_banco = st.columns(2)
    with col_sucesso:
        st.metric("Última execução com sucesso", formatacao.formatar_data_hora(frescor.get("ultimo_sucesso_em")))
    with col_banco:
        st.metric(
            "Tamanho do banco",
            f"{formatacao.formatar_numero(tamanho_mb, 1)} MB de {LIMITE_BANCO_MB} MB",
        )
        st.progress(min(uso, 1.0), text=f"{formatacao.formatar_percentual(uso * 100)} do limite do plano gratuito")
        if uso >= ALERTA_BANCO:
            st.warning("O banco está perto do limite de 500 MB do Supabase gratuito.", icon=":material/warning:")


def renderizar_execucoes(execucoes: pd.DataFrame) -> None:
    st.subheader("Últimas execuções")
    tabela = pd.DataFrame(
        {
            "Início": execucoes["iniciado_em"].map(formatacao.formatar_data_hora),
            "Duração": execucoes["duracao_s"],
            "Gatilho": execucoes["gatilho"].map(lambda v: rotulo(ROTULOS_GATILHO, v)),
            "Escopo": execucoes["escopo"].map(lambda v: rotulo(ROTULOS_ESCOPO, v)),
            "Modo": execucoes["modo"].map(lambda v: rotulo(ROTULOS_MODO, v)),
            "Status": execucoes["status"].map(lambda v: rotulo(ROTULOS_STATUS, v)),
        }
    )
    estilizada = formatacao.estilizar_tabela(tabela, {"Duração": formatar_duracao})
    componentes.renderizar_tabela(estilizada.apply(pintar_status, subset=["Status"]))


def renderizar_problemas(execucao, etapas: pd.DataFrame, checagens: pd.DataFrame) -> None:
    """Destaque do que falhou: erro da execução, partições com erro e checagens reprovadas."""
    falhas = etapas[etapas["status"] == "falha"]
    reprovadas = checagens[~checagens["passou"].astype(bool)]
    if execucao["status"] == "sucesso" and falhas.empty and reprovadas.empty:
        st.success("Execução sem falhas.", icon=":material/check_circle:")
        return
    if execucao["status"] == "parcial":
        st.warning(
            "Execução parcial: parte da coleta ou das checagens falhou. Os dados no ar podem ser da "
            "execução anterior. Detalhes abaixo.",
            icon=":material/warning:",
        )
    if not formatacao.eh_ausente(execucao["erro"]):
        st.error(f"Erro da execução: {execucao['erro']}", icon=":material/error:")
    for _, etapa in falhas.iterrows():
        detalhe = etapa["detalhe"] if not formatacao.eh_ausente(etapa["detalhe"]) else "sem detalhe"
        st.error(f"Falha em {etapa['camada']}.{etapa['tabela']}: {detalhe}", icon=":material/error:")
    for _, chk in reprovadas.sort_values("bloqueante", ascending=False, kind="stable").iterrows():
        detalhe = f" ({chk['detalhe']})" if not formatacao.eh_ausente(chk["detalhe"]) else ""
        if chk["bloqueante"]:
            st.error(f"Checagem bloqueante reprovada: {chk['checagem']}{detalhe}", icon=":material/block:")
        else:
            st.warning(f"Checagem reprovada: {chk['checagem']}{detalhe}", icon=":material/warning:")


def renderizar_etapas(etapas: pd.DataFrame) -> None:
    st.subheader("Linhas por camada e tabela")
    if etapas.empty:
        st.info("Esta execução não registrou etapas.")
        return
    tabela = pd.DataFrame(
        {
            "Camada": etapas["camada"],
            "Tabela": etapas["tabela"],
            "Status": etapas["status"].map(lambda v: "Falha" if v == "falha" else "Sucesso"),
            "Inseridas": etapas["linhas_inseridas"],
            "Atualizadas": etapas["linhas_atualizadas"],
            "Descartadas": etapas["linhas_descartadas"],
            "Nulos": etapas["nulos"].map(formatar_nulos),
            "Duração": pd.to_numeric(etapas["duracao_ms"]) / 1000,  # em segundos
            "Detalhe": etapas["detalhe"].map(lambda v: formatacao.TRACO if formatacao.eh_ausente(v) else v),
        }
    )

    def pintar_falha(linha: pd.Series) -> list[str]:
        return ["background-color: #fdecea; color: #7f1d1d" if linha["Status"] == "Falha" else "" for _ in linha]

    formatos = {
        "Inseridas": formatacao.formatar_numero,
        "Atualizadas": formatacao.formatar_numero,
        "Descartadas": formatacao.formatar_numero,
        "Duração": formatar_duracao,
    }
    estilizada = formatacao.estilizar_tabela(tabela, formatos)
    componentes.renderizar_tabela(estilizada.apply(pintar_falha, axis=1))


def renderizar_checagens(checagens: pd.DataFrame) -> None:
    st.subheader("Checagens de qualidade")
    if checagens.empty:
        st.info("Esta execução não registrou checagens.")
        return
    reprovadas = int((~checagens["passou"].astype(bool)).sum())
    st.caption(f"{len(checagens)} checagens, {reprovadas} reprovada(s). Reprovadas e bloqueantes primeiro.")
    tabela = pd.DataFrame(
        {
            "Resultado": checagens["passou"].map(lambda v: "Passou" if v else "Reprovou"),
            "Bloqueante": checagens["bloqueante"].map(lambda v: "Sim" if v else "Não"),
            "Camada": checagens["camada"],
            "Checagem": checagens["checagem"],
            "Detalhe": checagens["detalhe"].map(lambda v: formatacao.TRACO if formatacao.eh_ausente(v) else v),
        }
    )

    def pintar_reprovada(linha: pd.Series) -> list[str]:
        return ["background-color: #fdecea; color: #7f1d1d" if linha["Resultado"] == "Reprovou" else "" for _ in linha]

    st.dataframe(tabela.style.apply(pintar_reprovada, axis=1), hide_index=True, width="stretch")


st.set_page_config(page_title="Status do pipeline · Radar Expansão", layout="wide")
st.title("Status do pipeline")
st.caption("Se o pipeline rodou, com que dados e com que qualidade.")

try:
    componentes.renderizar_banner_frescor()
    renderizar_resumo()
    execucoes = dados.ler_execucoes()
    if execucoes.empty:
        st.info("Nenhuma execução registrada ainda. Rode o pipeline para ver o status aqui.")
        st.stop()
    renderizar_execucoes(execucoes)

    linhas = {str(linha["execucao_id"]): linha for _, linha in execucoes.iterrows()}
    st.subheader("Execução selecionada")
    escolhida = st.selectbox(
        "Execução", options=list(linhas), format_func=lambda i: descrever_execucao(linhas[i]), key="status_execucao"
    )
    execucao = linhas[escolhida]
    if execucao["status"] == "rodando":
        st.info("Esta execução ainda está em andamento.", icon=":material/hourglass_top:")
    elif execucao["status"] == "travada":
        st.warning(
            "Esta execução não registrou o fim: provavelmente foi interrompida no meio (tempo esgotado ou queda "
            "de conexão). Os dados no ar podem ser da execução anterior.",
            icon=":material/hourglass_disabled:",
        )
    etapas = dados.ler_etapas(escolhida)
    checagens = dados.ler_checagens(escolhida)
except (psycopg.Error, ErroConfiguracao):
    log.exception("Falha ao ler o status do pipeline")
    st.error(componentes.MENSAGEM_ERRO_BANCO, icon=":material/cloud_off:")
    st.stop()

renderizar_problemas(execucao, etapas, checagens)
renderizar_etapas(etapas)
renderizar_checagens(checagens)
