"""Coletor do BCB SGS: Selic meta e dólar -> ``bronze.bcb_sgs`` (spec.md §2.3, §3.2).

Séries diárias exigem ``dataInicial`` e aceitam janela de no máximo 10 anos; fora
disso a API responde HTTP 406. O coletor usa janelas de no máximo 5 anos.

Transação: as funções recebem ``conn`` e **nunca** fazem commit nem rollback. Quem
chama (pipeline) controla a transação.
"""

import logging
from datetime import UTC, date, datetime, timedelta

import psycopg
import requests
from psycopg.types.json import Jsonb

from src.ingestao import http

logger = logging.getLogger(__name__)

URL_BASE = "https://api.bcb.gov.br"
FORMATO_DATA = "%d/%m/%Y"
ANOS_JANELA = 5
FONTE = "BCB"
DIAS_SOBREPOSICAO = 10  # folga sobre o watermark: cobre feriados e correções da fonte (spec.md §7)

SQL_WATERMARK = "SELECT max(data) FROM silver.fato_indicador_macro WHERE indicador = %s"


def hoje_utc() -> date:
    """Hoje em UTC, como o ``current_date`` do banco e o relógio do GitHub Actions."""
    return datetime.now(UTC).date()


def _somar_anos(dia: date, anos: int) -> date:
    """Soma anos ao dia; 29/02 em ano não bissexto vira 28/02."""
    try:
        return dia.replace(year=dia.year + anos)
    except ValueError:
        return dia.replace(year=dia.year + anos, day=28)


def gerar_janelas(
    data_inicial: date, data_final: date, anos: int = ANOS_JANELA
) -> list[tuple[date, date]]:
    """Janelas ``(inicio, fim)`` contíguas, sem sobreposição e de no máximo ``anos`` anos.

    O fim de uma janela é o dia anterior ao início da próxima. Ambas as pontas são
    inclusivas. ``data_inicial > data_final`` levanta ``ValueError``.
    """
    if anos < 1:
        raise ValueError(f"anos deve ser >= 1, recebido {anos}")
    if data_inicial > data_final:
        raise ValueError(f"data_inicial ({data_inicial}) é posterior a data_final ({data_final})")
    janelas = []
    inicio = data_inicial
    while inicio <= data_final:
        fim = min(_somar_anos(inicio, anos) - timedelta(days=1), data_final)
        janelas.append((inicio, fim))
        inicio = fim + timedelta(days=1)
    return janelas


def _ler_indicador(conn: psycopg.Connection, indicador: str) -> tuple[int, date]:
    """(serie_sgs, data_inicio_carga) de um indicador do BCB em ``silver.dim_indicador``."""
    linha = conn.execute(
        "SELECT fonte, serie_sgs, data_inicio_carga FROM silver.dim_indicador WHERE indicador = %s",
        (indicador,),
    ).fetchone()
    if linha is None:
        raise ValueError(f"Indicador inexistente em silver.dim_indicador: {indicador!r}")
    fonte, serie_sgs, data_inicio_carga = linha
    if fonte != FONTE or serie_sgs is None:
        raise ValueError(f"Indicador {indicador!r} não é do BCB (fonte={fonte!r})")
    return serie_sgs, data_inicio_carga


def ler_watermark(conn: psycopg.Connection, indicador: str) -> date | None:
    """Última data do indicador em ``silver.fato_indicador_macro``; ``None`` se a silver não tem nada."""
    return conn.execute(SQL_WATERMARK, (indicador,)).fetchone()[0]


def _inserir(
    conn: psycopg.Connection,
    execucao_id,
    *,
    endpoint: str,
    parametros: dict,
    resposta: http.RespostaJson,
    serie_codigo: int,
    data_inicial: date,
    data_final: date,
) -> int:
    """Grava uma resposta na bronze; devolve 1 se inseriu, 0 se já existia (mesmo hash)."""
    cursor = conn.execute(
        """
        INSERT INTO bronze.bcb_sgs
            (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash,
             serie_codigo, data_inicial, data_final)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT bcb_sgs_particao_hash_uk DO NOTHING
        """,
        (
            execucao_id,
            FONTE,
            endpoint,
            Jsonb(parametros),
            resposta.url,
            resposta.http_status,
            Jsonb(resposta.json),
            http.calcular_hash(resposta.corpo),
            serie_codigo,
            data_inicial,
            data_final,
        ),
    )
    return cursor.rowcount


def coletar_serie(
    conn: psycopg.Connection,
    execucao_id,
    indicador: str,
    data_inicial: date | None = None,
    data_final: date | None = None,
    *,
    sessao: requests.Session | None = None,
    incremental: bool = False,
) -> int:
    """Coleta um indicador do BCB (ex.: ``selic_meta``, ``dolar``) e grava na bronze.

    ``data_inicial`` padrão = ``data_inicio_carga`` do indicador; ``data_final`` padrão =
    hoje em UTC, como o ``current_date`` do banco (avaliado na chamada). Com
    ``incremental=True`` e sem ``data_inicial`` explícita, o início é ``max(data)`` da silver
    menos 10 dias (``DIAS_SOBREPOSICAO``); sem watermark, volta ao ``data_inicio_carga``.
    O intervalo vira janelas de até 5 anos, uma chamada cada. Devolve quantas linhas novas
    entraram (0 se todas as respostas já existiam).

    Erros: ``ValueError`` para indicador inexistente ou que não é do BCB; ``ErroColeta``
    (de ``http.py``) em falha HTTP. Sem commit/rollback aqui: se a 2ª janela falhar, a
    1ª já inserida continua na transação do chamador, que decide commitar ou desfazer.
    """
    serie_codigo, data_inicio_carga = _ler_indicador(conn, indicador)
    if data_inicial is None and incremental:
        marca = ler_watermark(conn, indicador)
        if marca is not None:
            data_inicial = max(marca - timedelta(days=DIAS_SOBREPOSICAO), data_inicio_carga)
    data_inicial = data_inicial or data_inicio_carga
    data_final = data_final or hoje_utc()
    endpoint = f"/dados/serie/bcdata.sgs.{serie_codigo}/dados"
    inseridas = 0
    for inicio, fim in gerar_janelas(data_inicial, data_final):
        parametros = {
            "formato": "json",
            "dataInicial": inicio.strftime(FORMATO_DATA),
            "dataFinal": fim.strftime(FORMATO_DATA),
        }
        resposta = http.obter_json(URL_BASE + endpoint, parametros, sessao=sessao)
        inseridas += _inserir(
            conn,
            execucao_id,
            endpoint=endpoint,
            parametros=parametros,
            resposta=resposta,
            serie_codigo=serie_codigo,
            data_inicial=inicio,
            data_final=fim,
        )
    logger.info(
        "BCB %s (SGS %s) %s a %s: %s linha(s) nova(s) na bronze",
        indicador, serie_codigo, data_inicial, data_final, inseridas,
    )
    return inseridas
