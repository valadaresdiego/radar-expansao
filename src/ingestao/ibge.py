"""Coletores do IBGE (spec.md §2.1, §2.2, §3.2, §6). Grava a resposta bruta na bronze.

Os coletores recebem ``conn`` e nunca fazem commit nem rollback: quem chama
(``src/pipeline.py``) controla a transação.
"""

import logging
import time
from dataclasses import dataclass, field, replace

import psycopg
import requests
from psycopg.types.json import Jsonb

from src import config
from src.ingestao import particionador
from src.ingestao.http import ErroColeta, calcular_hash, criar_sessao, obter_json
from src.ingestao.particionador import Particao

logger = logging.getLogger(__name__)

IBGE_URL_BASE = "https://servicodados.ibge.gov.br"
ENDPOINT_LOCALIDADES = "/api/v1/localidades/municipios"
PARAMETROS_LOCALIDADES = {"view": "nivelado"}
ENDPOINT_AGREGADOS = "/api/v3/agregados"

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


# --- Agregados v3: população, Censo, PIB e IPCA (spec.md §2.2, §6) ---------------

SQL_LER_INDICADOR = """
SELECT fonte, agregado, variavel, escopo, unidade, classificacao
FROM silver.dim_indicador
WHERE indicador = %s
"""

# Municípios por (UF, mesorregião) na resposta mais recente da Localidades. Lê a bronze,
# e não a silver, para a coleta não depender da transformação (issue #10).
SQL_LOCALIDADES_POR_UF = """
SELECT (m ->> 'UF-id')::smallint          AS uf_id,
       (m ->> 'mesorregiao-id')::integer  AS mesorregiao_id,
       count(*)                           AS municipios
FROM (
    SELECT payload FROM bronze.ibge_localidades ORDER BY coletado_em DESC, id DESC LIMIT 1
) AS ultima,
     jsonb_array_elements(ultima.payload) AS m
GROUP BY 1, 2
ORDER BY 1, 2
"""

SQL_ULTIMA_VARIAVEL = """
SELECT payload -> 0 ->> 'variavel', payload -> 0 ->> 'unidade'
FROM bronze.ibge_agregados
WHERE agregado = %s AND variavel = %s
ORDER BY coletado_em DESC, id DESC
LIMIT 1
"""

SQL_WATERMARK_MUNICIPAL = "SELECT max(ano)::text FROM silver.fato_indicador_municipal WHERE indicador = %s"
SQL_WATERMARK_MACRO = (
    "SELECT to_char(max(data), 'YYYYMM') FROM silver.fato_indicador_macro WHERE indicador = %s"
)

SQL_INSERIR_AGREGADO = """
INSERT INTO bronze.ibge_agregados
    (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash,
     agregado, variavel, localidades, uf_id, mesorregiao_id, periodos)
VALUES (%s, 'IBGE', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT ibge_agregados_particao_hash_uk DO NOTHING
"""


@dataclass(frozen=True)
class IndicadorIbge:
    """Códigos de um indicador do IBGE, lidos de ``silver.dim_indicador``."""

    indicador: str
    agregado: int
    variavel: int
    escopo: str
    unidade: str
    classificacao: str | None = None  # filtro classificacao= da API (ex.: 315[7169]); None = sem filtro


@dataclass(frozen=True)
class FalhaParticao:
    """Partição que falhou mesmo depois da bisseção e do fallback por mesorregião."""

    particao: Particao
    url: str
    status: int | None
    mensagem: str


@dataclass
class ResultadoColeta:
    """``chamadas`` conta só as chamadas de dados (sem ``/periodos`` e ``/metadados``)."""

    inseridas: int = 0
    chamadas: int = 0
    falhas: list[FalhaParticao] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


def ler_indicador_ibge(conn: psycopg.Connection, indicador: str) -> IndicadorIbge:
    """Agregado, variável, escopo, unidade e classificação do indicador. ``ValueError`` se não for do IBGE."""
    linha = conn.execute(SQL_LER_INDICADOR, (indicador,)).fetchone()
    if linha is None:
        raise ValueError(f"Indicador inexistente em silver.dim_indicador: {indicador!r}")
    fonte, agregado, variavel, escopo, unidade, classificacao = linha
    if fonte != "IBGE" or agregado is None or variavel is None:
        raise ValueError(f"Indicador {indicador!r} não é do IBGE Agregados (fonte={fonte!r})")
    return IndicadorIbge(indicador, agregado, variavel, escopo, unidade, classificacao)


def ler_localidades_por_uf(
    conn: psycopg.Connection,
) -> tuple[dict[int, int], dict[int, list[int]]]:
    """``(municipios_por_uf, mesorregioes_por_uf)`` da resposta mais recente da Localidades.

    ``ValueError`` se ``bronze.ibge_localidades`` estiver vazia: colete as localidades antes.
    Município sem mesorregião conta no total da UF, mas não gera mesorregião.
    """
    linhas = conn.execute(SQL_LOCALIDADES_POR_UF).fetchall()
    if not linhas:
        raise ValueError(
            "bronze.ibge_localidades sem municípios: rode coletar_localidades antes dos agregados."
        )
    municipios_por_uf: dict[int, int] = {}
    mesorregioes_por_uf: dict[int, list[int]] = {}
    for uf_id, mesorregiao_id, municipios in linhas:
        municipios_por_uf[uf_id] = municipios_por_uf.get(uf_id, 0) + municipios
        if mesorregiao_id is not None:
            mesorregioes_por_uf.setdefault(uf_id, []).append(mesorregiao_id)
    return municipios_por_uf, mesorregioes_por_uf


def montar_url(particao: Particao) -> tuple[str, dict[str, str], str]:
    """``(endpoint, parametros, url)`` da partição, no formato do spec.md §2.2.

    A query string é montada à mão para os colchetes saírem literais
    (``N1[all]&classificacao=315[7169]``). O filtro ``classificacao`` só entra quando a partição
    o traz (vem de ``silver.dim_indicador.classificacao``).
    """
    endpoint = (
        f"{ENDPOINT_AGREGADOS}/{particao.agregado}/periodos/{particao.periodos}"
        f"/variaveis/{particao.variavel}"
    )
    parametros = {"localidades": particao.localidades}
    if particao.classificacao:
        parametros["classificacao"] = particao.classificacao
    query = "&".join(f"{chave}={valor}" for chave, valor in parametros.items())
    return endpoint, parametros, f"{IBGE_URL_BASE}{endpoint}?{query}"


def listar_periodos(agregado: int, *, sessao: requests.Session | None = None) -> list[str]:
    """IDs dos períodos disponíveis (``GET /api/v3/agregados/{agregado}/periodos``), em ordem."""
    resposta = obter_json(f"{IBGE_URL_BASE}{ENDPOINT_AGREGADOS}/{agregado}/periodos", sessao=sessao)
    return [str(periodo["id"]) for periodo in resposta.json]


def ler_watermark(conn: psycopg.Connection, indicador: IndicadorIbge) -> str | None:
    """Último período do indicador na silver, no formato do ``/periodos`` (``2026`` ou ``202610``).

    Municipal: ``max(ano)`` de ``fato_indicador_municipal``; macro (IPCA): ``max(data)`` de
    ``fato_indicador_macro`` como ``AAAAMM``. ``None`` se a silver ainda não tem o indicador.
    """
    sql = SQL_WATERMARK_MUNICIPAL if indicador.escopo == particionador.ESCOPO_MUNICIPAL else SQL_WATERMARK_MACRO
    return conn.execute(sql, (indicador.indicador,)).fetchone()[0]


def selecionar_periodos_novos(disponiveis: list[str], watermark: str | None) -> list[str]:
    """Períodos a buscar: os posteriores ao ``watermark`` mais o próprio ``watermark`` (revisões).

    Sem watermark, todos. Sem nenhum período posterior, ``[]``: não há dado novo e o
    watermark sozinho não justifica chamada. A ordem de ``disponiveis`` é mantida.
    """
    if watermark is None:
        return list(disponiveis)
    if not any(int(p) > int(watermark) for p in disponiveis):
        return []
    return [p for p in disponiveis if int(p) >= int(watermark)]


def conferir_metadados(
    conn: psycopg.Connection,
    indicador: IndicadorIbge,
    *,
    sessao: requests.Session | None = None,
) -> list[str]:
    """Confere ``/metadados`` do agregado e devolve (e loga) avisos; nunca interrompe a carga.

    Avisa se a variável sumiu do agregado, se a unidade difere de ``dim_indicador.unidade``
    (sem diferenciar maiúsculas) ou se nome/unidade mudaram desde a última resposta na bronze
    (spec.md §6.3, §13.3). Campo vazio no payload da bronze não é comparado (issue #44).
    """
    url = f"{IBGE_URL_BASE}{ENDPOINT_AGREGADOS}/{indicador.agregado}/metadados"
    try:
        metadados = obter_json(url, sessao=sessao).json
    except ErroColeta as erro:
        avisos = [f"Metadados do agregado {indicador.agregado} indisponíveis: {erro}"]
    else:
        avisos = _comparar_metadados(conn, indicador, metadados)
    for aviso in avisos:
        logger.warning(aviso)
    return avisos


def _comparar_metadados(conn, indicador: IndicadorIbge, metadados: dict) -> list[str]:
    variaveis = {v.get("id"): v for v in metadados.get("variaveis", [])}
    variavel = variaveis.get(indicador.variavel)
    rotulo = f"{indicador.indicador} ({indicador.agregado}/{indicador.variavel})"
    if variavel is None:
        return [f"{rotulo}: variável não existe mais nos metadados do agregado"]
    avisos = []
    nome, unidade = variavel.get("nome"), variavel.get("unidade")
    if (unidade or "").casefold() != (indicador.unidade or "").casefold():
        avisos.append(
            f"{rotulo}: unidade na API ({unidade!r}) difere de dim_indicador ({indicador.unidade!r})"
        )
    anterior = conn.execute(SQL_ULTIMA_VARIAVEL, (indicador.agregado, indicador.variavel)).fetchone()
    if anterior is not None:
        # Campo vazio no payload de dados = não informado, não mudança. Ex.: a 7060 começa em
        # 2020-01, o acumulado em 12 meses de 2020 vem "..." e, com o recorte começando nesses
        # meses, a API devolve unidade "" (issue #44). Só compara o que veio preenchido.
        mudancas = [
            f"{campo} {antes!r} -> {agora!r}"
            for campo, antes, agora in (
                ("nome", anterior[0], nome),
                ("unidade", anterior[1], unidade),
            )
            if antes and antes != agora
        ]
        if mudancas:
            avisos.append(f"{rotulo}: mudou desde a última coleta: {'; '.join(mudancas)}")
    return avisos


def deve_dividir(erro: ErroColeta) -> bool:
    """500 (partição grande demais) ou timeout → dividir a partição (spec.md §6.3)."""
    return erro.status == 500 or isinstance(erro.__cause__, requests.Timeout)


class _ColetorAgregado:
    """Executa as partições em sequência, com pausa, bisseção e fallback por mesorregião."""

    def __init__(self, conn, execucao_id, sessao, pausa, mesorregioes_por_uf):
        self.conn = conn
        self.execucao_id = execucao_id
        self.sessao = sessao
        self.pausa = pausa
        self.mesorregioes_por_uf = mesorregioes_por_uf
        self.resultado = ResultadoColeta()
        self._primeira_chamada = True

    def esperar(self) -> None:
        """Pausa de ``IBGE_PAUSA_SEGUNDOS`` antes de toda chamada, menos a primeira."""
        if not self._primeira_chamada and self.pausa > 0:
            time.sleep(self.pausa)
        self._primeira_chamada = False

    def coletar(self, particao: Particao) -> None:
        endpoint, parametros, url = montar_url(particao)
        self.esperar()
        self.resultado.chamadas += 1
        try:
            resposta = obter_json(url, sessao=self.sessao)
        except ErroColeta as erro:
            self.dividir_ou_falhar(particao, url, erro)
            return
        cursor = self.conn.execute(
            SQL_INSERIR_AGREGADO,
            (
                self.execucao_id,
                endpoint,
                Jsonb(parametros),
                resposta.url,
                resposta.http_status,
                Jsonb(resposta.json),
                calcular_hash(resposta.corpo),
                particao.agregado,
                particao.variavel,
                particao.localidades,
                particao.uf_id,
                particao.mesorregiao_id,
                particao.periodos,
            ),
        )
        self.resultado.inseridas += cursor.rowcount

    def dividir_ou_falhar(self, particao: Particao, url: str, erro: ErroColeta) -> None:
        if deve_dividir(erro):
            metades = particionador.bissectar(particao.periodos.split("|"))
            if metades is not None:
                logger.warning("%s: %s; bissectando %s", particao.localidades, erro.status, particao.periodos)
                for metade in metades:
                    self.coletar(replace(particao, periodos="|".join(metade)))
                return
            mesorregioes = self.mesorregioes_por_uf.get(particao.uf_id, [])
            if particao.mesorregiao_id is None and particao.uf_id is not None and mesorregioes:
                logger.warning(
                    "%s período %s: %s; dividindo por %s mesorregião(ões)",
                    particao.localidades, particao.periodos, erro.status, len(mesorregioes),
                )
                for mesorregiao_id in mesorregioes:
                    self.coletar(
                        replace(
                            particao,
                            localidades=particionador.localidades_mesorregiao(mesorregiao_id),
                            mesorregiao_id=mesorregiao_id,
                        )
                    )
                return
        logger.error("Partição falhou: %s (status=%s): %s", url, erro.status, erro.mensagem)
        self.resultado.falhas.append(FalhaParticao(particao, url, erro.status, erro.mensagem))


def coletar_agregado(
    conn: psycopg.Connection,
    execucao_id,
    indicador: str,
    periodos: list[str] | None = None,
    *,
    sessao: requests.Session | None = None,
    pausa: float | None = None,
    incremental: bool = False,
) -> ResultadoColeta:
    """Coleta um indicador do IBGE Agregados (ex.: ``populacao_estimada``, ``ipca_mensal``).

    Agregado, variável e escopo vêm de ``silver.dim_indicador``. ``periodos=None`` é a carga
    completa: confere ``/metadados`` (só avisa) e busca todos os períodos de ``/periodos``.
    Municipal: uma partição por UF (contagem de municípios da Localidades mais recente na
    bronze); macro (IPCA): uma chamada ``N1[all]`` com a ``classificacao`` do indicador (ex.: ``315[7169]``,
    lida de ``dim_indicador``).

    500 ou timeout → bisseção dos períodos; período único → mesorregiões da UF. Partição que
    falha mesmo assim vai para ``resultado.falhas`` e as demais seguem (a execução fica
    ``parcial``, issue #12). ``ErroColeta`` em ``/periodos`` propaga. Sem commit/rollback.

    ``incremental=True`` (só vale com ``periodos=None``): compara ``/periodos`` com o watermark da
    silver (``ler_watermark``) e busca os períodos novos mais o último já carregado. Sem período
    novo, só ``/periodos`` é chamado (nem ``/metadados``, nem dados). Sem watermark = carga completa.
    """
    ind = ler_indicador_ibge(conn, indicador)
    if ind.escopo == particionador.ESCOPO_MUNICIPAL:
        municipios_por_uf, mesorregioes_por_uf = ler_localidades_por_uf(conn)
    else:
        municipios_por_uf, mesorregioes_por_uf = {}, {}
    coletor = _ColetorAgregado(
        conn,
        execucao_id,
        sessao or criar_sessao(),
        config.IBGE_PAUSA_SEGUNDOS if pausa is None else pausa,
        mesorregioes_por_uf,
    )
    if periodos is None:
        coletor.esperar()
        disponiveis = listar_periodos(ind.agregado, sessao=coletor.sessao)
        periodos = selecionar_periodos_novos(disponiveis, ler_watermark(conn, ind) if incremental else None)
        if not periodos:
            logger.info("IBGE %s (%s/%s): sem período novo, nenhuma chamada de dados",
                        indicador, ind.agregado, ind.variavel)
            return coletor.resultado
        coletor.esperar()
        coletor.resultado.avisos += conferir_metadados(conn, ind, sessao=coletor.sessao)
    for particao in particionador.planejar_particoes(
        ind.agregado, ind.variavel, municipios_por_uf, periodos,
        escopo=ind.escopo, classificacao=ind.classificacao,
    ):
        coletor.coletar(particao)
    resultado = coletor.resultado
    logger.info(
        "IBGE %s (%s/%s): %s chamada(s), %s linha(s) nova(s), %s falha(s)",
        indicador, ind.agregado, ind.variavel, resultado.chamadas, resultado.inseridas,
        len(resultado.falhas),
    )
    return resultado
