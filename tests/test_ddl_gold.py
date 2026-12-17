"""Testes da DDL da gold e do seed de pesos_ranking (issue #17).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.
"""

from decimal import Decimal

import psycopg
import pytest

from src.transformacao import runner

pytestmark = pytest.mark.integracao  # conn_teste vem do conftest (#4)

ARQUIVO_SEED = runner.PASTA_SQL / runner.PASTA_DDL / "07_seed_pesos_ranking.sql"
ARQUIVO_FAIXA = runner.PASTA_SQL / runner.PASTA_DDL / "07_faixa_ranking.sql"

COLUNAS_GOLD = {
    "malha_municipio": {
        "municipio_id": "character",
        "nome": "text",
        "uf_sigla": "character",
        "regiao_sigla": "character varying",
        "geometria": "jsonb",
        "atualizado_em": "timestamp with time zone",
    },
    "indicadores_municipio": {
        "municipio_id": "character",
        "nome": "text",
        "uf_sigla": "text",
        "regiao_sigla": "text",
        "regiao_nome": "text",
        "populacao": "integer",
        "ano_populacao": "smallint",
        "cagr_pop_pct": "numeric",
        "janela_pop": "text",
        "pib_mil_reais": "numeric",
        "pib_per_capita": "numeric",
        "ano_pib": "smallint",
        "cresc_real_pib_pc_pct": "numeric",
        "janela_pib": "text",
        "pib_pc_uf": "numeric",
        "acima_media_uf": "boolean",
        "pib_pc_alto": "boolean",
        "dados_suficientes": "boolean",
        "motivo_exclusao": "text",
        "fonte_populacao": "text",
        "fonte_pib": "text",
        "atualizado_em": "timestamp with time zone",
    },
    "faixa_ranking": {"vertical": "text", "pop_min": "integer", "pop_max": "integer"},
    "pesos_ranking": {"vertical": "text", "criterio": "text", "peso": "numeric"},
    "ranking_expansao": {
        "recorte_tipo": "text",
        "recorte": "text",
        "municipio_id": "character",
        "nome": "text",
        "uf_sigla": "text",
        "regiao_sigla": "text",
        "pctl_populacao": "numeric",
        "pctl_pib_pc": "numeric",
        "pctl_cresc_pop": "numeric",
        "pctl_dinamismo": "numeric",
        "contrib_populacao": "numeric",
        "contrib_pib_pc": "numeric",
        "contrib_cresc_pop": "numeric",
        "contrib_dinamismo": "numeric",
        "score": "numeric",
        "posicao": "integer",
    },
    "contexto_macro": {
        "mes": "date",
        "selic_meta": "numeric",
        "dolar_fim_mes": "numeric",
        "dolar_media": "numeric",
        "ipca_mensal": "numeric",
        "ipca_12m": "numeric",
    },
    "termometro_sinal": {
        "indicador": "text",
        "data_referencia": "date",
        "valor_atual": "numeric",
        "data_base": "date",
        "valor_base": "numeric",
        "variacao": "numeric",
        "unidade_variacao": "text",
        "sinal": "text",
        "regra": "text",
    },
    "termometro_veredito": {
        "data_referencia": "date",
        "favoraveis": "smallint",
        "desfavoraveis": "smallint",
        "veredito": "text",
        "calculado_em": "timestamp with time zone",
    },
    "serie_municipio": {
        "municipio_id": "character",
        "ano": "smallint",
        "populacao": "integer",
        "origem_populacao": "text",
        "base_populacao": "text",
        "pib_mil_reais": "numeric",
        "pib_per_capita": "numeric",
        "pib_pc_uf": "numeric",
        "atualizado_em": "timestamp with time zone",
    },
    "resumo_ia": {
        "recorte_tipo": "text",
        "recorte": "text",
        "texto": "text",
        "modelo": "text",
        "prompt_versao": "text",
        "entrada_hash": "text",
        "entrada": "jsonb",
        "gerado_em": "timestamp with time zone",
    },
}

PRECISOES = {
    "indicadores_municipio.cagr_pop_pct": "8,4",
    "indicadores_municipio.pib_mil_reais": "18,2",
    "indicadores_municipio.pib_per_capita": "14,2",
    "indicadores_municipio.cresc_real_pib_pc_pct": "8,4",
    "indicadores_municipio.pib_pc_uf": "14,2",
    "pesos_ranking.peso": "5,4",
    "serie_municipio.pib_mil_reais": "18,2",
    "serie_municipio.pib_per_capita": "14,2",
    "serie_municipio.pib_pc_uf": "14,2",
    **{
        f"ranking_expansao.{c}": "6,2"
        for c in (
            "pctl_populacao", "pctl_pib_pc", "pctl_cresc_pop", "pctl_dinamismo",
            "contrib_populacao", "contrib_pib_pc", "contrib_cresc_pop", "contrib_dinamismo",
            "score",
        )
    },
}

PKS = {
    "malha_municipio": ["municipio_id"],
    "indicadores_municipio": ["municipio_id"],
    "serie_municipio": ["municipio_id", "ano"],
    "faixa_ranking": ["vertical"],
    "pesos_ranking": ["vertical", "criterio"],
    "ranking_expansao": ["recorte_tipo", "recorte", "municipio_id"],
    "contexto_macro": ["mes"],
    "termometro_sinal": ["indicador"],
    "termometro_veredito": ["data_referencia"],
    "resumo_ia": ["recorte_tipo", "recorte"],
}

PESOS = {
    "populacao": Decimal("0.3000"),
    "pib_per_capita": Decimal("0.3000"),
    "crescimento_pop": Decimal("0.2500"),
    "dinamismo": Decimal("0.1500"),
}


def test_ddl_e_seed_rodam_duas_vezes(conn_teste):
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    runner.executar_pasta(conn_teste, runner.PASTA_DDL)
    assert conn_teste.execute("SELECT count(*) FROM gold.pesos_ranking").fetchone()[0] == 4


def test_gold_tem_exatamente_as_tabelas_da_spec(conn_teste):
    tabelas = {
        l[0]
        for l in conn_teste.execute(
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_schema = 'gold' AND table_type = 'BASE TABLE'"
        )
    }
    assert tabelas == set(COLUNAS_GOLD)


def test_view_regiao_pib_alto_tem_as_colunas_da_spec(conn_teste):
    colunas = [
        l[0]
        for l in conn_teste.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'gold' AND table_name = 'vw_regiao_pib_alto' ORDER BY ordinal_position"
        )
    ]
    assert colunas == ["regiao_nome", "municipios", "municipios_pib_pc_alto", "pct_pib_pc_alto"]


def test_view_fonte_indicador_macro_tem_as_colunas_da_spec(conn_teste):
    colunas = [
        l[0]
        for l in conn_teste.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'gold' AND table_name = 'vw_fonte_indicador_macro' ORDER BY ordinal_position"
        )
    ]
    assert colunas == ["indicador", "fonte", "codigo", "rotulo"]


@pytest.mark.parametrize("tabela", sorted(COLUNAS_GOLD))
def test_colunas_e_tipos_iguais_a_spec(conn_teste, tabela):
    colunas = dict(
        conn_teste.execute(
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = 'gold' AND table_name = %s",
            (tabela,),
        ).fetchall()
    )
    assert colunas == COLUNAS_GOLD[tabela]


def test_precisao_escala_e_char7(conn_teste):
    numericas = {
        f"{t}.{c}": f"{p},{s}"
        for t, c, p, s in conn_teste.execute(
            "SELECT table_name, column_name, numeric_precision, numeric_scale"
            " FROM information_schema.columns WHERE table_schema = 'gold' AND data_type = 'numeric'"
            " AND numeric_precision IS NOT NULL"
        )
    }
    assert numericas == PRECISOES
    sem_precisao = {
        f"{t}.{c}"
        for t, c in conn_teste.execute(
            "SELECT table_name, column_name FROM information_schema.columns"
            " WHERE table_schema = 'gold' AND data_type = 'numeric' AND numeric_precision IS NULL"
        )
    }
    assert sem_precisao >= {"contexto_macro.selic_meta", "termometro_sinal.valor_atual"}
    tamanhos = dict(
        conn_teste.execute(
            "SELECT table_name || '.' || column_name, character_maximum_length FROM information_schema.columns"
            " WHERE table_schema = 'gold' AND data_type IN ('character', 'character varying')"
        ).fetchall()
    )
    assert tamanhos == {
        "indicadores_municipio.municipio_id": 7,
        "ranking_expansao.municipio_id": 7,
        "serie_municipio.municipio_id": 7,
        "malha_municipio.municipio_id": 7,
        "malha_municipio.uf_sigla": 2,
        "malha_municipio.regiao_sigla": 2,
    }


def test_chaves_primarias(conn_teste):
    pks = {
        linha[0]: linha[1]
        for linha in conn_teste.execute(
            "SELECT tc.table_name, array_agg(kcu.column_name::text ORDER BY kcu.ordinal_position)"
            " FROM information_schema.table_constraints tc"
            " JOIN information_schema.key_column_usage kcu USING (constraint_schema, constraint_name)"
            " WHERE tc.table_schema = 'gold' AND tc.constraint_type = 'PRIMARY KEY' GROUP BY 1"
        )
    }
    assert pks == PKS


def test_gold_nao_tem_fk(conn_teste):
    n = conn_teste.execute(
        "SELECT count(*) FROM information_schema.table_constraints"
        " WHERE table_schema = 'gold' AND constraint_type = 'FOREIGN KEY'"
    ).fetchone()[0]
    assert n == 0


def test_pesos_do_seed_sao_exatos_e_somam_um(conn_teste):
    pesos = dict(
        conn_teste.execute("SELECT criterio, peso FROM gold.pesos_ranking WHERE vertical = 'academia'").fetchall()
    )
    assert pesos == PESOS
    soma = conn_teste.execute("SELECT sum(peso) FROM gold.pesos_ranking WHERE vertical = 'academia'").fetchone()[0]
    assert soma == 1


def test_seed_nao_sobrescreve_ajuste_feito_no_banco(conn_teste):
    conn_teste.execute("UPDATE gold.pesos_ranking SET peso = 0.1000 WHERE criterio = 'populacao'")
    conn_teste.execute(ARQUIVO_SEED.read_text(encoding="utf-8"))
    peso = conn_teste.execute("SELECT peso FROM gold.pesos_ranking WHERE criterio = 'populacao'").fetchone()[0]
    assert peso == Decimal("0.1000")
    assert conn_teste.execute("SELECT count(*) FROM gold.pesos_ranking").fetchone()[0] == 4


def test_seed_da_faixa_e_ajuste_preservado(conn_teste):
    ler = "SELECT vertical, pop_min, pop_max FROM gold.faixa_ranking"
    assert conn_teste.execute(ler).fetchall() == [("academia", 100000, 500000)]
    conn_teste.execute("UPDATE gold.faixa_ranking SET pop_max = 400000")
    conn_teste.execute(ARQUIVO_FAIXA.read_text(encoding="utf-8"))
    assert conn_teste.execute(ler).fetchall() == [("academia", 100000, 400000)]


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO gold.faixa_ranking VALUES ('x', 500000, 100000)",
        "INSERT INTO gold.faixa_ranking VALUES ('x', -1, 100000)",
        "INSERT INTO gold.pesos_ranking VALUES ('academia', 'inexistente', 0.1)",
        "INSERT INTO gold.pesos_ranking VALUES ('x', 'populacao', 1.5)",
        "INSERT INTO gold.pesos_ranking VALUES ('x', 'populacao', -0.1)",
        "INSERT INTO gold.ranking_expansao (recorte_tipo, recorte, municipio_id) VALUES ('pais', 'BR', '3100104')",
        "INSERT INTO gold.termometro_sinal (indicador) VALUES ('euro')",
        "INSERT INTO gold.termometro_sinal (indicador, unidade_variacao) VALUES ('selic', 'pp')",
        "INSERT INTO gold.termometro_sinal (indicador, sinal) VALUES ('selic', 'Favorável')",
        "INSERT INTO gold.termometro_veredito (data_referencia, veredito) VALUES ('2026-12-03', 'Comprar')",
    ],
)
def test_checks_recusam_dominio_invalido(conn_teste, sql):
    with pytest.raises(psycopg.errors.CheckViolation), conn_teste.transaction():
        conn_teste.execute(sql)


def test_checks_aceitam_dominios_da_spec(conn_teste):
    conn_teste.execute("INSERT INTO gold.ranking_expansao (recorte_tipo, recorte, municipio_id) VALUES ('uf', 'SE', '2800308')")
    for ind, un, sinal in (("selic", "p.p.", "favoravel"), ("ipca_12m", "p.p.", "neutro"), ("dolar", "%", "desfavoravel")):
        conn_teste.execute(
            "INSERT INTO gold.termometro_sinal (indicador, unidade_variacao, sinal) VALUES (%s, %s, %s)",
            (ind, un, sinal),
        )
    for i, v in enumerate(("Expandir agora", "Expandir com cautela", "Esperar")):
        conn_teste.execute(
            "INSERT INTO gold.termometro_veredito (data_referencia, veredito) VALUES (DATE '2026-12-01' + %s, %s)",
            (i, v),
        )


def test_pk_duplicada_em_ranking_e_recusada(conn_teste):
    sql = "INSERT INTO gold.ranking_expansao (recorte_tipo, recorte, municipio_id) VALUES ('uf', 'MG', '3100104')"
    conn_teste.execute(sql)
    with pytest.raises(psycopg.errors.UniqueViolation), conn_teste.transaction():
        conn_teste.execute(sql)
