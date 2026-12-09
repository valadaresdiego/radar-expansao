"""Role somente leitura radar_app (issue #24, spec.md §13.2).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim. A role é do
cluster e é criada pela DDL que o conftest aplica (00_ddl/10_role_radar_app.sql). Cada consulta
"como radar_app" roda num savepoint com SET LOCAL ROLE: erro de permissão desfaz só o savepoint.
"""

import re
from contextlib import contextmanager

import psycopg
import pytest

from src.transformacao import runner

pytestmark = pytest.mark.integracao

ARQUIVO_ROLE = runner.PASTA_SQL / runner.PASTA_DDL / "10_role_radar_app.sql"

TABELAS_GOLD = (
    "indicadores_municipio",
    "serie_municipio",
    "pesos_ranking",
    "ranking_expansao",
    "contexto_macro",
    "termometro_sinal",
    "termometro_veredito",
    "vw_regiao_pib_alto",
    "vw_fonte_indicador_macro",
)
TABELAS_OPS = ("execucao", "execucao_etapa", "checagem_qualidade")
TABELAS_PROIBIDAS = (
    "silver.dim_uf",
    "silver.dim_regiao",
    "silver.dim_municipio",
    "silver.dim_calendario",
    "silver.dim_indicador",
    "silver.fato_indicador_municipal",
    "silver.fato_indicador_macro",
    "bronze.ibge_localidades",
    "bronze.ibge_agregados",
    "bronze.bcb_sgs",
)


@contextmanager
def como_radar_app(conn):
    """Savepoint em que a sessão age como radar_app; volta para a role original no fim."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE radar_app")
        yield conn
        conn.execute("RESET ROLE")


def consultar_como_radar_app(conn, sql: str, params=None) -> list:
    with como_radar_app(conn):
        return conn.execute(sql, params).fetchall()


def test_select_em_silver_dim_uf_da_permission_denied(conn_teste):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        consultar_como_radar_app(conn_teste, "SELECT * FROM silver.dim_uf")


@pytest.mark.parametrize("tabela", TABELAS_PROIBIDAS)
def test_bronze_e_silver_sao_proibidas(conn_teste, tabela):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        consultar_como_radar_app(conn_teste, f"SELECT 1 FROM {tabela} LIMIT 1")


def test_select_em_gold_ranking_expansao_funciona(conn_teste):
    assert consultar_como_radar_app(conn_teste, "SELECT * FROM gold.ranking_expansao") is not None


@pytest.mark.parametrize("tabela", [f"gold.{t}" for t in TABELAS_GOLD] + [f"ops.{t}" for t in TABELAS_OPS])
def test_gold_e_ops_sao_legiveis(conn_teste, tabela):
    assert consultar_como_radar_app(conn_teste, f"SELECT count(*) FROM {tabela}")[0][0] >= 0


def test_executa_fn_ranking(conn_teste):
    linhas = consultar_como_radar_app(
        conn_teste, "SELECT * FROM gold.fn_ranking(p_uf => 'MG', p_pop_min => 50000, p_pop_max => 900000)"
    )
    assert isinstance(linhas, list)


def test_executa_fn_ranking_com_pesos(conn_teste):
    pesos = '{"populacao": 0.4, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}'
    linhas = consultar_como_radar_app(
        conn_teste, f"SELECT * FROM gold.fn_ranking(p_uf => 'MG', p_pesos => '{pesos}'::jsonb)"
    )
    assert isinstance(linhas, list)


@pytest.mark.parametrize(
    "comando",
    [
        "INSERT INTO gold.pesos_ranking (vertical, criterio, peso) VALUES ('teste', 'populacao', 1)",
        "UPDATE gold.pesos_ranking SET peso = peso",
        "DELETE FROM gold.ranking_expansao",
        "TRUNCATE gold.contexto_macro",
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'full')",
        "CREATE TABLE gold.tabela_da_role (x int)",
    ],
)
def test_nao_escreve_nem_cria_nada(conn_teste, comando):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with como_radar_app(conn_teste):
            conn_teste.execute(comando)


def test_tabela_nova_na_gold_ja_nasce_legivel(conn_teste):
    """ALTER DEFAULT PRIVILEGES: tabela criada depois da DDL (pela mesma role) entra sem GRANT novo."""
    conn_teste.execute("CREATE TABLE gold.tabela_futura_teste (x int)")
    conn_teste.execute("CREATE TABLE ops.tabela_futura_teste (x int)")
    assert consultar_como_radar_app(conn_teste, "SELECT count(*) FROM gold.tabela_futura_teste")[0][0] == 0
    assert consultar_como_radar_app(conn_teste, "SELECT count(*) FROM ops.tabela_futura_teste")[0][0] == 0


def test_tabela_nova_na_silver_continua_proibida(conn_teste):
    conn_teste.execute("CREATE TABLE silver.tabela_futura_teste (x int)")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        consultar_como_radar_app(conn_teste, "SELECT count(*) FROM silver.tabela_futura_teste")


def test_atributos_da_role(conn_teste):
    pode_logar, super_, cria_role, cria_banco, ignora_rls, config = conn_teste.execute(
        "SELECT rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolconfig"
        " FROM pg_roles WHERE rolname = 'radar_app'"
    ).fetchone()
    assert pode_logar is True
    assert (super_, cria_role, cria_banco, ignora_rls) == (False, False, False, False)
    assert "default_transaction_read_only=on" in config


def test_ddl_e_idempotente(conn_teste):
    for _ in range(2):
        conn_teste.execute(ARQUIVO_ROLE.read_text(encoding="utf-8"))
    assert consultar_como_radar_app(conn_teste, "SELECT count(*) FROM gold.pesos_ranking")[0][0] >= 0


def test_ddl_nao_tem_senha():
    """A senha é definida à mão no deploy (#32); fora dos comentários, o SQL não fala em senha."""
    sem_comentarios = re.sub(r"--[^\n]*", "", ARQUIVO_ROLE.read_text(encoding="utf-8"))
    assert not re.search(r"PASSWORD|ENCRYPTED|SENHA", sem_comentarios, re.IGNORECASE)


def test_fonte_macro_legivel_sem_acesso_a_silver(conn_teste):
    """#65: a view gold lê silver.dim_indicador com os direitos do dono; a radar_app não ganha a silver."""
    linhas = dict(
        consultar_como_radar_app(conn_teste, "SELECT indicador, rotulo FROM gold.vw_fonte_indicador_macro")
    )
    assert linhas == {
        "selic_meta": "BCB/SGS 432",
        "dolar": "BCB/SGS 10813",
        "ipca_mensal": "IBGE 7060",
        "ipca_12m": "IBGE 7060",
    }
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        consultar_como_radar_app(conn_teste, "SELECT 1 FROM silver.dim_indicador LIMIT 1")


def test_fonte_macro_vem_do_catalogo(conn_teste):
    """Os códigos seguem silver.dim_indicador: mudar o catálogo muda a view (nada fixo na gold)."""
    conn_teste.execute("UPDATE silver.dim_indicador SET serie_sgs = 999 WHERE indicador = 'selic_meta'")
    rotulos = dict(consultar_como_radar_app(conn_teste, "SELECT indicador, rotulo FROM gold.vw_fonte_indicador_macro"))
    assert rotulos["selic_meta"] == "BCB/SGS 999"


def test_fonte_macro_so_tem_indicadores_macro(conn_teste):
    indicadores = {l[0] for l in consultar_como_radar_app(conn_teste, "SELECT indicador FROM gold.vw_fonte_indicador_macro")}
    assert "populacao_estimada" not in indicadores and "pib" not in indicadores
