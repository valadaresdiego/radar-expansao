"""Testes de src/transformacao/runner.py e da DDL de 00_ddl (issue #3).

Os unitários usam uma conexão falsa e não precisam de banco. Os de integração
rodam contra TEST_DB_URL (nunca produção), dentro de uma transação que é
desfeita no fim, então não deixam nada no banco.
"""

from contextlib import contextmanager

import psycopg
import pytest

from src.transformacao import runner
from tests.apoio import nova_execucao


class ConexaoFalsa:
    """Imita o que o runner usa de ``psycopg.Connection``: ``transaction()`` e ``execute()``."""

    def __init__(self, falhar_com: str | None = None):
        self.falhar_com = falhar_com
        self.comandos: list[tuple[str, tuple | None]] = []
        self.transacoes_abertas = 0
        self.transacao_desfeita = False

    @contextmanager
    def transaction(self):
        self.transacoes_abertas += 1
        try:
            yield
        except BaseException:
            self.transacao_desfeita = True
            raise

    def execute(self, sql, params=None):
        if self.falhar_com and self.falhar_com in sql:
            raise psycopg.errors.SyntaxError(f'erro de sintaxe em "{self.falhar_com}"')
        self.comandos.append((sql, params))

    def scripts(self) -> list[str]:
        return [sql for sql, params in self.comandos if params is None]


def criar_pasta(tmp_path, arquivos: dict[str, str]):
    for nome, conteudo in arquivos.items():
        (tmp_path / nome).write_text(conteudo, encoding="utf-8")
    return tmp_path


# --- unitários (sem banco) -----------------------------------------------------


def test_prefixo_filtra_arquivos_da_pasta(tmp_path):
    pasta = criar_pasta(
        tmp_path,
        {"silver_b.sql": "-- sb", "gold_a.sql": "-- ga", "silver_a.sql": "-- sa"},
    )
    conn = ConexaoFalsa()

    resultados = runner.executar_pasta(conn, pasta, prefixo="silver_")

    assert [r.arquivo for r in resultados] == ["silver_a.sql", "silver_b.sql"]
    assert conn.scripts() == ["-- sa", "-- sb"]
    assert runner.executar_pasta(ConexaoFalsa(), pasta, prefixo="bronze_") == []


def test_executa_em_ordem_alfabetica(tmp_path):
    pasta = criar_pasta(
        tmp_path,
        {"10_c.sql": "-- c", "02_b.sql": "-- b", "01_a.sql": "-- a", "leia-me.txt": "ignorado"},
    )
    conn = ConexaoFalsa()

    resultados = runner.executar_pasta(conn, pasta)

    assert conn.scripts() == ["-- a", "-- b", "-- c"]
    assert [r.arquivo for r in resultados] == ["01_a.sql", "02_b.sql", "10_c.sql"]
    assert all(r.duracao_ms >= 0 for r in resultados)
    assert conn.transacoes_abertas == 1


def test_para_no_primeiro_erro_e_desfaz_a_transacao(tmp_path):
    pasta = criar_pasta(
        tmp_path,
        {"01_ok.sql": "-- ok", "02_quebra.sql": "SELEC 1", "03_nunca.sql": "-- nunca"},
    )
    conn = ConexaoFalsa(falhar_com="SELEC")

    with pytest.raises(runner.ErroExecucaoSql) as erro:
        runner.executar_pasta(conn, pasta)

    assert erro.value.arquivo == "02_quebra.sql"
    assert "02_quebra.sql" in str(erro.value)
    assert isinstance(erro.value.__cause__, psycopg.Error)
    assert conn.scripts() == ["-- ok"]
    assert conn.transacao_desfeita


def test_parametros_viram_set_config_antes_do_primeiro_arquivo(tmp_path):
    pasta = criar_pasta(tmp_path, {"01_a.sql": "-- a"})
    conn = ConexaoFalsa()

    runner.executar_pasta(conn, pasta, {"execucao_id": "abc-123", "vazio": None})

    assert conn.comandos == [
        ("SELECT set_config(%s, %s, true)", ("radar.execucao_id", "abc-123")),
        ("SELECT set_config(%s, %s, true)", ("radar.vazio", "")),
        ("-- a", None),
    ]


@pytest.mark.parametrize("chave", ["Execucao", "execução_id", "a;drop", "1x", ""])
def test_nome_de_parametro_invalido_e_recusado(tmp_path, chave):
    pasta = criar_pasta(tmp_path, {"01_a.sql": "-- a"})
    conn = ConexaoFalsa()

    with pytest.raises(ValueError, match="parâmetro inválido"):
        runner.executar_pasta(conn, pasta, {chave: "x"})
    assert conn.scripts() == []


def test_pasta_vazia_nao_abre_transacao(tmp_path):
    conn = ConexaoFalsa()
    assert runner.executar_pasta(conn, tmp_path) == []
    assert conn.transacoes_abertas == 0


def test_pasta_inexistente_gera_erro(tmp_path):
    with pytest.raises(FileNotFoundError):
        runner.executar_pasta(ConexaoFalsa(), tmp_path / "nao_existe")


def test_resolve_nome_de_pasta_dentro_de_sql():
    assert runner.resolver_pasta("00_ddl") == runner.PASTA_SQL / "00_ddl"
    nomes = [p.name for p in runner.listar_arquivos("00_ddl")]
    assert nomes[:2] == ["01_schemas.sql", "02_ops.sql"]


def test_cli_exige_ddl_ou_pasta():
    with pytest.raises(SystemExit):
        runner.montar_parser().parse_args([])
    with pytest.raises(SystemExit):
        runner.montar_parser().parse_args(["--ddl", "--pasta", "10_silver"])


def test_cli_le_parametros():
    args = runner.montar_parser().parse_args(
        ["--pasta", "10_silver", "--param", "execucao_id=abc", "--param", "x=a=b"]
    )
    assert args.pasta == "10_silver"
    assert dict(args.param) == {"execucao_id": "abc", "x": "a=b"}


def test_cli_parametro_sem_igual_e_recusado():
    with pytest.raises(SystemExit):
        runner.montar_parser().parse_args(["--ddl", "--param", "execucao_id"])


# --- integração (TEST_DB_URL; fixture conn_teste do conftest) ------------------


COLUNAS_OPS = {
    "execucao": {
        "execucao_id": "uuid",
        "iniciado_em": "timestamp with time zone",
        "finalizado_em": "timestamp with time zone",
        "gatilho": "text",
        "escopo": "text",
        "modo": "text",
        "status": "text",
        "erro": "text",
    },
    "execucao_etapa": {
        "id": "bigint",
        "execucao_id": "uuid",
        "camada": "text",
        "tabela": "text",
        "status": "text",
        "linhas_inseridas": "integer",
        "linhas_atualizadas": "integer",
        "linhas_descartadas": "integer",
        "nulos": "jsonb",
        "duracao_ms": "integer",
        "detalhe": "text",
        "registrado_em": "timestamp with time zone",
    },
    "checagem_qualidade": {
        "id": "bigint",
        "execucao_id": "uuid",
        "camada": "text",
        "checagem": "text",
        "bloqueante": "boolean",
        "passou": "boolean",
        "detalhe": "text",
        "registrado_em": "timestamp with time zone",
    },
}


@pytest.mark.integracao
def test_ddl_roda_duas_vezes_e_cria_schemas_e_ops(conn_teste):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)

    schemas = {
        linha[0]
        for linha in conn_teste.execute(
            "SELECT schema_name FROM information_schema.schemata"
            " WHERE schema_name IN ('bronze', 'silver', 'gold', 'ops')"
        )
    }
    assert schemas == {"bronze", "silver", "gold", "ops"}

    for tabela, esperado in COLUNAS_OPS.items():
        colunas = dict(
            conn_teste.execute(
                "SELECT column_name, data_type FROM information_schema.columns"
                " WHERE table_schema = 'ops' AND table_name = %s",
                (tabela,),
            ).fetchall()
        )
        assert colunas == esperado, tabela


@pytest.mark.integracao
def test_ops_aceita_execucao_valida_com_padroes(conn_teste):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    execucao_id, status = conn_teste.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'full')"
        " RETURNING execucao_id, status"
    ).fetchone()
    assert status == "rodando"

    inseridas, descartadas = conn_teste.execute(
        "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
        " VALUES (%s, 'bronze', 'ibge_agregados', 'falha')"
        " RETURNING linhas_inseridas, linhas_descartadas",
        (execucao_id,),
    ).fetchone()
    assert (inseridas, descartadas) == (0, 0)


@pytest.mark.integracao
@pytest.mark.parametrize(
    "insert",
    [
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('cron', 'todas', 'full')",
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'ipea', 'full')",
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'parcial')",
        (
            "INSERT INTO ops.execucao (gatilho, escopo, modo, status)"
            " VALUES ('manual', 'todas', 'full', 'ok')"
        ),
    ],
)
def test_ops_execucao_recusa_dominio_invalido(conn_teste, insert):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    with pytest.raises(psycopg.errors.CheckViolation), conn_teste.transaction():
        conn_teste.execute(insert)


@pytest.mark.integracao
def test_ops_etapa_recusa_camada_invalida(conn_teste):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    execucao_id = conn_teste.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('agenda', 'bcb', 'incremental')"
        " RETURNING execucao_id"
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation), conn_teste.transaction():
        conn_teste.execute(
            "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
            " VALUES (%s, 'ops', 'x', 'sucesso')",
            (execucao_id,),
        )


@pytest.mark.integracao
def test_parametro_chega_ao_sql(conn_teste, tmp_path):
    pasta = criar_pasta(
        tmp_path,
        {"01_le.sql": "CREATE TEMP TABLE lido AS SELECT current_setting('radar.execucao_id', true) AS v;"},
    )
    runner.executar_pasta(conn_teste, pasta, {"execucao_id": "f00d"})
    assert conn_teste.execute("SELECT v FROM lido").fetchone()[0] == "f00d"


@pytest.mark.integracao
def test_erro_no_banco_desfaz_a_pasta_inteira(conn_teste, tmp_path):
    pasta = criar_pasta(
        tmp_path,
        {
            "01_cria.sql": "CREATE TABLE public.teste_runner_rollback (x int);",
            "02_quebra.sql": "SELECT * FROM tabela_que_nao_existe;",
            "03_nunca.sql": "CREATE TABLE public.teste_runner_nunca (x int);",
        },
    )
    with pytest.raises(runner.ErroExecucaoSql) as erro:
        runner.executar_pasta(conn_teste, pasta)

    assert erro.value.arquivo == "02_quebra.sql"
    criadas = conn_teste.execute(
        "SELECT to_regclass('public.teste_runner_rollback'), to_regclass('public.teste_runner_nunca')"
    ).fetchone()
    assert criadas == (None, None)


# --- coletar_checagens (contrato da gold, spec.md §11) ------------------------------------------


@pytest.mark.integracao
def test_coletar_checagens_devolve_linhas_em_ordem_com_parametros(conn_teste, tmp_path):
    pasta = criar_pasta(
        tmp_path,
        {
            "gold_02.sql": "SELECT 'b' AS checagem, false AS bloqueante, false AS passou, NULL::text AS detalhe;",
            "gold_01.sql": (
                "SELECT c AS checagem, true AS bloqueante, true AS passou,"
                " current_setting('radar.execucao_id', true) AS detalhe"
                " FROM (VALUES ('a1'), ('a2')) AS t(c) ORDER BY c;"
            ),
            "silver_01.sql": "SELECT 1/0;",  # outro prefixo: não roda
        },
    )

    resultados = runner.coletar_checagens(conn_teste, pasta, "gold_", {"execucao_id": "f00d"})

    assert resultados == [
        runner.ResultadoChecagem("a1", True, True, "f00d", "gold_01.sql"),
        runner.ResultadoChecagem("a2", True, True, "f00d", "gold_01.sql"),
        runner.ResultadoChecagem("b", False, False, None, "gold_02.sql"),
    ]


@pytest.mark.integracao
def test_coletar_checagens_erro_de_sql_diz_o_arquivo(conn_teste, tmp_path):
    pasta = criar_pasta(tmp_path, {"gold_01.sql": "SELECT * FROM tabela_que_nao_existe;"})

    with pytest.raises(runner.ErroExecucaoSql) as erro:
        runner.coletar_checagens(conn_teste, pasta, "gold_")

    assert erro.value.arquivo == "gold_01.sql"


def test_coletar_checagens_sem_arquivos_devolve_vazio(tmp_path):
    assert runner.coletar_checagens(ConexaoFalsa(), criar_pasta(tmp_path, {}), "gold_") == []


# --- etapas: métricas devolvidas pelos .sql (issue #152) --------------------------


def pasta_de_etapa(tmp_path, nome: str, sql: str):
    pasta = tmp_path / nome
    pasta.mkdir()
    (pasta / "01_x.sql").write_text(sql, encoding="utf-8")
    return pasta


METRICAS = (
    "CREATE TEMP TABLE x ON COMMIT DROP AS SELECT 1 AS a; SELECT a FROM x;"  # não é métrica: não começa por tabela
    " SELECT 'primeira' AS tabela, 3 AS linhas_inseridas, jsonb_build_object('a', 2) AS nulos;"
    " SELECT 'segunda' AS tabela, 1 AS linhas_atualizadas, 4 AS linhas_descartadas, 'motivo' AS detalhe;"
)


@pytest.mark.parametrize(("pasta", "camada"), [("10_silver", "silver"), ("20_gold", "gold")])
def test_metricas_viram_etapas(conn_teste, tmp_path, pasta, camada):
    execucao_id = nova_execucao(conn_teste)
    runner.executar_pasta(conn_teste, pasta_de_etapa(tmp_path, pasta, METRICAS), {"execucao_id": execucao_id})
    etapas = conn_teste.execute(
        "SELECT camada, tabela, status, linhas_inseridas, linhas_atualizadas, linhas_descartadas, nulos, detalhe,"
        " duracao_ms IS NOT NULL FROM ops.execucao_etapa WHERE execucao_id = %s ORDER BY id",
        (execucao_id,),
    ).fetchall()
    assert etapas == [
        (camada, "primeira", "sucesso", 3, 0, 0, {"a": 2}, None, True),
        (camada, "segunda", "sucesso", 0, 1, 4, None, "motivo", True),
    ]


def test_sem_execucao_id_as_metricas_sao_ignoradas(conn_teste, tmp_path):
    antes = conn_teste.execute("SELECT count(*) FROM ops.execucao_etapa").fetchone()
    runner.executar_pasta(conn_teste, pasta_de_etapa(tmp_path, "10_silver", METRICAS))
    assert conn_teste.execute("SELECT count(*) FROM ops.execucao_etapa").fetchone() == antes


def test_metrica_com_coluna_desconhecida_e_erro(conn_teste, tmp_path):
    pasta = pasta_de_etapa(tmp_path, "20_gold", "SELECT 'x' AS tabela, 1 AS linhas")
    with pytest.raises(runner.ErroExecucaoSql, match="01_x.sql.*linhas"):
        runner.executar_pasta(conn_teste, pasta, {"execucao_id": nova_execucao(conn_teste)})


def test_toda_tabela_carregada_devolve_metricas():
    """Um .sql novo de silver ou gold sem as métricas sumiria da página Status; e só o runner grava etapa."""
    for pasta in runner.CAMADAS:
        for arquivo in runner.listar_arquivos(pasta):
            sql = arquivo.read_text(encoding="utf-8")
            assert "ops.execucao_etapa\n" not in sql and "INSERT INTO ops." not in sql, arquivo.name
            if arquivo.name != "90_estatisticas.sql":
                assert " AS tabela,\n" in sql, arquivo.name
