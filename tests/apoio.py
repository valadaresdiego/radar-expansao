"""Helpers de teste compartilhados (issue #53): gravação de bronze/silver e dados sintéticos.

Sem fixtures: quem precisa de fixture usa ``tests/conftest.py``.
"""

import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import psycopg
import pytest
from pandas.io.formats.style import Styler
from psycopg.types.json import Jsonb
from streamlit import dataframe_util
from streamlit.elements.lib.pandas_styler_utils import marshall_styler

from src.ingestao import ibge, particionador
from src.ingestao.http import calcular_hash
from src.ingestao.particionador import Particao
from src.transformacao import runner

BOA_ESPERANCA = "5101837"
ABADIA = "3100104"  # Abadia dos Dourados - MG, primeiro município das fixtures de MG
# uf_id -> (sigla, nome, regiao_id, regiao_sigla, regiao_nome)
UFS_IBGE = {
    31: ("MG", "Minas Gerais", 3, "SE", "Sudeste"),
    51: ("MT", "Mato Grosso", 5, "CO", "Centro-Oeste"),
}
PASTA_FIXTURES = Path(__file__).resolve().parent / "fixtures"
ARQUIVO_CALENDARIO = runner.PASTA_SQL / "10_silver" / "01_dim_calendario.sql"


# Teto de cada comando nos testes (issue #106): um plano ruim vira falha rápida (QueryCanceled), não uma
# suíte parada por 40 minutos. O comando mais lento da suíte leva ~1 s.
TEMPO_MAXIMO_COMANDO = "60s"


def conectar_teste(url: str) -> psycopg.Connection:
    """Conexão no banco de teste com ``statement_timeout`` (``TEMPO_MAXIMO_COMANDO``)."""
    return psycopg.connect(url, connect_timeout=5, options=f"-c statement_timeout={TEMPO_MAXIMO_COMANDO}")


class PilhaDeCenarios:
    """Cenários de um módulo de teste numa conexão só, cada um num savepoint sobre o anterior (issue #60).

    O cenário fica montado de um teste para o outro. ``preparar`` só mexe no que muda: mantém o começo
    da pilha que o teste também pede, desfaz o resto e monta o que falta. Por isso a ordem dos testes
    não importa, e quem precisa do banco vazio usa a mesma conexão (uma segunda esperaria as travas
    da transação do módulo).
    """

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn
        self._pilha: list[tuple[str, ExitStack, object]] = []

    def preparar(self, montadores: dict[str, Callable], pedidos: Iterable[str]) -> None:
        """Deixa montados, na ordem de ``montadores``, só os cenários que estão em ``pedidos``."""
        nomes = [nome for nome in montadores if nome in pedidos]
        atuais = [nome for nome, _, _ in self._pilha]
        iguais = 0
        while iguais < min(len(nomes), len(atuais)) and nomes[iguais] == atuais[iguais]:
            iguais += 1
        self.desfazer(ate=iguais)
        for nome in nomes[iguais:]:
            with ExitStack() as savepoint:  # se o montador falhar, o savepoint é desfeito aqui
                savepoint.enter_context(self.conn.transaction(force_rollback=True))
                valor = montadores[nome](self.conn)
                self._pilha.append((nome, savepoint.pop_all(), valor))

    def desfazer(self, ate: int = 0) -> None:
        while len(self._pilha) > ate:
            _, savepoint, _ = self._pilha.pop()
            savepoint.close()

    def valor(self, nome: str):
        """O que o montador do cenário devolveu."""
        return next(v for n, _, v in self._pilha if n == nome)

    @contextmanager
    def isolar(self, montadores: dict[str, Callable], pedidos: Iterable[str]) -> Iterator[psycopg.Connection]:
        """Cenários prontos mais um savepoint só do teste, desfeito no fim."""
        self.preparar(montadores, pedidos)
        with self.conn.transaction(force_rollback=True):
            yield self.conn


# "Hoje" dos testes de SQL: vai como ``radar.data_referencia`` (spec.md §4). Nenhum teste lê o relógio.
DATA_REFERENCIA = date(2026, 12, 3)


def ler_fixture(nome: str):
    """Lê ``tests/fixtures/<nome>.json``."""
    caminho = PASTA_FIXTURES / f"{nome}.json"
    if not caminho.is_file():
        raise FileNotFoundError(f"Fixture não encontrada: {caminho}")
    return json.loads(caminho.read_text(encoding="utf-8"))


def nova_execucao(conn):
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'ibge', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


def series(payload) -> list[dict]:
    return [s for v in payload for r in v["resultados"] for s in r["series"]]


def montar_localidades_de(*payloads, excluir=()) -> list[dict]:
    """Resposta ``view=nivelado`` da Localidades com os municípios das ``series`` dos payloads."""
    municipios = {}
    for payload in payloads:
        for s in series(payload):
            municipio_id = s["localidade"]["id"]
            if municipio_id in excluir:
                continue
            uf_id = int(municipio_id[:2])
            sigla, nome_uf, regiao_id, regiao_sigla, regiao_nome = UFS_IBGE[uf_id]
            municipios[municipio_id] = {
                "municipio-id": int(municipio_id),
                "municipio-nome": s["localidade"]["nome"],
                "mesorregiao-id": None,
                "UF-id": uf_id,
                "UF-sigla": sigla,
                "UF-nome": nome_uf,
                "regiao-id": regiao_id,
                "regiao-sigla": regiao_sigla,
                "regiao-nome": regiao_nome,
            }
    return list(municipios.values())


CODIGOS_UF = (*range(11, 18), *range(21, 30), 31, 32, 33, 35, *range(41, 44), *range(50, 54))
SIGLAS_REGIAO = {1: "N", 2: "NE", 3: "SE", 4: "S", 5: "CO"}


def completar_ufs(localidades: list[dict]) -> list[dict]:
    """Uma cidade fictícia em cada UF que falta: 27 UFs e 5 regiões, como as checagens bloqueantes exigem."""
    presentes = {m["UF-id"] for m in localidades}
    ficticias = [
        {
            **localidades[0],
            "municipio-id": uf * 100000 + 1, "municipio-nome": f"Cidade {uf}",
            "UF-id": uf, "UF-sigla": str(uf), "UF-nome": f"Estado {uf}",
            "regiao-id": uf // 10, "regiao-sigla": SIGLAS_REGIAO[uf // 10], "regiao-nome": f"Região {uf // 10}",
        }
        for uf in CODIGOS_UF
        if uf not in presentes
    ]  # fmt: skip
    return localidades + ficticias


def gravar_localidades_de(conn, *payloads, excluir=()) -> None:
    """Grava na bronze a resposta de ``montar_localidades_de``, como o coletor grava."""
    gravar_localidades(conn, montar_localidades_de(*payloads, excluir=excluir))


def gravar_localidades(conn, payload: list[dict]) -> None:
    conn.execute(
        ibge.SQL_INSERIR_LOCALIDADES,
        (
            nova_execucao(conn),
            ibge.ENDPOINT_LOCALIDADES,
            Jsonb(ibge.PARAMETROS_LOCALIDADES),
            ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES + "?view=nivelado",
            200,
            Jsonb(payload),
            calcular_hash(json.dumps(payload, ensure_ascii=False).encode()),
        ),
    )


def gravar_agregado(conn, payload, agregado, variavel, uf_id=None, periodos=None, localidades=None):
    """Grava ``payload`` na bronze como a resposta de uma partição, como o coletor grava.

    Sem ``periodos``, usa os períodos do payload; sem ``localidades``, a UF (``N6[N3[uf]]``).
    """
    if periodos is None:
        periodos = "|".join(sorted({p for s in series(payload) for p in s["serie"]}))
    if localidades is None:
        localidades = particionador.localidades_uf(uf_id)
    particao = Particao(agregado, variavel, localidades, uf_id, periodos)
    endpoint, parametros, url = ibge.montar_url(particao)
    conn.execute(
        ibge.SQL_INSERIR_AGREGADO,
        (
            nova_execucao(conn),
            endpoint,
            Jsonb(parametros),
            url,
            200,
            Jsonb(payload),
            calcular_hash(json.dumps(payload, ensure_ascii=False).encode()),
            agregado,
            variavel,
            localidades,
            uf_id,
            None,
            periodos,
        ),
    )


# --- bronze do BCB e do IPCA ---

def gravar_bcb(conn, payload, serie, data_inicial=date(2026, 9, 3), data_final=date(2026, 12, 3)):
    """Grava ``payload`` em bronze.bcb_sgs com as colunas do coletor (src/ingestao/bcb.py)."""
    corpo = json.dumps(payload, ensure_ascii=False).encode()
    conn.execute(
        """
        INSERT INTO bronze.bcb_sgs
            (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash,
             serie_codigo, data_inicial, data_final)
        VALUES (%s, 'BCB', %s, %s, %s, 200, %s, %s, %s, %s, %s)
        """,
        (
            nova_execucao(conn),
            f"/dados/serie/bcb.sgs.{serie}/dados",
            Jsonb({"formato": "json"}),
            f"https://api.bcb.gov.br/dados/serie/bcb.sgs.{serie}/dados?formato=json",
            Jsonb(payload),
            calcular_hash(corpo),
            serie,
            data_inicial,
            data_final,
        ),
    )


def gravar_ipca(conn, payload, variavel):
    gravar_agregado(conn, payload, 7060, variavel, localidades=particionador.LOCALIDADES_BRASIL)


# --- silver sintética (5 municípios, 2 UFs; valores conferidos em test_gold_indicadores) ---

A, B, C, SEM_DADOS, E = "3100001", "3100002", "3100003", "5101837", "5100002"

REGIOES_SINTETICAS = [(3, "SE", "Sudeste"), (5, "CO", "Centro-Oeste")]
UFS_SINTETICAS = [(31, "MG", "Minas Gerais", 3), (51, "MT", "Mato Grosso", 5)]
MUNICIPIOS = [
    (A, "Alfa", 31),
    (B, "Beta", 31),
    (C, "Gama", 31),
    (SEM_DADOS, "Boa Esperança do Norte", 51),
    (E, "Épsilon", 51),
]
# (municipio_id, ano, indicador, valor); None = a fonte trouxe "..."
FATOS = [
    (A, 2022, "populacao_censo", 100000), (A, 2020, "populacao_estimada", 95000),
    (A, 2024, "populacao_estimada", 102010), (A, 2025, "populacao_estimada", 103030),
    (A, 2026, "populacao_estimada", 104060), (A, 2020, "pib", 1425000), (A, 2023, "pib", 2020000),
    (B, 2022, "populacao_censo", 50000), (B, 2020, "populacao_estimada", 50000),
    (B, 2024, "populacao_estimada", 50000), (B, 2026, "populacao_estimada", 50000),
    (B, 2020, "pib", 400000), (B, 2023, "pib", 500000),
    (C, 2022, "populacao_censo", 20000), (C, 2020, "populacao_estimada", 21000),
    (C, 2024, "populacao_estimada", 18000), (C, 2026, "populacao_estimada", 17000),
    (C, 2020, "pib", 420000), (C, 2023, "pib", 600000),
    (SEM_DADOS, 2024, "populacao_estimada", None), (SEM_DADOS, 2025, "populacao_estimada", 5000),
    (SEM_DADOS, 2026, "populacao_estimada", 5200),
    (E, 2022, "populacao_censo", 30000), (E, 2020, "populacao_estimada", 29000),
    (E, 2024, "populacao_estimada", 30000), (E, 2026, "populacao_estimada", 31000),
    (E, 2020, "pib", 290000), (E, 2023, "pib", 300000),
]


def meses(ano_inicio: int, ano_fim: int) -> list[date]:
    return [date(a, m, 1) for a in range(ano_inicio, ano_fim + 1) for m in range(1, 13)]


# 2020-01 a 2023-12, tudo 0% menos jul/2020 e jul/2023 (10%); 2024 parcial (3 meses), fora da janela.
IPCA = {d: Decimal(10) if (d.month == 7 and d.year in (2020, 2023)) else Decimal(0) for d in meses(2020, 2023)}
IPCA |= {date(2024, m, 1): Decimal(1) for m in (1, 2, 3)}


def gravar_fatos(conn, fatos) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
            " VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (municipio_id, ano, indicador) DO UPDATE SET valor = EXCLUDED.valor",
            fatos,
        )


def gravar_ipca_silver(conn, valores: dict) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES ('ipca_mensal', %s, %s)"
            " ON CONFLICT (indicador, data) DO UPDATE SET valor = EXCLUDED.valor",
            list(valores.items()),
        )


def carregar_silver_sintetica(conn):
    """Calendário, dimensões, fatos e IPCA sintéticos na silver vazia; devolve a própria ``conn``."""
    if conn.execute("SELECT count(*) FROM silver.dim_municipio").fetchone()[0]:
        pytest.skip("silver.dim_municipio do banco de teste não está vazia")
    conn.execute(ARQUIVO_CALENDARIO.read_text(encoding="utf-8"))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO silver.dim_regiao VALUES (%s, %s, %s)", REGIOES_SINTETICAS)
        cur.executemany("INSERT INTO silver.dim_uf VALUES (%s, %s, %s, %s)", UFS_SINTETICAS)
        cur.executemany("INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES (%s, %s, %s)", MUNICIPIOS)
    gravar_fatos(conn, FATOS)
    gravar_ipca_silver(conn, IPCA)
    return conn


# --- cenários reais (bronze das fixtures + 10_silver) ---


def carregar_silver_ibge(conn, pop_mg, pop_mt, censo_mg, pib_mg):
    """Bronze com as quatro fixtures do IBGE e ``10_silver/`` executada; devolve o ``execucao_id``."""
    gravar_localidades_de(conn, pop_mg, pop_mt)
    gravar_agregado(conn, pop_mg, 6579, 9324, uf_id=31)
    gravar_agregado(conn, pop_mt, 6579, 9324, uf_id=51, localidades=f"N6[{BOA_ESPERANCA}]")
    gravar_agregado(conn, censo_mg, 4709, 93, uf_id=31)
    gravar_agregado(conn, pib_mg, 5938, 37, uf_id=31)
    execucao_id = nova_execucao(conn)
    runner.executar_pasta(
        conn, "10_silver", {"execucao_id": execucao_id, "data_referencia": DATA_REFERENCIA}
    )
    return execucao_id


def carregar_macro(conn, ler=ler_fixture):
    """Bronze com IPCA 63 e 2265 e BCB 432 e 10813; ``10_silver/`` executada. Devolve ``(execucao_id, dados)``."""
    dados = {
        "ipca63": ler("ibge_7060_br"),
        "ipca2265": ler("ibge_7060_2265_br"),
        "selic": ler("bcb_432"),
        "dolar": ler("bcb_10813"),
    }
    gravar_ipca(conn, dados["ipca63"], 63)
    gravar_ipca(conn, dados["ipca2265"], 2265)
    gravar_bcb(conn, dados["selic"], 432)
    gravar_bcb(conn, dados["dolar"], 10813)
    execucao_id = nova_execucao(conn)
    runner.executar_pasta(
        conn, "10_silver", {"execucao_id": execucao_id, "data_referencia": DATA_REFERENCIA}
    )
    return execucao_id, dados


# --- app: tabelas do st.dataframe (issue #80) ---


def texto_exibido(tabela) -> pd.DataFrame:
    """O texto que o ``st.dataframe`` mostra em cada célula, de um ``Styler`` ou de um elemento do ``AppTest``.

    O ``.value`` do ``AppTest`` traz o dado (o que a ordenação usa); a tela mostra o texto do ``Styler``.
    """
    if isinstance(tabela, Styler):
        proto = SimpleNamespace(styler=SimpleNamespace())  # o bastante para o marshall_styler escrever
        marshall_styler(proto, tabela, "teste")
    else:
        proto = getattr(tabela.proto, "arrow_data", tabela.proto)  # aninhado nas versões novas do Streamlit
    return dataframe_util.convert_arrow_bytes_to_pandas_df(proto.styler.display_values)
