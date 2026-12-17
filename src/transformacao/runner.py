"""Executa os scripts SQL de uma pasta de ``src/transformacao/sql/`` em ordem (spec.md §1.1, §4).

Toda transformação do projeto é SQL dentro do banco (ELT). Este módulo só lê os
``.sql`` de uma pasta, roda cada um em ordem alfabética e para no primeiro erro.

Transação: a pasta inteira roda dentro de ``conn.transaction()``. Ou todos os
arquivos entram, ou nenhum. Se quem chama já abriu uma transação, a pasta vira
um savepoint dentro dela; é assim que a gold e as checagens bloqueantes ficam
numa transação só (spec.md §1.3, §11).

Etapas (issue #152): cada comando de ``10_silver/`` e ``20_gold/`` que carrega uma tabela termina com um
``SELECT`` das próprias métricas (``COLUNAS_ETAPA``). Com o parâmetro ``execucao_id``, ``executar_pasta`` grava
cada uma em ``ops.execucao_etapa``, na mesma transação: se a pasta é desfeita, as etapas dela também são.

Checagens da gold: ``coletar_checagens`` roda os ``90_qualidade/gold_*.sql``, que são
``SELECT`` sem efeito colateral, e devolve as linhas. Quem chama decide entre COMMIT
e ROLLBACK e grava o resultado em ``ops`` fora da transação.

Parâmetros: cada item de ``params`` vira ``set_config('radar.<chave>', valor, true)``
antes do primeiro arquivo, válido até o fim da transação. No SQL, leia com
``current_setting('radar.<chave>', true)``. Exemplo: ``radar.execucao_id``.

Uso::

    python -m src.transformacao.runner --ddl
    python -m src.transformacao.runner --pasta 10_silver --param execucao_id=<uuid>
"""

import argparse
import logging
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg

from src import config, db

log = logging.getLogger(__name__)

PASTA_SQL = Path(__file__).resolve().parent / "sql"
PASTA_DDL = "00_ddl"
PREFIXO_PARAMETRO = "radar"

_NOME_PARAMETRO = re.compile(r"^[a-z_][a-z0-9_]*$")


class ErroExecucaoSql(RuntimeError):
    """Um arquivo SQL falhou. ``arquivo`` diz qual; a causa original fica em ``__cause__``."""

    def __init__(self, arquivo: str, mensagem: str):
        super().__init__(f"{arquivo}: {mensagem}")
        self.arquivo = arquivo


@dataclass(frozen=True)
class ResultadoArquivo:
    arquivo: str
    duracao_ms: int


# Pastas cujos .sql devolvem métricas de etapa → camada em ops.execucao_etapa.
CAMADAS = {"10_silver": "silver", "20_gold": "gold"}
COLUNA_TABELA = "tabela"  # a primeira coluna do SELECT de métricas: é ela que o identifica
COLUNAS_ETAPA = frozenset({"linhas_inseridas", "linhas_atualizadas", "linhas_descartadas", "nulos", "detalhe"})

COLUNAS_CHECAGEM = ("checagem", "bloqueante", "passou", "detalhe")


@dataclass(frozen=True)
class ResultadoChecagem:
    """Uma linha devolvida por um arquivo de checagem (contrato da gold, spec.md §11)."""

    checagem: str
    bloqueante: bool
    passou: bool
    detalhe: str | None
    arquivo: str


def resolver_pasta(pasta: str | Path) -> Path:
    """Aceita o nome de uma pasta de ``sql/`` (``"10_silver"``) ou um caminho."""
    caminho = Path(pasta)
    if not caminho.is_absolute() and not caminho.exists():
        caminho = PASTA_SQL / caminho
    if not caminho.is_dir():
        raise FileNotFoundError(f"Pasta de SQL não encontrada: {caminho}")
    return caminho


def listar_arquivos(pasta: str | Path, prefixo: str = "") -> list[Path]:
    """Arquivos ``.sql`` da pasta (sem subpastas) cujo nome começa com ``prefixo``, em ordem alfabética.

    ``prefixo`` separa as checagens de ``90_qualidade/`` por camada (``silver_``, ``gold_``).
    """
    arquivos = resolver_pasta(pasta).glob(f"{prefixo}*.sql")
    return sorted(arquivos, key=lambda p: p.name)


def aplicar_parametros(conn: psycopg.Connection, params: dict[str, object]) -> None:
    """``set_config('radar.<chave>', valor, true)``: vale até o fim da transação."""
    for chave, valor in params.items():
        if not _NOME_PARAMETRO.match(chave):
            raise ValueError(f"Nome de parâmetro inválido: {chave!r} (use snake_case sem acento)")
        conn.execute(
            "SELECT set_config(%s, %s, true)",
            (f"{PREFIXO_PARAMETRO}.{chave}", "" if valor is None else str(valor)),
        )


def ler_metricas(cur: psycopg.Cursor, arquivo: str) -> list[dict]:
    """Métricas devolvidas pelos comandos de um arquivo, uma por tabela carregada (contrato da spec.md §4).

    Percorre todos os resultados do arquivo. ``SELECT`` que começa por ``tabela`` é métrica, e coluna fora de
    ``COLUNAS_ETAPA`` levanta ``ErroExecucaoSql``; os demais comandos são ignorados.
    """
    metricas = []
    while True:
        colunas = [c.name for c in cur.description or ()]
        if colunas and colunas[0] == COLUNA_TABELA:
            if estranhas := set(colunas[1:]) - COLUNAS_ETAPA:
                raise ErroExecucaoSql(arquivo, f"métrica de etapa com coluna desconhecida: {sorted(estranhas)}")
            metricas += [dict(zip(colunas, linha)) for linha in cur.fetchall()]
        if not cur.nextset():
            return metricas


def executar_pasta(
    conn: psycopg.Connection,
    pasta: str | Path,
    params: dict[str, object] | None = None,
    prefixo: str = "",
) -> list[ResultadoArquivo]:
    """Roda os ``.sql`` da pasta em ordem alfabética, numa transação; para no primeiro erro.

    Com ``prefixo``, só os arquivos cujo nome começa com ele (ex.: ``silver_`` em ``90_qualidade``).
    Com ``execucao_id`` em ``params``, grava em ``ops`` as etapas das pastas de ``CAMADAS``.
    Levanta ``ErroExecucaoSql`` com o nome do arquivo que falhou. Nesse caso a
    transação (ou o savepoint) é desfeita e nenhum arquivo da pasta fica aplicado.
    """
    arquivos = listar_arquivos(pasta, prefixo)
    nome_pasta = resolver_pasta(pasta).name
    if not arquivos:
        log.warning("Nenhum arquivo %s*.sql em %s", prefixo, nome_pasta)
        return []

    camada = CAMADAS.get(nome_pasta)
    execucao_id = (params or {}).get("execucao_id") or None
    resultados: list[ResultadoArquivo] = []
    with conn.transaction():
        aplicar_parametros(conn, params or {})
        for arquivo in arquivos:
            inicio = time.perf_counter()
            try:
                # Sem parâmetros o psycopg aceita vários comandos e não interpreta "%".
                cur = conn.execute(arquivo.read_text(encoding="utf-8"))
                metricas = ler_metricas(cur, arquivo.name) if camada else []
            except psycopg.Error as erro:
                log.error("Falhou %s/%s: %s", nome_pasta, arquivo.name, erro)
                raise ErroExecucaoSql(arquivo.name, str(erro).strip()) from erro
            duracao_ms = round((time.perf_counter() - inicio) * 1000)
            log.info("%s/%s em %d ms", nome_pasta, arquivo.name, duracao_ms)
            resultados.append(ResultadoArquivo(arquivo.name, duracao_ms))
            if execucao_id is not None:
                for metrica in metricas:
                    tabela = metrica.pop(COLUNA_TABELA)
                    db.registrar_etapa(
                        conn, execucao_id, camada, tabela, "sucesso", duracao_ms=duracao_ms, **metrica
                    )
    return resultados


def coletar_checagens(
    conn: psycopg.Connection,
    pasta: str | Path,
    prefixo: str,
    params: dict[str, object] | None = None,
) -> list[ResultadoChecagem]:
    """Roda os arquivos de checagem da pasta e devolve as linhas, sem gravar nada (spec.md §11).

    Cada arquivo é um único ``SELECT`` com as colunas ``checagem, bloqueante, passou, detalhe``.
    Quem chama decide entre COMMIT e ROLLBACK e grava o resultado em ``ops`` depois. Coluna
    diferente do contrato, ou ``passou``/``bloqueante`` NULL, levanta ``ErroExecucaoSql``.
    """
    arquivos = listar_arquivos(pasta, prefixo)
    nome_pasta = resolver_pasta(pasta).name
    if not arquivos:
        log.warning("Nenhum arquivo %s*.sql em %s", prefixo, nome_pasta)
        return []

    resultados: list[ResultadoChecagem] = []
    with conn.transaction():
        aplicar_parametros(conn, params or {})
        for arquivo in arquivos:
            try:
                cur = conn.execute(arquivo.read_text(encoding="utf-8"))
                colunas = tuple(c.name for c in cur.description or ())
                linhas = cur.fetchall() if colunas else []
            except psycopg.Error as erro:
                log.error("Falhou %s/%s: %s", nome_pasta, arquivo.name, erro)
                raise ErroExecucaoSql(arquivo.name, str(erro).strip()) from erro
            if colunas != COLUNAS_CHECAGEM:
                raise ErroExecucaoSql(
                    arquivo.name, f"colunas {colunas or 'nenhuma'}; esperado {COLUNAS_CHECAGEM}"
                )
            for checagem, bloqueante, passou, detalhe in linhas:
                if checagem is None or bloqueante is None or passou is None:
                    raise ErroExecucaoSql(arquivo.name, f"checagem {checagem!r} com valor NULL")
                resultados.append(ResultadoChecagem(checagem, bloqueante, passou, detalhe, arquivo.name))
            log.info("%s/%s: %d checagem(ns)", nome_pasta, arquivo.name, len(linhas))
    return resultados


def ler_parametro_cli(texto: str) -> tuple[str, str]:
    chave, separador, valor = texto.partition("=")
    if not separador:
        raise argparse.ArgumentTypeError(f"use chave=valor, recebi {texto!r}")
    return chave.strip(), valor


def montar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.transformacao.runner",
        description="Executa os .sql de uma pasta de src/transformacao/sql/ em ordem alfabética.",
    )
    alvo = parser.add_mutually_exclusive_group(required=True)
    alvo.add_argument("--ddl", action="store_true", help=f"roda {PASTA_DDL}/ (schemas, tabelas, seeds)")
    alvo.add_argument("--pasta", help="nome da pasta em sql/ (ex.: 10_silver), para depurar uma camada")
    parser.add_argument(
        "--param",
        action="append",
        type=ler_parametro_cli,
        default=[],
        metavar="CHAVE=VALOR",
        help="vira current_setting('radar.CHAVE') no SQL; pode repetir",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = montar_parser().parse_args(argv)
    pasta = PASTA_DDL if args.ddl else args.pasta

    try:
        resolver_pasta(pasta)  # falha cedo, antes de abrir conexão
        with db.conectar() as conn:
            resultados = executar_pasta(conn, pasta, dict(args.param))
    except (
        ErroExecucaoSql,
        FileNotFoundError,
        ValueError,
        config.ErroConfiguracao,
        psycopg.OperationalError,
    ) as erro:
        log.error("Execução interrompida: %s", erro)
        return 1
    log.info("%s: %d arquivo(s) aplicado(s)", pasta, len(resultados))
    return 0


if __name__ == "__main__":
    sys.exit(main())
