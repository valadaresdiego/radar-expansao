"""Cliente HTTP único do projeto (AGENTS.md regra 6; spec.md §6.3).

Toda chamada às APIs passa por ``obter_json``: sessão com retry, timeout e
exceção própria (``ErroColeta``) para o chamador registrar em ``ops`` e seguir.

Retry (``urllib3.Retry``): 3 tentativas, só ``GET``, só 429/502/503/504 e os erros
de CDN 520/522/524. O HTTP 500 **não** é repetido: no IBGE ele sinaliza partição grande demais e é
determinístico; quem chama bissecta a partição (spec.md §6.1).

Backoff: o urllib3 2.x dorme ``backoff_factor * 2**(n-1)`` e não dorme antes da
primeira repetição. Com ``backoff_factor=1`` as esperas são 0, 2 e 4 s.

``postar_json`` (spec.md §6.3, §11.1) é o ``POST`` das APIs de IA: sessão própria
(``criar_sessao_api``) que repete também 500 e 529 (sobrecarga), porque lá o 500 é transitório.
O cabeçalho ``Retry-After`` é respeitado pelo urllib3 em 429 e 503. ``criar_sessao_api(repetir_429=False)``
deixa o 429 para o chamador (o resumo por IA, spec.md §11.1, distingue limite por minuto de cota
diária e controla a espera); ``ErroColeta.retry_after`` leva o ``Retry-After`` (segundos) do erro.
Os cabeçalhos (com a chave da API) nunca entram em log, em ``ErroColeta`` nem em mensagem de erro.
"""

import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src import config

logger = logging.getLogger(__name__)

TENTATIVAS = 3
BACKOFF_FATOR = 1.0
STATUS_REPETIVEIS = (429, 502, 503, 504, 520, 522, 524)  # 52x: a CDN do IBGE não alcançou a origem (issue #180)
STATUS_REPETIVEIS_API = (429, 500, 502, 503, 504, 529)
TAMANHO_MAX_MENSAGEM = 300


class ErroColeta(Exception):
    """Falha ao coletar uma URL. ``status`` é ``None`` em timeout e erro de conexão."""

    def __init__(self, url: str, status: int | None, mensagem: str, retry_after: float | None = None):
        self.url = url
        self.status = status
        self.mensagem = mensagem
        self.retry_after = retry_after  # segundos do cabeçalho Retry-After, se veio e é numérico
        super().__init__(f"{url} (status={status}): {mensagem}")


@dataclass(frozen=True)
class RespostaJson:
    url: str
    http_status: int
    json: Any
    corpo: bytes
    duracao_segundos: float


def calcular_hash(corpo: bytes) -> str:
    """SHA-256 em hexadecimal (``payload_hash`` da bronze)."""
    return hashlib.sha256(corpo).hexdigest()


def criar_sessao(backoff_fator: float = BACKOFF_FATOR) -> requests.Session:
    """Sessão com retry. Nos testes, ``backoff_fator=0`` zera a espera."""
    retry = Retry(
        total=TENTATIVAS,
        backoff_factor=backoff_fator,
        status_forcelist=STATUS_REPETIVEIS,
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    sessao = requests.Session()
    adaptador = HTTPAdapter(max_retries=retry)
    sessao.mount("https://", adaptador)
    sessao.mount("http://", adaptador)
    return sessao


def criar_sessao_api(backoff_fator: float = BACKOFF_FATOR, *, repetir_429: bool = True) -> requests.Session:
    """Sessão para ``POST`` em APIs de IA: repete 429/500/502/503/504/529 (mesmo backoff).

    ``repetir_429=False`` tira o 429 da lista e desliga o respeito ao ``Retry-After`` do urllib3 (que
    repetiria o 429 por conta própria, até o fim da espera): o chamador decide (``ErroColeta.retry_after``).
    """
    retry = Retry(
        total=TENTATIVAS,
        backoff_factor=backoff_fator,
        status_forcelist=STATUS_REPETIVEIS_API if repetir_429 else tuple(s for s in STATUS_REPETIVEIS_API if s != 429),
        allowed_methods=frozenset({"POST"}),
        raise_on_status=False,
        # O urllib3 repete 429/503/413 com Retry-After mesmo fora da status_forcelist: com
        # repetir_429=False ele precisa ser ignorado, senão o 429 dormiria o tempo todo aqui dentro.
        respect_retry_after_header=repetir_429,
    )
    sessao = requests.Session()
    sessao.mount("https://", HTTPAdapter(max_retries=retry))
    sessao.mount("http://", HTTPAdapter(max_retries=retry))
    return sessao


def extrair_retry_after(resposta: requests.Response) -> float | None:
    """``Retry-After`` em segundos (numérico), ou ``None``."""
    try:
        valor = float(resposta.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return valor if valor >= 0 else None


def extrair_mensagem(resposta: requests.Response) -> str:
    """Mensagem de erro da API (corpo da resposta), truncada; cai no motivo HTTP."""
    texto = (resposta.text or "").strip()
    if not texto:
        texto = resposta.reason or "sem mensagem"
    return texto[:TAMANHO_MAX_MENSAGEM]


def obter_json(
    url: str,
    params: dict[str, Any] | None = None,
    *,
    sessao: requests.Session | None = None,
    timeout: float | None = None,
) -> RespostaJson:
    """GET que devolve o JSON; qualquer falha vira ``ErroColeta``."""
    return _requisitar_json("GET", url, params=params, sessao=sessao or criar_sessao(), timeout=timeout)


def postar_json(
    url: str,
    corpo: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    sessao: requests.Session | None = None,
    timeout: float | None = None,
) -> RespostaJson:
    """POST com corpo JSON que devolve o JSON; qualquer falha vira ``ErroColeta``.

    ``headers`` pode levar a chave da API: ela só viaja na requisição e nunca é gravada em log
    nem em exceção.
    """
    return _requisitar_json(
        "POST", url, corpo=corpo, headers=headers, sessao=sessao or criar_sessao_api(), timeout=timeout
    )


def _requisitar_json(
    metodo: str,
    url: str,
    *,
    sessao: requests.Session,
    timeout: float | None,
    params: dict[str, Any] | None = None,
    corpo: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> RespostaJson:
    timeout = config.HTTP_TIMEOUT if timeout is None else timeout
    inicio = time.monotonic()
    try:
        resposta = sessao.request(metodo, url, params=params, json=corpo, headers=headers, timeout=timeout)
        resposta.raise_for_status()
        dados = resposta.json()
    except requests.HTTPError as erro:
        r = erro.response
        status = r.status_code if r is not None else None
        mensagem = extrair_mensagem(r) if r is not None else str(erro)
        raise ErroColeta(
            url, status, mensagem, retry_after=extrair_retry_after(r) if r is not None else None
        ) from erro
    except requests.Timeout as erro:
        raise ErroColeta(url, None, f"Timeout após {timeout} s") from erro
    except requests.ConnectionError as erro:
        raise ErroColeta(url, None, f"Falha de conexão: {type(erro).__name__}") from erro
    except requests.RequestException as erro:  # inclui JSON inválido e RetryError
        status = resposta.status_code if "resposta" in locals() else None
        raise ErroColeta(url, status, f"{type(erro).__name__}: {erro}"[:TAMANHO_MAX_MENSAGEM]) from erro
    duracao = time.monotonic() - inicio
    logger.info("%s %s -> %s em %.2f s", metodo, resposta.url, resposta.status_code, duracao)
    return RespostaJson(
        url=resposta.url,
        http_status=resposta.status_code,
        json=dados,
        corpo=resposta.content,
        duracao_segundos=duracao,
    )
