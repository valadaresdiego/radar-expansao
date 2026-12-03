"""Coletores do IBGE (spec.md §2.1, §3.2). Grava a resposta bruta na bronze.

Os coletores recebem ``conn`` e nunca fazem commit nem rollback: quem chama
(``src/pipeline.py``) controla a transação.
"""

import logging

import psycopg
import requests
from psycopg.types.json import Jsonb

from src.ingestao.http import calcular_hash, obter_json

logger = logging.getLogger(__name__)

IBGE_URL_BASE = "https://servicodados.ibge.gov.br"
ENDPOINT_LOCALIDADES = "/api/v1/localidades/municipios"
PARAMETROS_LOCALIDADES = {"view": "nivelado"}

SQL_INSERIR_LOCALIDADES = """
INSERT INTO bronze.ibge_localidades
    (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash)
VALUES (%s, 'IBGE', %s, %s, %s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT ibge_localidades_payload_hash_uk DO NOTHING
"""


def coletar_localidades(
    conn: psycopg.Connection,
    execucao_id,
    sessao: requests.Session | None = None,
) -> int:
    """Coleta o cadastro de municípios e grava em ``bronze.ibge_localidades``.

    Devolve o número de linhas inseridas: 1, ou 0 se a mesma resposta (mesmo
    ``payload_hash``) já estava na bronze. ``ErroColeta`` propaga e nada é gravado.
    """
    resposta = obter_json(
        IBGE_URL_BASE + ENDPOINT_LOCALIDADES,
        params=PARAMETROS_LOCALIDADES,
        sessao=sessao,
    )
    payload_hash = calcular_hash(resposta.corpo)
    cursor = conn.execute(
        SQL_INSERIR_LOCALIDADES,
        (
            execucao_id,
            ENDPOINT_LOCALIDADES,
            Jsonb(PARAMETROS_LOCALIDADES),
            resposta.url,
            resposta.http_status,
            Jsonb(resposta.json),
            payload_hash,
        ),
    )
    inseridas = cursor.rowcount
    logger.info(
        "Localidades: %s linha(s) inserida(s) (hash %s)", inseridas, payload_hash[:12]
    )
    return inseridas
