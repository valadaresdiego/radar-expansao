"""Testes da DDL da silver e do seed de dim_indicador (issue #6).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.
"""

import psycopg
import pytest

from src.transformacao import runner


pytestmark = pytest.mark.integracao  # conn_teste vem do conftest (#4)


COLUNAS_SILVER = {
    "dim_malha_municipio": {
        "municipio_id": "character",
        "geometria": "jsonb",
        "atualizado_em": "timestamp with time zone",
    },
    "dim_regiao": {"regiao_id": "smallint", "sigla": "character varying", "nome": "text"},
    "dim_uf": {"uf_id": "smallint", "sigla": "character", "nome": "text", "regiao_id": "smallint"},
    "dim_municipio": {
        "municipio_id": "character",
        "nome": "text",
        "uf_id": "smallint",
        "mesorregiao_id": "integer",
        "atualizado_em": "timestamp with time zone",
    },
    "dim_calendario": {
        "data": "date",
        "ano": "smallint",
        "trimestre": "smallint",
        "mes": "smallint",
        "nome_mes": "text",
        "inicio_mes": "date",
        "dia_semana": "smallint",
        "dia_util": "boolean",
        "feriado": "text",
    },
    "dim_indicador": {
        "indicador": "text",
        "nome": "text",
        "unidade": "text",
        "periodicidade": "text",
        "escopo": "text",
        "fonte": "text",
        "agregado": "integer",
        "variavel": "integer",
        "serie_sgs": "integer",
        "data_inicio_carga": "date",
        "classificacao": "text",
    },
    "fato_indicador_municipal": {
        "municipio_id": "character",
        "ano": "smallint",
        "indicador": "text",
        "valor": "numeric",
        "data_referencia": "date",
        "atualizado_em": "timestamp with time zone",
    },
    "fato_indicador_macro": {
        "indicador": "text",
        "data": "date",
        "valor": "numeric",
        "atualizado_em": "timestamp with time zone",
    },
}

INDICADORES = {
    "populacao_estimada",
    "populacao_censo",
    "pib",
    "ipca_mensal",
    "ipca_12m",
    "selic_meta",
    "dolar",
}


def test_ddl_e_seed_rodam_duas_vezes(conn_teste):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    assert conn_teste.execute("SELECT count(*) FROM silver.dim_indicador").fetchone()[0] == 7


def test_seed_tem_os_sete_indicadores_com_codigos_da_spec(conn_teste):
    linhas = conn_teste.execute(
        "SELECT indicador, escopo, fonte, agregado, variavel, serie_sgs, data_inicio_carga"
        " FROM silver.dim_indicador"
    ).fetchall()
    por_nome = {l[0]: l[1:] for l in linhas}
    assert set(por_nome) == INDICADORES
    assert por_nome["populacao_estimada"][:5] == ("municipal", "IBGE", 6579, 9324, None)
    assert por_nome["populacao_censo"][:5] == ("municipal", "IBGE", 4709, 93, None)
    assert por_nome["pib"][:5] == ("municipal", "IBGE", 5938, 37, None)
    assert por_nome["ipca_mensal"][:5] == ("macro", "IBGE", 7060, 63, None)
    assert por_nome["ipca_12m"][:5] == ("macro", "IBGE", 7060, 2265, None)
    assert por_nome["selic_meta"][:5] == ("macro", "BCB", None, None, 432)
    assert por_nome["dolar"][:5] == ("macro", "BCB", None, None, 10813)
    for nome in ("selic_meta", "dolar"):
        assert str(por_nome[nome][5]) == "2019-01-01"
    assert all(l[6] is not None for l in linhas)


def test_seed_guarda_a_classificacao_so_nos_dois_ipcas(conn_teste):
    classificacoes = dict(
        conn_teste.execute("SELECT indicador, classificacao FROM silver.dim_indicador").fetchall()
    )
    assert classificacoes["ipca_mensal"] == "315[7169]"
    assert classificacoes["ipca_12m"] == "315[7169]"
    assert all(v is None for k, v in classificacoes.items() if not k.startswith("ipca_"))


def test_ddl_adiciona_classificacao_em_banco_existente(conn_teste):
    conn_teste.execute("ALTER TABLE silver.dim_indicador DROP COLUMN classificacao")
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    classificacoes = dict(
        conn_teste.execute("SELECT indicador, classificacao FROM silver.dim_indicador").fetchall()
    )
    assert classificacoes["ipca_mensal"] == "315[7169]"
    assert classificacoes["ipca_12m"] == "315[7169]"
    assert classificacoes["pib"] is None


@pytest.mark.parametrize("tabela", sorted(COLUNAS_SILVER))
def test_colunas_e_tipos_iguais_a_spec(conn_teste, tabela):
    colunas = dict(
        conn_teste.execute(
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = 'silver' AND table_name = %s",
            (tabela,),
        ).fetchall()
    )
    assert colunas == COLUNAS_SILVER[tabela]


def test_precisao_dos_valores_e_chaves(conn_teste):
    precisoes = dict(
        conn_teste.execute(
            "SELECT table_name, numeric_precision::text || ',' || numeric_scale::text"
            " FROM information_schema.columns WHERE table_schema = 'silver' AND column_name = 'valor'"
        ).fetchall()
    )
    assert precisoes == {"fato_indicador_municipal": "18,2", "fato_indicador_macro": "18,6"}
    tamanhos = dict(
        conn_teste.execute(
            "SELECT table_name || '.' || column_name, character_maximum_length FROM information_schema.columns"
            " WHERE table_schema = 'silver' AND data_type IN ('character', 'character varying')"
        ).fetchall()
    )
    assert tamanhos == {
        "dim_regiao.sigla": 2,
        "dim_uf.sigla": 2,
        "dim_municipio.municipio_id": 7,
        "dim_malha_municipio.municipio_id": 7,
        "fato_indicador_municipal.municipio_id": 7,
        "vw_populacao_municipio_ano.municipio_id": 7,  # view da regra de população (#39); information_schema lista views
    }
    pks = {
        linha[0]: linha[1]
        for linha in conn_teste.execute(
            "SELECT tc.table_name, array_agg(kcu.column_name::text ORDER BY kcu.ordinal_position)"
            " FROM information_schema.table_constraints tc"
            " JOIN information_schema.key_column_usage kcu USING (constraint_schema, constraint_name)"
            " WHERE tc.table_schema = 'silver' AND tc.constraint_type = 'PRIMARY KEY' GROUP BY 1"
        )
    }
    assert pks["fato_indicador_municipal"] == ["municipio_id", "ano", "indicador"]
    assert pks["fato_indicador_macro"] == ["indicador", "data"]
    assert set(pks) == set(COLUNAS_SILVER)


def preparar_municipio(conn):
    conn.execute("INSERT INTO silver.dim_regiao VALUES (3, 'SE', 'Sudeste')")
    conn.execute("INSERT INTO silver.dim_uf VALUES (31, 'MG', 'Minas Gerais', 3)")
    conn.execute("INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES ('3100104', 'Abadia', 31)")
    conn.execute(
        "INSERT INTO silver.dim_calendario"
        " SELECT d::date, extract(year FROM d), extract(quarter FROM d), extract(month FROM d),"
        " 'janeiro', date_trunc('month', d), extract(isodow FROM d), extract(isodow FROM d) < 6"
        " FROM generate_series('2024-01-01'::date, '2024-12-31'::date, '1 day') d"
    )


def test_data_referencia_e_gerada_e_valor_aceita_null(conn_teste):
    preparar_municipio(conn_teste)
    conn_teste.execute(
        "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
        " VALUES ('3100104', 2024, 'populacao_estimada', NULL)"
    )
    data_ref, valor, atualizado = conn_teste.execute(
        "SELECT data_referencia, valor, atualizado_em FROM silver.fato_indicador_municipal"
    ).fetchone()
    assert str(data_ref) == "2024-01-01"
    assert valor is None
    assert atualizado is not None
    with pytest.raises(psycopg.errors.GeneratedAlways):
        with conn_teste.transaction():
            conn_teste.execute("UPDATE silver.fato_indicador_municipal SET data_referencia = '2024-02-01'")


def test_fk_impede_fato_com_municipio_inexistente(conn_teste):
    preparar_municipio(conn_teste)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with conn_teste.transaction():
            conn_teste.execute(
                "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
                " VALUES ('9999999', 2024, 'pib', 1)"
            )


def test_fk_impede_ano_fora_do_calendario_e_indicador_inexistente(conn_teste):
    preparar_municipio(conn_teste)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):  # 2023 não está no calendário do teste
        with conn_teste.transaction():
            conn_teste.execute(
                "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
                " VALUES ('3100104', 2023, 'pib', 1)"
            )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with conn_teste.transaction():
            conn_teste.execute(
                "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
                " VALUES ('3100104', 2024, 'nao_existe', 1)"
            )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with conn_teste.transaction():
            conn_teste.execute(
                "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES ('dolar', '2030-01-01', 5)"
            )


@pytest.mark.parametrize("coluna, valor", [("periodicidade", "semanal"), ("escopo", "regional"), ("fonte", "IPEA")])
def test_dim_indicador_recusa_dominio_invalido(conn_teste, coluna, valor):
    campos = {"periodicidade": "anual", "escopo": "macro", "fonte": "BCB", coluna: valor}
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn_teste.transaction():
            conn_teste.execute(
                "INSERT INTO silver.dim_indicador (indicador, nome, unidade, periodicidade, escopo, fonte)"
                " VALUES ('x', 'x', 'x', %(periodicidade)s, %(escopo)s, %(fonte)s)",
                campos,
            )
