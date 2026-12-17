"""CLI do pipeline: coleta → silver → qualidade → gold, com registro em ``ops`` (spec.md §1.2, §11).

Uso::

    python -m src.pipeline --fonte bcb|ibge|todas [--full]
    python -m src.pipeline --sem-coleta

Uma execução abre ``ops.execucao`` (``rodando``), coleta as fontes pedidas para a bronze,
roda ``10_silver/`` → ``90_qualidade/silver_*`` → ``20_gold/`` → ``90_qualidade/gold_*`` e
fecha o registro com o status:

- ``sucesso``: tudo certo;
- ``parcial``: alguma partição ou série falhou na coleta, ou alguma checagem bloqueante
  falhou (bloqueante da silver pula a gold, para ela não ser montada sobre dado ruim;
  bloqueante da gold faz ROLLBACK e a gold anterior fica no ar);
- ``falha``: exceção não tratada. Grava ``erro`` e o processo sai com código 1, para o
  GitHub Actions ficar vermelho. ``sucesso`` e ``parcial`` saem com 0; no Actions, o status vai
  para ``$GITHUB_OUTPUT``, e uma ``parcial`` abre uma issue pelo ``avisos.yml`` (issue #120).

Processo que morre no meio deixa a execução em ``rodando``: a execução seguinte a fecha como ``falha``
(``db.encerrar_execucoes_travadas``).

Transações: a conexão é aberta em ``autocommit``. Cada registro em ``ops`` é confirmado na
hora, e cada indicador coletado fica em sua própria transação (``conn.transaction()``): se a
coleta de um indicador quebra, só ele é desfeito. A gold e as checagens dela rodam numa
transação só (``reconstruir_gold``). Se quem chama já abriu uma transação (os testes), os
blocos viram savepoints.

Depois do COMMIT da gold, ``resumo_ia.executar`` gera o resumo por IA de cada recorte (PRD R15, spec.md
§11.1). Fica fora da transação e nunca muda o status da execução: sem ``GROQ_API_KEY`` é pulado;
falha da API ou números reprovados viram etapa ``gold / resumo_ia`` e checagem em ``ops``.

Carga incremental (spec.md §7): sem ``--full`` cada coletor parte do watermark da silver (BCB:
``max(data)`` menos 10 dias; IBGE: períodos novos mais o último já carregado, via ``/periodos``).
Sem dado novo nenhuma chamada de dados é feita, mas silver, qualidade e gold rodam do mesmo
jeito e a execução fica registrada com 0 linhas novas. ``--full`` ignora os watermarks.
``ops.execucao.modo`` guarda ``incremental`` ou ``full``.

Reprocessamento (issue #142, spec.md §7): ``--sem-coleta`` refaz silver e gold a partir da bronze, sem
chamar o IBGE nem o BCB, com as mesmas checagens, o mesmo ROLLBACK e o mesmo registro. ``modo`` =
``sem_coleta``; não conta como atualização dos dados no banner de frescor.

Malha municipal (issue #38, spec.md §2.4, §7): depois do IBGE, ``coletar_malhas`` busca o GeoJSON de cada
UF. Com ``--full`` todas; sem ele só as UFs que ainda não têm malha na bronze.
"""

import argparse
import logging
import sys
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date

import psycopg
import requests

from src import config, db, resumo_ia
from src.ingestao import bcb, ibge, malha
from src.ingestao.http import ErroColeta, criar_sessao
from src.transformacao import runner

log = logging.getLogger(__name__)

FONTES = ("bcb", "ibge", "todas")
EVENTO_AGENDADO = "schedule"

# Indicadores coletáveis de cada fonte, na ordem dos códigos. Os códigos vivem só em
# silver.dim_indicador; os coletores leem agregado, variável e série de lá.
SQL_LISTAR_INDICADORES = """
SELECT indicador
FROM silver.dim_indicador
WHERE fonte = %s
  AND ((agregado IS NOT NULL AND variavel IS NOT NULL) OR serie_sgs IS NOT NULL)
ORDER BY agregado, variavel, serie_sgs, indicador
"""

Reconectar = Callable[[], AbstractContextManager[psycopg.Connection]]


@dataclass(frozen=True)
class Resultado:
    execucao_id: uuid.UUID
    status: str


def determinar_gatilho() -> str:
    """``agenda`` quando o GitHub Actions disparou pelo cron; senão ``manual``."""
    return "agenda" if config.ler_variavel("GITHUB_EVENT_NAME") == EVENTO_AGENDADO else "manual"


def registrar_status_no_actions(status: str) -> None:
    """Entrega o status ao GitHub Actions: ``status=<status>`` em ``$GITHUB_OUTPUT``.

    ``parcial`` sai com código 0 e o workflow fica verde. Com esta saída, o passo "Marcar execução
    parcial" do ``bcb.yml`` e do ``ibge.yml`` roda, e o ``avisos.yml`` abre a issue (issue #120,
    spec.md §9.4). Fora do Actions a variável não existe e nada é gravado.
    """
    caminho = config.ler_variavel("GITHUB_OUTPUT")
    if caminho is None:
        return
    with open(caminho, "a", encoding="utf-8") as saida:
        saida.write(f"status={status}\n")


def listar_indicadores(conn: psycopg.Connection, fonte: str) -> list[str]:
    """Indicadores da ``fonte`` (``IBGE`` ou ``BCB``) em ``silver.dim_indicador``."""
    return [linha[0] for linha in conn.execute(SQL_LISTAR_INDICADORES, (fonte,)).fetchall()]


def _ms_desde(inicio: float) -> int:
    return round((time.perf_counter() - inicio) * 1000)


def registrar_falha_coleta(
    conn: psycopg.Connection,
    execucao_id,
    tabela: str,
    contexto: str,
    url: str,
    status: int | None,
    mensagem: str,
) -> None:
    """Etapa ``falha`` na bronze com a URL e a mensagem de erro (spec.md §6.3), também no log (issue #186)."""
    detalhe = f"{contexto}: {url} (status={status}): {mensagem}"
    log.warning("Falha de coleta em %s: %s", tabela, detalhe)
    db.registrar_etapa(
        conn,
        execucao_id,
        "bronze",
        tabela,
        "falha",
        detalhe=detalhe,
    )


def _montar_detalhe(chamadas: int, indicadores: list[str], falhas: int, avisos: list[str]) -> str:
    partes = [f"{chamadas} chamada(s) de dados", f"indicadores: {', '.join(indicadores) or 'nenhum'}"]
    if falhas:
        partes.append(f"{falhas} falha(s), ver etapas com status falha")
    if avisos:
        partes.append("avisos: " + " | ".join(avisos))
    return "; ".join(partes)


def coletar_ibge(
    conn: psycopg.Connection,
    execucao_id,
    sessao: requests.Session,
    pausa: float,
    incremental: bool = False,
) -> int:
    """Localidades + agregados do IBGE → bronze. Devolve quantas falhas foram registradas.

    ``incremental``: agregados buscam só períodos novos + o último carregado (spec.md §7).

    Localidades vem primeiro: os agregados municipais usam a resposta mais recente dela na
    bronze. Se ela falhar, a coleta segue com a Localidades anterior.
    """
    falhas = 0

    inicio = time.perf_counter()
    try:
        with conn.transaction():
            inseridas = ibge.coletar_localidades(conn, execucao_id, sessao=sessao)
    except ErroColeta as erro:
        registrar_falha_coleta(
            conn, execucao_id, "ibge_localidades", "localidades", erro.url, erro.status, erro.mensagem
        )
        falhas += 1
    else:
        db.registrar_etapa(
            conn,
            execucao_id,
            "bronze",
            "ibge_localidades",
            "sucesso",
            linhas_inseridas=inseridas,
            duracao_ms=_ms_desde(inicio),
            detalhe="1 chamada de dados",
        )

    inicio = time.perf_counter()
    indicadores = listar_indicadores(conn, "IBGE")
    inseridas = chamadas = falhas_agregados = 0
    avisos: list[str] = []
    for indicador in indicadores:
        if pausa > 0:  # coletar_agregado pausa entre as próprias chamadas; aqui, antes de cada indicador
            time.sleep(pausa)
        try:
            with conn.transaction():
                resultado = ibge.coletar_agregado(
                    conn, execucao_id, indicador, sessao=sessao, pausa=pausa, incremental=incremental
                )
        except ErroColeta as erro:  # /periodos falhou: nada do indicador foi gravado
            registrar_falha_coleta(
                conn, execucao_id, "ibge_agregados", indicador, erro.url, erro.status, erro.mensagem
            )
            falhas_agregados += 1
            continue
        inseridas += resultado.inseridas
        chamadas += resultado.chamadas
        avisos += resultado.avisos
        for falha in resultado.falhas:
            registrar_falha_coleta(
                conn, execucao_id, "ibge_agregados", indicador, falha.url, falha.status, falha.mensagem
            )
            falhas_agregados += 1

    db.registrar_etapa(
        conn,
        execucao_id,
        "bronze",
        "ibge_agregados",
        "falha" if falhas_agregados else "sucesso",
        linhas_inseridas=inseridas,
        duracao_ms=_ms_desde(inicio),
        detalhe=_montar_detalhe(chamadas, indicadores, falhas_agregados, avisos),
    )
    log.info(
        "IBGE: %s chamada(s) de dados aos agregados + Localidades, %s linha(s) nova(s), %s falha(s)",
        chamadas, inseridas, falhas + falhas_agregados,
    )
    return falhas + falhas_agregados


def coletar_malhas(
    conn: psycopg.Connection,
    execucao_id,
    sessao: requests.Session,
    pausa: float,
    incremental: bool = False,
) -> int:
    """Malha municipal do IBGE → ``bronze.ibge_malhas`` (spec.md §7). Devolve quantas UFs falharam.

    ``--full`` coleta as 27 UFs; no incremental só as UFs que ainda não têm malha na bronze.
    """
    inicio = time.perf_counter()
    resultado = malha.coletar_malhas(conn, execucao_id, sessao=sessao, pausa=pausa, incremental=incremental)
    for falha in resultado.falhas:
        registrar_falha_coleta(
            conn, execucao_id, "ibge_malhas", f"uf {falha.uf_id}", falha.url, falha.status, falha.mensagem
        )
    detalhe = f"{resultado.chamadas} chamada(s) de dados; UFs: {', '.join(map(str, resultado.ufs)) or 'nenhuma'}"
    if resultado.falhas:
        detalhe += f"; {len(resultado.falhas)} falha(s), ver etapas com status falha"
    db.registrar_etapa(
        conn,
        execucao_id,
        "bronze",
        "ibge_malhas",
        "falha" if resultado.falhas else "sucesso",
        linhas_inseridas=resultado.inseridas,
        duracao_ms=_ms_desde(inicio),
        detalhe=detalhe,
    )
    log.info("Malha: %s linha(s) nova(s), %s falha(s)", resultado.inseridas, len(resultado.falhas))
    return len(resultado.falhas)


def coletar_bcb(
    conn: psycopg.Connection,
    execucao_id,
    sessao: requests.Session,
    incremental: bool = False,
    data_final: date | None = None,
) -> int:
    """Séries do BCB SGS → bronze. Devolve quantas séries falharam.

    ``incremental``: cada série parte de ``max(data)`` da silver menos 10 dias (spec.md §7).
    ``data_final``: último dia pedido à API; padrão = hoje.

    Série que falha (``ErroColeta`` em qualquer janela) é desfeita inteira e registrada
    com a URL; as demais seguem.
    """
    inicio = time.perf_counter()
    indicadores = listar_indicadores(conn, "BCB")
    inseridas = falhas = 0
    for indicador in indicadores:
        try:
            with conn.transaction():
                inseridas += bcb.coletar_serie(
                    conn,
                    execucao_id,
                    indicador,
                    data_final=data_final,
                    sessao=sessao,
                    incremental=incremental,
                )
        except ErroColeta as erro:
            registrar_falha_coleta(conn, execucao_id, "bcb_sgs", indicador, erro.url, erro.status, erro.mensagem)
            falhas += 1
    db.registrar_etapa(
        conn,
        execucao_id,
        "bronze",
        "bcb_sgs",
        "falha" if falhas else "sucesso",
        linhas_inseridas=inseridas,
        duracao_ms=_ms_desde(inicio),
        detalhe=f"séries: {', '.join(indicadores) or 'nenhuma'}"
        + (f"; {falhas} falha(s), ver etapas com status falha" if falhas else ""),
    )
    log.info("BCB: %s linha(s) nova(s), %s falha(s)", inseridas, falhas)
    return falhas


def reconstruir_gold(conn: psycopg.Connection, execucao_id) -> bool:
    """Gold atômica (spec.md §1.3, §11): ``20_gold/`` e ``gold_*`` numa transação só.

    Checagem bloqueante reprovada → ROLLBACK: o dashboard segue com a gold anterior. As
    checagens são gravadas em ``ops`` depois, fora da transação, para o ROLLBACK não apagar o
    registro da falha. O ROLLBACK também desfaz as etapas ``gold/*``, gravadas pelo runner,
    então a falha ganha a etapa ``gold / transacao_gold`` com o motivo.
    Devolve ``True`` se alguma checagem bloqueante falhou.
    """
    params = {"execucao_id": execucao_id}
    resultados: list[runner.ResultadoChecagem] = []
    reprovadas: list[runner.ResultadoChecagem] = []
    with conn.transaction():
        runner.executar_pasta(conn, "20_gold", params)
        resultados = runner.coletar_checagens(conn, "90_qualidade", "gold_", params)
        reprovadas = [r for r in resultados if r.bloqueante and not r.passou]
        if reprovadas:
            raise psycopg.Rollback()  # desfaz só este bloco (vira savepoint se já há transação)
    db.registrar_checagens(conn, execucao_id, "gold", resultados)
    if not reprovadas:
        return False
    nomes = ", ".join(r.checagem for r in reprovadas)
    log.warning("Checagem bloqueante da gold falhou (%s): ROLLBACK, a gold anterior foi mantida", nomes)
    db.registrar_etapa(
        conn,
        execucao_id,
        "gold",
        "transacao_gold",
        "falha",
        detalhe=f"ROLLBACK: checagem bloqueante reprovada: {nomes}; a gold anterior foi mantida",
    )
    return True


def executar_transformacao(conn: psycopg.Connection, execucao_id) -> bool:
    """Silver → checagens da silver → gold → checagens da gold (spec.md §1.2).

    Devolve ``True`` se alguma checagem bloqueante falhou. Bloqueante da silver que falha
    pula a gold; bloqueante da gold que falha desfaz a gold. Nos dois casos o dashboard segue
    com a gold anterior (spec.md §11).
    """
    params = {"execucao_id": execucao_id}
    runner.executar_pasta(conn, "10_silver", params)
    runner.executar_pasta(conn, "90_qualidade", params, prefixo="silver_")
    if db.contar_checagens_bloqueantes_falhas(conn, execucao_id, "silver"):
        log.warning("Checagem bloqueante da silver falhou: a gold não será reconstruída")
        return True
    return reconstruir_gold(conn, execucao_id)


def finalizar_com_falha(
    conn: psycopg.Connection, execucao_id, erro: BaseException, reconectar: Reconectar | None
) -> None:
    """Grava ``falha`` e o erro. Se a conexão caiu, tenta numa conexão nova; se não der, só loga."""
    mensagem = f"{type(erro).__name__}: {erro}".strip()
    try:
        db.finalizar_execucao(conn, execucao_id, "falha", mensagem)
        return
    except psycopg.Error as erro_registro:
        log.warning("Não deu para gravar a falha na conexão atual: %s", erro_registro)
    if reconectar is None:
        log.error("Execução %s ficou sem registro de falha em ops.execucao", execucao_id)
        return
    try:
        with reconectar() as nova:
            db.finalizar_execucao(nova, execucao_id, "falha", mensagem)
    except (psycopg.Error, config.ErroConfiguracao) as erro_registro:
        log.error("Execução %s ficou sem registro de falha em ops.execucao: %s", execucao_id, erro_registro)


def executar(
    conn: psycopg.Connection,
    fonte: str = "todas",
    full: bool = False,
    *,
    sem_coleta: bool = False,
    gatilho: str | None = None,
    sessao: requests.Session | None = None,
    pausa: float | None = None,
    reconectar: Reconectar | None = None,
    data_final_bcb: date | None = None,
) -> Resultado:
    """Uma execução completa do pipeline. Exceção não tratada → ``falha`` gravada e relançada.

    ``sem_coleta``: pula a coleta e refaz silver e gold com o que já está na bronze (``fonte`` fica ``todas``).
    ``reconectar`` abre uma conexão nova para gravar a ``falha`` quando ``conn`` caiu.
    ``data_final_bcb``: último dia pedido ao BCB; padrão = hoje. Os testes fixam a data por aqui.
    """
    if fonte not in FONTES:
        raise ValueError(f"Fonte inválida: {fonte!r} (use {', '.join(FONTES)})")
    if sem_coleta and (full or fonte != "todas"):
        raise ValueError("sem_coleta refaz tudo a partir da bronze: não combina com fonte nem com full")
    modo = "sem_coleta" if sem_coleta else "full" if full else "incremental"
    db.encerrar_execucoes_travadas(conn)
    execucao_id = db.iniciar_execucao(conn, gatilho or determinar_gatilho(), fonte, modo)
    try:
        falhas = 0
        if not sem_coleta:
            sessao = sessao or criar_sessao()
            pausa = config.IBGE_PAUSA_SEGUNDOS if pausa is None else pausa
            if fonte in ("ibge", "todas"):
                falhas += coletar_ibge(conn, execucao_id, sessao, pausa, incremental=not full)
                falhas += coletar_malhas(conn, execucao_id, sessao, pausa, incremental=not full)
            if fonte in ("bcb", "todas"):
                falhas += coletar_bcb(
                    conn, execucao_id, sessao, incremental=not full, data_final=data_final_bcb
                )
        checagem_falhou = executar_transformacao(conn, execucao_id)
        if not checagem_falhou:  # gold nova e já confirmada; resumo_ia.executar nunca levanta (spec.md §11.1)
            resumo_ia.executar(conn, execucao_id)
        status = "parcial" if falhas or checagem_falhou else "sucesso"
        db.finalizar_execucao(conn, execucao_id, status)
    except Exception as erro:
        log.error("Execução %s falhou: %s: %s", execucao_id, type(erro).__name__, erro)
        finalizar_com_falha(conn, execucao_id, erro, reconectar)
        raise
    return Resultado(execucao_id, status)


def montar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.pipeline",
        description="Coleta as APIs para a bronze e reconstrói silver e gold, com registro em ops.",
    )
    origem = parser.add_mutually_exclusive_group(required=True)
    origem.add_argument("--fonte", choices=FONTES, help="quais fontes coletar")
    origem.add_argument(
        "--sem-coleta",
        action="store_true",
        help="não chama o IBGE nem o BCB: refaz silver e gold a partir da bronze",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="carga completa: ignora os watermarks e busca todo o histórico (padrão: só o período novo)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = montar_parser()
    args = parser.parse_args(argv)
    if args.sem_coleta and args.full:
        parser.error("--full busca todo o histórico nas APIs: não combina com --sem-coleta")
    try:
        with db.conectar(autocommit=True) as conn:
            resultado = executar(
                conn,
                args.fonte or "todas",
                args.full,
                sem_coleta=args.sem_coleta,
                reconectar=lambda: db.conectar(autocommit=True),
            )
    except Exception:
        log.exception("Pipeline interrompido")
        return 1
    registrar_status_no_actions(resultado.status)
    if resultado.status == "parcial":
        log.warning("Execução %s terminou como parcial: veja ops.execucao_etapa", resultado.execucao_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
