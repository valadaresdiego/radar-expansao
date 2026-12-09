"""Coletor da malha municipal do IBGE (API de Malhas v3) → ``bronze.ibge_malhas`` (spec.md §2.4, §3.2, §7).

Uma chamada por UF devolve um GeoJSON (``FeatureCollection``) com um polígono por município. A
resposta é gravada inteira, sem transformar. A malha muda raramente, então a coleta é:

- ``completa`` (``--full``): as 27 UFs, e o hash descarta as que não mudaram;
- ``incremental``: só as UFs que ainda não têm nenhuma resposta na bronze.

Os UFs vêm da resposta mais recente de ``bronze.ibge_localidades`` (a coleta não depende da silver).
Toda chamada passa por ``http.obter_json`` (AGENTS.md regra 6). Os coletores recebem ``conn`` e nunca
fazem commit nem rollback: quem chama (``src/pipeline.py``) controla a transação.
"""

import logging
import time
from dataclasses import dataclass, field

import psycopg
import requests
from psycopg.types.json import Jsonb

from src.ingestao.http import ErroColeta, calcular_hash, obter_json

logger = logging.getLogger(__name__)

IBGE_URL_BASE = "https://servicodados.ibge.gov.br"
ENDPOINT_MALHAS = "/api/v3/malhas/estados"
# Geometria simplificada (qualidade mínima) por causa do limite de 500 MB do Supabase free (§13.3).
QUALIDADE_MALHA = "minima"
INTRARREGIAO_MALHA = "municipio"
FORMATO_MALHA = "application/vnd.geo+json"

SQL_UFS = """
SELECT DISTINCT (m ->> 'UF-id')::smallint AS uf_id
FROM (
    SELECT payload FROM bronze.ibge_localidades ORDER BY coletado_em DESC, id DESC LIMIT 1
) AS ultima,
     jsonb_array_elements(ultima.payload) AS m
ORDER BY 1
"""

SQL_UFS_COM_MALHA = """
SELECT DISTINCT uf_id FROM bronze.ibge_malhas WHERE qualidade = %s AND intrarregiao = %s
"""

SQL_INSERIR_MALHA = """
INSERT INTO bronze.ibge_malhas
    (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash,
     uf_id, qualidade, intrarregiao)
VALUES (%s, 'IBGE', %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT ibge_malhas_particao_hash_uk DO NOTHING
"""


@dataclass(frozen=True)
class FalhaMalha:
    uf_id: int
    url: str
    status: int | None
    mensagem: str


@dataclass
class ResultadoMalha:
    """``chamadas`` conta as UFs consultadas; ``ufs`` é a lista planejada (para o ``detalhe`` da etapa)."""

    inseridas: int = 0
    chamadas: int = 0
    ufs: list[int] = field(default_factory=list)
    falhas: list[FalhaMalha] = field(default_factory=list)


def montar_parametros() -> dict[str, str]:
    return {
        "formato": FORMATO_MALHA,
        "qualidade": QUALIDADE_MALHA,
        "intrarregiao": INTRARREGIAO_MALHA,
    }


def montar_endpoint(uf_id: int) -> str:
    return f"{ENDPOINT_MALHAS}/{int(uf_id)}"


def listar_ufs(conn: psycopg.Connection) -> list[int]:
    """UFs da resposta mais recente da Localidades na bronze (vazio se ainda não há)."""
    return [int(linha[0]) for linha in conn.execute(SQL_UFS).fetchall()]


def listar_ufs_pendentes(conn: psycopg.Connection) -> list[int]:
    """UFs da Localidades que ainda não têm nenhuma malha (desta qualidade) na bronze."""
    com_malha = {
        int(linha[0])
        for linha in conn.execute(SQL_UFS_COM_MALHA, (QUALIDADE_MALHA, INTRARREGIAO_MALHA)).fetchall()
    }
    return [uf for uf in listar_ufs(conn) if uf not in com_malha]


def coletar_malha_uf(
    conn: psycopg.Connection, execucao_id, uf_id: int, sessao: requests.Session | None = None
) -> int:
    """Uma UF → ``bronze.ibge_malhas``. Devolve 1 linha nova ou 0 (mesmo hash). ``ErroColeta`` propaga."""
    parametros = montar_parametros()
    endpoint = montar_endpoint(uf_id)
    resposta = obter_json(IBGE_URL_BASE + endpoint, params=parametros, sessao=sessao)
    payload_hash = calcular_hash(resposta.corpo)
    cursor = conn.execute(
        SQL_INSERIR_MALHA,
        (
            execucao_id,
            endpoint,
            Jsonb(parametros),
            resposta.url,
            resposta.http_status,
            Jsonb(resposta.json),
            payload_hash,
            int(uf_id),
            QUALIDADE_MALHA,
            INTRARREGIAO_MALHA,
        ),
    )
    logger.info("Malha UF %s: %s linha(s) inserida(s) (hash %s)", uf_id, cursor.rowcount, payload_hash[:12])
    return cursor.rowcount


def coletar_malhas(
    conn: psycopg.Connection,
    execucao_id,
    sessao: requests.Session | None = None,
    pausa: float = 0.0,
    incremental: bool = True,
) -> ResultadoMalha:
    """Coleta a malha das UFs (todas no ``--full``; só as sem malha no incremental).

    Erro de uma UF (``ErroColeta``) é guardado em ``falhas`` e a coleta segue com as demais.
    """
    ufs = listar_ufs_pendentes(conn) if incremental else listar_ufs(conn)
    resultado = ResultadoMalha(ufs=ufs)
    for indice, uf_id in enumerate(ufs):
        if indice and pausa > 0:
            time.sleep(pausa)
        resultado.chamadas += 1
        try:
            with conn.transaction():
                resultado.inseridas += coletar_malha_uf(conn, execucao_id, uf_id, sessao=sessao)
        except ErroColeta as erro:
            resultado.falhas.append(FalhaMalha(uf_id, erro.url, erro.status, erro.mensagem))
    return resultado
