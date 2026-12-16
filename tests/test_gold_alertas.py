"""Checagens NÃO bloqueantes da gold (issues #55 e #94, spec.md §11): gold_02_alertas.sql.

Rodam contra TEST_DB_URL (nunca produção), numa transação desfeita no fim. A gold é montada sobre a
silver sintética (MG e MT) mais três séries macro sintéticas e a malha de todos os municípios menos
5101837 (criado depois da malha, como na API), com ``radar.data_referencia`` = ``DATA_REFERENCIA``
(nenhum teste lê o relógio). Depois de montada, ``dados_suficientes`` é forçado a verdadeiro para o
caminho feliz; cada teste de falha estraga uma coisa só e confere o ``detalhe``.
"""

import re
from datetime import date
from decimal import Decimal

import pytest

from src import pipeline
from src.transformacao import runner
from tests.apoio import (
    DATA_REFERENCIA,
    MUNICIPIOS,
    SEM_DADOS,
    A,
    B,
    C,
    E,
    carregar_silver_sintetica,
    gravar_fatos,
    nova_execucao,
)

pytestmark = pytest.mark.integracao

ALERTAS = [
    "contexto_macro_mes_corrente",
    "contexto_macro_selic_atual",
    "contexto_macro_sem_lacuna",
    "indicadores_cobertura_dados",
    "indicadores_linhas_igual_dim",
    "malha_cobre_municipios",
    "termometro_datas_proximas",
    "termometro_sinal_coerente",
]
PARAMS = {"data_referencia": DATA_REFERENCIA}
# Selic cai 0,50 p.p. (favorável), dólar sobe 10% (desfavorável), IPCA 12m estável (neutro).
MACRO = {
    "selic_meta": {date(2025, 12, 1): "15.00", date(2026, 12, 2): "14.50"},
    "dolar": {date(2025, 12, 1): "5.00", date(2026, 12, 2): "5.50"},
    "ipca_12m": {date(2026, 7, 1): "5.00", date(2026, 10, 1): "5.10"},
}


def gravar_macro(conn, macro=MACRO) -> None:
    for indicador, pontos in macro.items():
        for data, valor in pontos.items():
            conn.execute(
                "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES (%s, %s, %s)"
                " ON CONFLICT (indicador, data) DO UPDATE SET valor = EXCLUDED.valor",
                (indicador, data, Decimal(valor)),
            )


def gravar_malha_silver(conn, municipios) -> None:
    """Um quadrado qualquer por município em silver.dim_malha_municipio (a gold copia de lá)."""
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO silver.dim_malha_municipio (municipio_id, geometria)"
            " VALUES (%s, '{\"type\": \"Polygon\", \"coordinates\": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}')",
            [(m,) for m in municipios],
        )


def reconstruir(conn) -> None:
    runner.executar_pasta(conn, "20_gold", PARAMS)


def rodar(conn, params=PARAMS) -> dict:
    return {r.checagem: r for r in runner.coletar_checagens(conn, "90_qualidade", "gold_02_", params)}


def montar_gold_saudavel(conn):
    gravar_macro(conn)
    # Como na API: 5101837 (sem valor até 2022, ano do Censo) não tem polígono; os outros têm.
    gravar_malha_silver(conn, [m for m, _, _ in MUNICIPIOS if m != SEM_DADOS])
    reconstruir(conn)
    # A silver sintética tem municípios sem dados de propósito (outros testes); aqui todos são suficientes.
    conn.execute("UPDATE gold.indicadores_municipio SET dados_suficientes = true, motivo_exclusao = NULL")
    return conn


CENARIOS = {"silver_sintetica": carregar_silver_sintetica, "gold_saudavel": montar_gold_saudavel}


@pytest.fixture
def conn_teste(pilha_de_cenarios, request):
    """Uma conexão para o módulo: os cenários que o teste pede, mais um savepoint só dele."""
    with pilha_de_cenarios.isolar(CENARIOS, request.fixturenames) as conn:
        yield conn


@pytest.fixture
def silver_sintetica(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("silver_sintetica")


@pytest.fixture
def gold_saudavel(silver_sintetica, pilha_de_cenarios):
    return pilha_de_cenarios.valor("gold_saudavel")


def reprovadas(resultados: dict) -> dict[str, str]:
    return {c: r.detalhe for c, r in resultados.items() if not r.passou}


# --- caminho feliz e contrato -----------------------------------------------------------------


def test_caminho_feliz_uma_linha_por_checagem_e_todas_passam(gold_saudavel):
    resultados = rodar(gold_saudavel)

    assert sorted(resultados) == ALERTAS
    assert reprovadas(resultados) == {}
    assert all(r.bloqueante is False for r in resultados.values())
    assert all(len(r.detalhe) <= 500 for r in resultados.values())
    assert resultados["indicadores_cobertura_dados"].detalhe == "5 de 5 municípios com dados_suficientes (100,00%; mínimo 99,9%)"
    assert resultados["termometro_datas_proximas"].detalhe.startswith("diferença de 62 dia(s) entre 2026-10-01 e 2026-12-02")
    assert resultados["malha_cobre_municipios"].detalhe == (
        "4 de 5 municípios com malha; 1 ausência(s) tolerada(s) por município sem valor até o último ano"
        " de algum agregado municipal: 5101837"
    )


def test_checagens_nao_gravam_nada(gold_saudavel):
    antes = gold_saudavel.execute("SELECT count(*) FROM ops.checagem_qualidade").fetchone()[0]

    rodar(gold_saudavel)

    assert gold_saudavel.execute("SELECT count(*) FROM ops.checagem_qualidade").fetchone()[0] == antes


def test_sem_parametro_o_mes_corrente_e_o_do_relogio(gold_saudavel):
    """Sem ``data_referencia`` o SQL cai em ``current_date``: com a gold até dez/2026 só passa em dez/2026."""
    resultado = rodar(gold_saudavel, {"data_referencia": ""})["contexto_macro_mes_corrente"]

    mes_do_banco = gold_saudavel.execute("SELECT date_trunc('month', current_date)::date").fetchone()[0]
    assert resultado.detalhe.startswith(f"mês corrente {mes_do_banco};")


def test_sql_nao_usa_current_date_sem_parametro():
    sql = (runner.PASTA_SQL / "90_qualidade" / "gold_02_alertas.sql").read_text(encoding="utf-8")

    codigo = chr(10).join(l for l in sql.splitlines() if not l.lstrip().startswith("--"))
    assert codigo.count("current_date") == 1  # só o fallback do coalesce
    assert "radar.data_referencia" in sql


# --- indicadores_municipio --------------------------------------------------------------------


def test_linha_a_menos_em_indicadores_reprova(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.indicadores_municipio WHERE municipio_id = '3100001'")

    resultados = rodar(gold_saudavel)

    assert reprovadas(resultados)["indicadores_linhas_igual_dim"] == (
        "gold.indicadores_municipio tem 4 linha(s); silver.dim_municipio tem 5"
    )


def test_cobertura_abaixo_de_99_9_reprova_e_lista_os_municipios(gold_saudavel):
    gold_saudavel.execute("UPDATE gold.indicadores_municipio SET dados_suficientes = false WHERE municipio_id IN ('3100001', '5101837')")

    detalhe = reprovadas(rodar(gold_saudavel))["indicadores_cobertura_dados"]

    assert detalhe == "3 de 5 municípios com dados_suficientes (60,00%; mínimo 99,9%); sem dados: 3100001, 5101837"


def test_cobertura_no_limite_passa_e_abaixo_reprova(gold_saudavel):
    """1 município sem dados em 1.000 → 99,9% passa; em 999 → 99,89% reprova (denominador = todas as linhas)."""
    conn = gold_saudavel
    conn.execute("DELETE FROM gold.indicadores_municipio")
    for total, passa in ((1000, True), (999, False)):
        conn.execute("DELETE FROM gold.indicadores_municipio")
        conn.execute(
            "INSERT INTO gold.indicadores_municipio (municipio_id, nome, dados_suficientes)"
            " SELECT lpad(g::text, 7, '0'), 'm' || g, g > 1 FROM generate_series(1, %s) AS g",
            (total,),
        )
        assert rodar(conn)["indicadores_cobertura_dados"].passou is passa, total


def test_indicadores_vazia_reprova_as_duas(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.indicadores_municipio")

    falhas = reprovadas(rodar(gold_saudavel))

    assert falhas["indicadores_cobertura_dados"] == "gold.indicadores_municipio vazia"
    assert "indicadores_linhas_igual_dim" in falhas


# --- malha_municipio (issue #94) ---------------------------------------------------------------


def test_uf_inteira_sem_malha_reprova_e_lista_os_codigos_da_uf(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.malha_municipio WHERE uf_sigla = 'MG'")

    detalhe = reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"]

    assert detalhe == f"1 de 5 municípios com malha; 1 UF(s) divergente(s): MG faltam 3 ({A}, {B}, {C}); 1 ausência(s) tolerada(s)"


def test_municipio_antigo_sem_malha_reprova_e_o_recente_continua_tolerado(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.malha_municipio WHERE municipio_id = %s", (E,))

    detalhe = reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"]

    assert detalhe == f"3 de 5 municípios com malha; 1 UF(s) divergente(s): MT faltam 1 ({E}); 1 ausência(s) tolerada(s)"


def test_municipio_com_valor_antigo_nao_e_tolerado(gold_saudavel):
    """A tolerância vem dos dados (§6.4): com população em 2020, 5101837 já existia e devia ter malha."""
    gravar_fatos(gold_saudavel, [(SEM_DADOS, 2020, "populacao_estimada", 4000)])

    detalhe = reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"]

    assert detalhe == f"4 de 5 municípios com malha; 1 UF(s) divergente(s): MT faltam 1 ({SEM_DADOS})"


def test_valor_nulo_antigo_nao_conta_como_dado(gold_saudavel):
    """A 6579 devolve "..." (NULL) para anos em que o município não existia (issue #98)."""
    gravar_fatos(gold_saudavel, [(SEM_DADOS, 2020, "populacao_estimada", None)])

    assert rodar(gold_saudavel)["malha_cobre_municipios"].passou is True


def test_sem_fatos_municipais_nada_e_tolerado(gold_saudavel):
    gold_saudavel.execute("DELETE FROM silver.fato_indicador_municipal")

    detalhe = reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"]

    assert detalhe == f"4 de 5 municípios com malha; 1 UF(s) divergente(s): MT faltam 1 ({SEM_DADOS})"


def test_malha_com_municipio_fora_do_cadastro_reprova(gold_saudavel):
    gold_saudavel.execute(
        "INSERT INTO gold.malha_municipio (municipio_id, nome, uf_sigla, regiao_sigla, geometria)"
        " VALUES ('3199999', 'Fantasma', 'MG', 'SE', '{}')"
    )

    detalhe = reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"]

    assert detalhe == "4 de 5 municípios com malha; 1 UF(s) divergente(s): MG sobram 1 (3199999); 1 ausência(s) tolerada(s)"


def test_detalhe_lista_ate_5_codigos_por_uf(gold_saudavel):
    """Sete municípios de MG com população em 2020 (não são recentes) e sem malha."""
    novos = [f"31000{n}" for n in range(10, 17)]
    with gold_saudavel.cursor() as cur:
        cur.executemany("INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES (%s, %s, 31)", [(m, m) for m in novos])
        cur.executemany(
            "INSERT INTO gold.indicadores_municipio (municipio_id, nome, uf_sigla, dados_suficientes) VALUES (%s, %s, 'MG', true)",
            [(m, m) for m in novos],
        )
    gravar_fatos(gold_saudavel, [(m, 2020, "populacao_estimada", 1000) for m in novos])

    detalhe = reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"]

    assert detalhe == (
        "4 de 12 municípios com malha; 1 UF(s) divergente(s): "
        "MG faltam 7 (3100010, 3100011, 3100012, 3100013, 3100014 (+2)); 1 ausência(s) tolerada(s)"
    )


def test_malha_vazia_reprova(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.malha_municipio")

    assert reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"] == "gold.malha_municipio vazia"


def test_indicadores_vazia_reprova_a_malha(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.indicadores_municipio")

    assert reprovadas(rodar(gold_saudavel))["malha_cobre_municipios"] == "gold.indicadores_municipio vazia"


# --- contexto_macro ---------------------------------------------------------------------------


def test_mes_faltando_no_meio_reprova(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.contexto_macro WHERE mes IN ('2024-05-01', '2024-06-01')")

    detalhe = reprovadas(rodar(gold_saudavel))["contexto_macro_sem_lacuna"]

    assert detalhe == "meses faltando entre 2020-01-01 e 2026-12-01: 2024-05-01, 2024-06-01"


def test_mes_corrente_ausente_reprova(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.contexto_macro WHERE mes = '2026-12-01'")

    falhas = reprovadas(rodar(gold_saudavel))

    assert falhas["contexto_macro_mes_corrente"] == "mês corrente 2026-12-01; último mês de contexto_macro: 2026-11-01"
    assert "contexto_macro_sem_lacuna" not in falhas  # sem o último mês não há lacuna interna


def test_mes_corrente_segue_a_data_de_referencia(gold_saudavel):
    resultado = rodar(gold_saudavel, {"data_referencia": "2027-02-10"})["contexto_macro_mes_corrente"]

    assert resultado.passou is False
    assert resultado.detalhe.startswith("mês corrente 2027-02-01;")


def test_selic_nula_no_ultimo_mes_reprova(gold_saudavel):
    gold_saudavel.execute("UPDATE gold.contexto_macro SET selic_meta = NULL WHERE mes = '2026-12-01'")

    detalhe = reprovadas(rodar(gold_saudavel))["contexto_macro_selic_atual"]

    assert detalhe == "selic_meta em 2026-12-01: NULL"


def test_contexto_macro_vazio_reprova_as_tres(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.contexto_macro")

    falhas = reprovadas(rodar(gold_saudavel))

    assert falhas["contexto_macro_sem_lacuna"] == "gold.contexto_macro vazia"
    assert falhas["contexto_macro_selic_atual"] == "gold.contexto_macro vazia"
    assert falhas["contexto_macro_mes_corrente"].endswith("nenhum (tabela vazia)")


# --- termometro_sinal -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("update", "esperado"),
    [
        ("SET variacao = 1 WHERE indicador = 'selic'", "selic (sinal favoravel, variacao 1"),
        ("SET variacao = -1 WHERE indicador = 'dolar'", "dolar (sinal desfavoravel, variacao -1"),
        ("SET variacao = NULL WHERE indicador = 'ipca_12m'", "ipca_12m (sinal neutro, variacao NULL)"),
        ("SET sinal = NULL WHERE indicador = 'dolar'", "dolar (sinal NULL, variacao 10"),
    ],
)
def test_sinal_incoerente_com_a_variacao_reprova(gold_saudavel, update, esperado):
    gold_saudavel.execute(f"UPDATE gold.termometro_sinal {update}")

    detalhe = reprovadas(rodar(gold_saudavel))["termometro_sinal_coerente"]

    assert detalhe.startswith("sinal incoerente com a variação: ") and esperado in detalhe


def test_sinal_sem_dado_e_coerente(gold_saudavel):
    """Sem dado (sinal e variação NULL) é coerente: quem avisa é a checagem de datas."""
    gold_saudavel.execute(
        "UPDATE gold.termometro_sinal SET sinal = NULL, variacao = NULL, data_referencia = NULL WHERE indicador = 'ipca_12m'"
    )

    falhas = reprovadas(rodar(gold_saudavel))

    assert "termometro_sinal_coerente" not in falhas
    assert falhas["termometro_datas_proximas"] == "sinal sem data_referencia: dolar 2026-12-02, ipca_12m sem data, selic 2026-12-02"


def test_sinais_do_pipeline_sao_coerentes_com_a_regra_do_termometro(gold_saudavel):
    """A checagem só confere o sinal da variação; o limite exato é o de 04_termometro.sql (tests/test_termometro.py)."""
    sinais = dict(gold_saudavel.execute("SELECT indicador, sinal FROM gold.termometro_sinal").fetchall())

    assert sinais == {"selic": "favoravel", "dolar": "desfavoravel", "ipca_12m": "neutro"}
    assert rodar(gold_saudavel)["termometro_sinal_coerente"].detalhe == "3 sinais coerentes com a variação"


def test_ipca_no_atraso_normal_nao_dispara(gold_saudavel):
    """O IPCA do mês M (dia 1) sai por volta do dia 10 de M+1. No pior dia normal (dia 9) o último
    IPCA é o de M-1, uns 70 dias atrás: abaixo do limite de 80."""
    gold_saudavel.execute("UPDATE gold.termometro_sinal SET data_referencia = '2026-09-22' WHERE indicador = 'ipca_12m'")

    resultado = rodar(gold_saudavel)["termometro_datas_proximas"]

    assert resultado.passou is True, resultado.detalhe  # 71 dias entre 2026-09-22 e 2026-12-02


def test_ipca_com_um_mes_a_mais_de_atraso_reprova(gold_saudavel):
    gold_saudavel.execute("UPDATE gold.termometro_sinal SET data_referencia = '2026-09-01' WHERE indicador = 'ipca_12m'")

    resultado = rodar(gold_saudavel)["termometro_datas_proximas"]

    assert resultado.passou is False
    assert resultado.detalhe == (
        "diferença de 92 dia(s) entre 2026-09-01 e 2026-12-02 (máximo 80): "
        "dolar 2026-12-02, ipca_12m 2026-09-01, selic 2026-12-02"
    )


def test_termometro_vazio_reprova_as_duas(gold_saudavel):
    gold_saudavel.execute("DELETE FROM gold.termometro_sinal")

    falhas = reprovadas(rodar(gold_saudavel))

    assert falhas["termometro_sinal_coerente"] == "gold.termometro_sinal vazia"
    assert falhas["termometro_datas_proximas"] == "gold.termometro_sinal vazia"


# --- limiares: o SQL das checagens não pode divergir do documentado ---------------------------


def test_limite_de_defasagem_do_sql_e_o_da_spec():
    sql = (runner.PASTA_SQL / "90_qualidade" / "gold_02_alertas.sql").read_text(encoding="utf-8")
    spec = (runner.PASTA_SQL.parents[2] / "spec.md").read_text(encoding="utf-8")

    valores = re.search(r"limites \(cobertura_min_milesimos, defasagem_max_dias\) AS \(\s*VALUES \((\d+), (\d+)\)", sql)

    assert valores and valores.groups() == ("999", "80")
    assert "80 dias" in spec and "99,9%" in spec


# --- não bloqueante não causa ROLLBACK nem 'parcial' ------------------------------------------


def test_reprovacao_nao_bloqueante_mantem_o_commit_e_a_execucao_com_sucesso(silver_sintetica, monkeypatch):
    conn = silver_sintetica
    execucao_id = nova_execucao(conn)  # silver sintética sem macro: várias não bloqueantes reprovam

    assert pipeline.reconstruir_gold(conn, execucao_id) is False  # False = nenhuma bloqueante falhou

    gravadas = {
        c: (b, p)
        for c, b, p in conn.execute(
            "SELECT checagem, bloqueante, passou FROM ops.checagem_qualidade WHERE execucao_id = %s AND camada = 'gold'",
            (execucao_id,),
        )
    }
    assert set(ALERTAS) <= set(gravadas)
    assert len(gravadas) == 4 + len(ALERTAS)  # uma linha por checagem e execução
    nao_bloqueantes_reprovadas = [c for c, (b, p) in gravadas.items() if not b and not p]
    assert "indicadores_cobertura_dados" in nao_bloqueantes_reprovadas
    assert all(p for c, (b, p) in gravadas.items() if b)
    # COMMIT: a gold reconstruída e as etapas dos .sql continuam lá; nenhuma etapa de ROLLBACK
    assert conn.execute("SELECT count(*) FROM gold.indicadores_municipio").fetchone()[0] == 5
    tabelas = {t for (t,) in conn.execute("SELECT tabela FROM ops.execucao_etapa WHERE execucao_id = %s AND camada = 'gold'", (execucao_id,))}
    assert "indicadores_municipio" in tabelas and "transacao_gold" not in tabelas


def test_execucao_completa_com_alerta_da_gold_termina_em_sucesso(silver_sintetica, monkeypatch):
    conn = silver_sintetica

    def so_gold(original):
        def executar(c, pasta, execucao_id, prefixo=""):
            return original(c, pasta, execucao_id, prefixo) if pasta == "20_gold" else []

        return executar

    monkeypatch.setattr(pipeline, "executar_se_existir", so_gold(pipeline.executar_se_existir))
    monkeypatch.setattr(pipeline.db, "contar_checagens_bloqueantes_falhas", lambda *a: 0)
    monkeypatch.setattr(pipeline, "coletar_bcb", lambda *a, **k: 0)

    resultado = pipeline.executar(conn, "bcb", gatilho="manual")

    alertas = conn.execute(
        "SELECT count(*) FROM ops.checagem_qualidade WHERE execucao_id = %s AND camada = 'gold'"
        " AND NOT bloqueante AND NOT passou",
        (resultado.execucao_id,),
    ).fetchone()[0]
    assert alertas > 0
    assert resultado.status == "sucesso"
