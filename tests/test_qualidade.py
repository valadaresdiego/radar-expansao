"""Testes das checagens de qualidade da silver (issue #16, spec.md §6.4 e §11).

Rodam contra TEST_DB_URL (nunca produção), numa transação desfeita no fim. O cenário
consistente usa as fixtures reais do IBGE (MG e Boa Esperança do Norte/MT; IPCA 63 e 2265),
27 UFs e 5 regiões completas na silver e uma Selic/dólar sintéticos até hoje (as fixtures do
BCB são de datas fixas e a checagem de lacuna olha o último ano até a data de referência,
``DATA_REFERENCIA``, passada como ``radar.data_referencia``).
Cada teste de falha estraga um ponto desse cenário direto na silver.
"""

import pytest

from src import db, pipeline
from src.transformacao import runner
from tests.apoio import (
    BOA_ESPERANCA,
    DATA_REFERENCIA,
    carregar_macro,
    carregar_silver_ibge,
    conectar_teste,
    ler_fixture,
    nova_execucao,
)

pytestmark = pytest.mark.integracao

BLOQUEANTES = {
    "municipios_igual_api",
    "ufs_27",
    "regioes_5",
    "codigos_coerentes",
    "pk_sem_duplicata",
    "valor_positivo",
    "calendario_cobre_fatos",
}
ALERTAS = {
    "cobertura_populacao",
    "serie_bcb_sem_lacuna",
    "ipca_sem_mes_faltando",
    "particao_municipios_completos",
}
UFS_DO_BRASIL = [
    11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 28, 29,
    31, 32, 33, 35, 41, 42, 43, 50, 51, 52, 53,
]  # fmt: skip


def rodar_checagens(conn, execucao_id=None) -> dict:
    """Roda ``90_qualidade/silver_*`` e devolve ``{checagem: (camada, bloqueante, passou, detalhe)}``."""
    params = {"data_referencia": DATA_REFERENCIA}
    if execucao_id:
        params["execucao_id"] = execucao_id
    runner.executar_pasta(conn, "90_qualidade", params, prefixo="silver_")
    if not execucao_id:
        return {}
    linhas = conn.execute(
        "SELECT checagem, camada, bloqueante, passou, detalhe FROM ops.checagem_qualidade"
        " WHERE execucao_id = %s",
        (execucao_id,),
    ).fetchall()
    return {l[0]: l[1:] for l in linhas}


def passou(resultado, checagem) -> bool:
    return resultado[checagem][2]


def montar_silver_ok(conn_teste) -> None:
    """Silver consistente: IBGE real, 27 UFs, 5 regiões e BCB diário (dias úteis) até a data de referência."""
    carregar_silver_ibge(conn_teste, *(ler_fixture(n) for n in (
        "ibge_6579_mg", "ibge_6579_5101837", "ibge_4709_mg", "ibge_5938_mg")))
    carregar_macro(conn_teste)
    for regiao_id in range(1, 6):
        conn_teste.execute(
            "INSERT INTO silver.dim_regiao (regiao_id, sigla, nome) VALUES (%s, %s, %s)"
            " ON CONFLICT DO NOTHING",
            (regiao_id, f"R{regiao_id}", f"Região {regiao_id}"),
        )
    for uf_id in UFS_DO_BRASIL:
        conn_teste.execute(
            "INSERT INTO silver.dim_uf (uf_id, sigla, nome, regiao_id) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT DO NOTHING",
            (uf_id, str(uf_id), f"UF {uf_id}", uf_id // 10),
        )
    # As fixtures do IPCA são recortes (2026-01..10 e 2020-01..12): completa os meses até 2026-10.
    conn_teste.execute(
        """
        INSERT INTO silver.fato_indicador_macro (indicador, data, valor)
        SELECT i.indicador, g::date, 0.5
        FROM silver.dim_indicador AS i
        CROSS JOIN LATERAL generate_series(i.data_inicio_carga, DATE '2026-10-01', INTERVAL '1 month') AS g
        WHERE i.escopo = 'macro' AND i.periodicidade = 'mensal'
        ON CONFLICT (indicador, data) DO NOTHING
        """
    )
    conn_teste.execute(
        """
        INSERT INTO silver.fato_indicador_macro (indicador, data, valor)
        SELECT i.indicador, c.data, 1
        FROM silver.dim_indicador AS i
        JOIN silver.dim_calendario AS c ON c.dia_util
         AND c.data BETWEEN %(ref)s::date - 400 AND %(ref)s::date
        WHERE i.serie_sgs IS NOT NULL
        ON CONFLICT (indicador, data) DO UPDATE SET valor = EXCLUDED.valor
        """,
        {"ref": DATA_REFERENCIA},
    )


@pytest.fixture(scope="module")
def conn_modulo(banco_teste):
    """Cenário ``silver_ok`` montado uma vez por módulo, numa transação que só se desfaz no fim."""
    with conectar_teste(banco_teste) as conn, conn.transaction(force_rollback=True):
        if conn.execute("SELECT count(*) FROM silver.dim_municipio").fetchone()[0]:
            pytest.skip("silver.dim_municipio do banco de teste não está vazia")
        montar_silver_ok(conn)
        yield conn


@pytest.fixture
def conn_cenario(conn_modulo):
    """Isolamento por teste: savepoint sobre o cenário do módulo, desfeito no fim."""
    with conn_modulo.transaction(force_rollback=True):
        yield conn_modulo


@pytest.fixture
def silver_ok(conn_cenario):
    return nova_execucao(conn_cenario)


def test_cenario_consistente_passa_em_tudo(conn_cenario, silver_ok):
    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert {k: v[2] for k, v in resultado.items() if not v[2]} == {}, resultado
    assert set(resultado) == BLOQUEANTES | ALERTAS


def test_uma_linha_por_checagem_com_camada_e_bloqueante(conn_cenario, silver_ok):
    rodar_checagens(conn_cenario, silver_ok)

    linhas = conn_cenario.execute(
        "SELECT checagem, camada, bloqueante FROM ops.checagem_qualidade WHERE execucao_id = %s",
        (silver_ok,),
    ).fetchall()

    assert len(linhas) == len(BLOQUEANTES) + len(ALERTAS)
    assert {l[0] for l in linhas} == BLOQUEANTES | ALERTAS
    assert {l[0] for l in linhas if l[2]} == BLOQUEANTES
    camadas = {l[0]: l[1] for l in linhas}
    assert camadas["particao_municipios_completos"] == "bronze"
    assert {camadas[c] for c in BLOQUEANTES | ALERTAS - {"particao_municipios_completos"}} == {"silver"}


def test_tolerancia_do_6_4_vale_para_municipio_sem_dado_no_periodo(conn_cenario, silver_ok):
    resultado = rodar_checagens(conn_cenario, silver_ok)

    detalhe = resultado["particao_municipios_completos"][3]
    assert passou(resultado, "particao_municipios_completos")
    assert "2 ausência(s) tolerada(s)" in detalhe  # 5101837 fora da 4709 e da 5938


def test_sem_execucao_id_nao_grava_nada(conn_cenario, silver_ok):
    # set_config(..., true) dura até o fim da transação, e o conn_cenario é uma só: limpa o que a fixture deixou.
    conn_cenario.execute("SELECT set_config('radar.execucao_id', '', true)")
    antes = conn_cenario.execute("SELECT count(*) FROM ops.checagem_qualidade").fetchone()[0]

    rodar_checagens(conn_cenario)  # sem parâmetro: não pode dar erro

    depois = conn_cenario.execute("SELECT count(*) FROM ops.checagem_qualidade").fetchone()[0]
    assert depois == antes


def test_silver_vazia_nao_quebra_e_as_checagens_de_contagem_falham(conn_teste):
    resultado = rodar_checagens(conn_teste, nova_execucao(conn_teste))

    assert set(resultado) == BLOQUEANTES | ALERTAS
    falharam = {c for c, v in resultado.items() if not v[2]}
    assert falharam == {
        "municipios_igual_api", "ufs_27", "regioes_5", "calendario_cobre_fatos",
        *ALERTAS,
    }  # fmt: skip
    assert {"codigos_coerentes", "pk_sem_duplicata", "valor_positivo"} <= set(resultado) - falharam


# --- bloqueantes -----------------------------------------------------------------


def test_populacao_zero_reprova_valor_positivo(conn_cenario, silver_ok):
    conn_cenario.execute(
        "UPDATE silver.fato_indicador_municipal SET valor = 0"
        " WHERE municipio_id = %s AND indicador = 'populacao_estimada' AND ano = 2025",
        (BOA_ESPERANCA,),
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "valor_positivo")
    assert BOA_ESPERANCA + "/2025/populacao_estimada" in resultado["valor_positivo"][3]
    assert resultado["valor_positivo"][1] is True  # bloqueante


def test_pib_negativo_reprova_valor_positivo(conn_cenario, silver_ok):
    conn_cenario.execute(
        "UPDATE silver.fato_indicador_municipal SET valor = -1 WHERE indicador = 'pib'"
        " AND municipio_id = (SELECT min(municipio_id) FROM silver.dim_municipio)"
    )

    assert not passou(rodar_checagens(conn_cenario, silver_ok), "valor_positivo")


def test_valor_nulo_nao_reprova_valor_positivo(conn_cenario, silver_ok):
    # Boa Esperança do Norte tem populacao_estimada 2024 NULL (fixture real).
    assert passou(rodar_checagens(conn_cenario, silver_ok), "valor_positivo")


def test_municipio_a_mais_na_silver_reprova_contagem_da_api(conn_cenario, silver_ok):
    conn_cenario.execute(
        "INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES ('3199999', 'Fantasma', 31)"
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "municipios_igual_api")
    assert "855" in resultado["municipios_igual_api"][3] and "854" in resultado["municipios_igual_api"][3]


def test_uf_faltando_reprova(conn_cenario, silver_ok):
    conn_cenario.execute("DELETE FROM silver.dim_uf WHERE uf_id = 11")

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "ufs_27")
    assert "26" in resultado["ufs_27"][3]


def test_regiao_faltando_reprova(conn_cenario, silver_ok):
    conn_cenario.execute("DELETE FROM silver.dim_uf WHERE regiao_id = 1")
    conn_cenario.execute("DELETE FROM silver.dim_regiao WHERE regiao_id = 1")

    assert not passou(rodar_checagens(conn_cenario, silver_ok), "regioes_5")


def test_codigo_incoerente_com_a_uf_reprova(conn_cenario, silver_ok):
    conn_cenario.execute("UPDATE silver.dim_municipio SET uf_id = 51 WHERE municipio_id = '3100104'")

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "codigos_coerentes")
    assert "3100104" in resultado["codigos_coerentes"][3]


def test_regiao_da_uf_incoerente_com_o_codigo_reprova(conn_cenario, silver_ok):
    conn_cenario.execute("UPDATE silver.dim_uf SET regiao_id = 1 WHERE uf_id = 31")

    assert not passou(rodar_checagens(conn_cenario, silver_ok), "codigos_coerentes")


def test_pk_duplicada_reprova(conn_cenario, silver_ok):
    # A PK impede o duplicado; dentro da transação do teste dá para tirá-la e conferir a contagem.
    conn_cenario.execute("ALTER TABLE silver.fato_indicador_macro DROP CONSTRAINT fato_indicador_macro_pkey")
    conn_cenario.execute(
        "INSERT INTO silver.fato_indicador_macro (indicador, data, valor)"
        " SELECT indicador, data, valor FROM silver.fato_indicador_macro LIMIT 1"
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "pk_sem_duplicata")
    assert "fato_indicador_macro (1)" in resultado["pk_sem_duplicata"][3]


def test_calendario_que_nao_comeca_em_2001_reprova(conn_cenario, silver_ok):
    conn_cenario.execute("DELETE FROM silver.dim_calendario WHERE data = DATE '2001-01-01'")

    assert not passou(rodar_checagens(conn_cenario, silver_ok), "calendario_cobre_fatos")


# --- não bloqueantes -------------------------------------------------------------


def test_cobertura_de_populacao_abaixo_de_99_9_por_cento_alerta(conn_cenario, silver_ok):
    conn_cenario.execute(
        """
        UPDATE silver.fato_indicador_municipal SET valor = NULL
        WHERE indicador = 'populacao_estimada'
          AND ano = (SELECT max(ano) FROM silver.fato_indicador_municipal WHERE indicador = 'populacao_estimada')
          AND municipio_id IN (SELECT municipio_id FROM silver.dim_municipio ORDER BY municipio_id LIMIT 2)
        """
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "cobertura_populacao")
    assert resultado["cobertura_populacao"][1] is False  # não bloqueante


def test_lacuna_de_mais_de_5_dias_uteis_na_serie_bcb_alerta(conn_cenario, silver_ok):
    conn_cenario.execute(
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'selic_meta'"
        " AND data BETWEEN %(ref)s::date - 30 AND %(ref)s::date - 10",
        {"ref": DATA_REFERENCIA},
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "serie_bcb_sem_lacuna")
    assert "selic_meta" in resultado["serie_bcb_sem_lacuna"][3]
    assert "dolar" not in resultado["serie_bcb_sem_lacuna"][3]


def apagar_selic_em_torno_do_carnaval(conn):
    """Sem cotação de 13 a 20/02/2026: sexta, Carnaval (16 e 17, feriados), quarta, quinta e sexta."""
    conn.execute(
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'selic_meta'"
        " AND data BETWEEN DATE '2026-02-13' AND DATE '2026-02-20'"
    )


def test_carnaval_nao_conta_como_lacuna_na_serie_bcb(conn_cenario, silver_ok):
    apagar_selic_em_torno_do_carnaval(conn_cenario)

    assert passou(rodar_checagens(conn_cenario, silver_ok), "serie_bcb_sem_lacuna")


def test_mesmo_buraco_do_carnaval_alertaria_sem_a_regra_de_feriados(conn_cenario, silver_ok):
    apagar_selic_em_torno_do_carnaval(conn_cenario)
    # Calendário antigo: Carnaval vira dia útil, o buraco passa a ter 6 dias úteis (> 5).
    conn_cenario.execute(
        "UPDATE silver.dim_calendario SET dia_util = true, feriado = NULL"
        " WHERE data IN (DATE '2026-02-16', DATE '2026-02-17')"
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "serie_bcb_sem_lacuna")
    assert "selic_meta" in resultado["serie_bcb_sem_lacuna"][3]


def test_serie_bcb_parada_ate_hoje_alerta(conn_cenario, silver_ok):
    conn_cenario.execute(
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'dolar' AND data > %s::date - 15",
        (DATA_REFERENCIA,),
    )

    assert not passou(rodar_checagens(conn_cenario, silver_ok), "serie_bcb_sem_lacuna")


def test_mes_faltando_no_ipca_alerta(conn_cenario, silver_ok):
    conn_cenario.execute(
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'ipca_mensal' AND data = DATE '2022-06-01'"
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "ipca_sem_mes_faltando")
    assert "ipca_mensal: 1 mês(es) faltando (2022-06)" in resultado["ipca_sem_mes_faltando"][3]


def test_tolerancia_ignora_linhas_com_valor_nulo_antes_do_ultimo_ano(conn_cenario, silver_ok):
    # Caso real de produção (issue #98): a 6579 devolve 5101837 desde 2001 com "..." antes de 2024,
    # o que vira linhas com valor NULL na silver. Linha sem valor não é dado: a ausência continua tolerada.
    conn_cenario.execute(
        "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
        " SELECT %s, ano, 'populacao_estimada', NULL FROM generate_series(2001, 2021) AS ano"
        " ON CONFLICT (municipio_id, ano, indicador) DO NOTHING",
        (BOA_ESPERANCA,),
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert passou(resultado, "particao_municipios_completos"), resultado["particao_municipios_completos"][3]
    assert "2 ausência(s) tolerada(s)" in resultado["particao_municipios_completos"][3]


def test_municipio_ausente_da_resposta_com_dado_antigo_alerta(conn_cenario, silver_ok):
    # Existe na dimensão e tem dado até o último ano do agregado, mas nenhuma partição o devolveu.
    conn_cenario.execute(
        "INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES ('3199999', 'Sumido', 31)"
    )
    conn_cenario.execute(
        "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
        " VALUES ('3199999', 2020, 'populacao_estimada', 10)"
    )

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "particao_municipios_completos")
    detalhe = resultado["particao_municipios_completos"][3]
    assert "3199999" in detalhe and "/UF 31" in detalhe


def test_detalhe_tem_tamanho_limitado(conn_cenario, silver_ok):
    conn_cenario.execute("UPDATE silver.fato_indicador_municipal SET valor = 0 WHERE indicador = 'pib'")

    resultado = rodar_checagens(conn_cenario, silver_ok)

    assert not passou(resultado, "valor_positivo")
    assert len(resultado["valor_positivo"][3]) <= 500


# --- efeito no pipeline ----------------------------------------------------------


@pytest.fixture
def pastas_com_gold_marcada(tmp_path, monkeypatch):
    """``sql/`` temporário: as checagens reais da silver e uma gold que só marca que rodou."""
    (tmp_path / "10_silver").mkdir()  # a silver já está montada pelo cenário
    qualidade = tmp_path / "90_qualidade"
    qualidade.mkdir()
    for arquivo in runner.listar_arquivos("90_qualidade", "silver_"):
        (qualidade / arquivo.name).write_text(arquivo.read_text(encoding="utf-8"), encoding="utf-8")
    gold = tmp_path / "20_gold"
    gold.mkdir()
    (gold / "01_marca.sql").write_text(
        "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'gold', 'gold_rodou', false, true);",
        encoding="utf-8",
    )
    monkeypatch.setattr(runner, "PASTA_SQL", tmp_path)


def gold_rodou(conn, execucao_id) -> bool:
    return bool(
        conn.execute(
            "SELECT count(*) FROM ops.checagem_qualidade WHERE execucao_id = %s AND checagem = 'gold_rodou'",
            (execucao_id,),
        ).fetchone()[0]
    )


def test_populacao_zero_bloqueia_a_gold(conn_cenario, silver_ok, pastas_com_gold_marcada):
    conn_cenario.execute(
        "UPDATE silver.fato_indicador_municipal SET valor = 0"
        " WHERE municipio_id = %s AND indicador = 'populacao_estimada' AND ano = 2025",
        (BOA_ESPERANCA,),
    )

    bloqueada = pipeline.executar_transformacao(conn_cenario, silver_ok)

    assert bloqueada is True
    assert db.contar_checagens_bloqueantes_falhas(conn_cenario, silver_ok, "silver") == 1
    assert not gold_rodou(conn_cenario, silver_ok)


def test_silver_consistente_deixa_a_gold_rodar(conn_cenario, silver_ok, pastas_com_gold_marcada):
    bloqueada = pipeline.executar_transformacao(conn_cenario, silver_ok)

    assert bloqueada is False
    assert gold_rodou(conn_cenario, silver_ok)


def test_alerta_nao_bloqueia_a_gold(conn_cenario, silver_ok, pastas_com_gold_marcada):
    conn_cenario.execute(
        "DELETE FROM silver.fato_indicador_macro WHERE indicador = 'ipca_mensal' AND data = DATE '2022-06-01'"
    )

    bloqueada = pipeline.executar_transformacao(conn_cenario, silver_ok)

    assert bloqueada is False
    assert gold_rodou(conn_cenario, silver_ok)
