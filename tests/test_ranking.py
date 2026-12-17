"""Testes de gold.fn_ranking e gold.ranking_expansao (issue #19, spec.md §3.4, §5.3–§5.5).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.

Linhas sintéticas gravadas direto em gold.indicadores_municipio (a função só lê essa tabela e
gold.pesos_ranking). Pesos do seed: 0,30 / 0,30 / 0,25 / 0,15. Valores conferidos à mão:

- MG (Sudeste), 3 elegíveis → percent_rank 0 / 50 / 100:
    Alfa  pop 300.000 (100)  PIB pc 30.000 (100)  CAGR 1,0 (50)   dinamismo 2,0 (50)
          → 30 + 30 + 12,5 + 7,5 = 80,00, posição 1
    Beta  pop 200.000 (50)   PIB pc 20.000 (50)   CAGR 2,0 (100)  dinamismo 1,0 (0)
          → 15 + 15 + 25 + 0 = 55,00, posição 2
    Gama  pop 100.000 (0)    PIB pc 10.000 (0)    CAGR 0,5 (0)    dinamismo 3,0 (100)
          → 0 + 0 + 0 + 15 = 15,00, posição 3 (100.000 entra: BETWEEN é inclusivo)
  Fora: Grande (600.000), Pequena (99.999) e Sem Dados (dados_suficientes = false).
- SE = Sergipe (Nordeste): Sergipana, única elegível da UF e da região → percentis 100, score 100,00.
- RS: Rio1 (pop maior, PIB pc menor) e Rio2 (o contrário), resto igual → os dois com score 30,00;
  desempata a população: Rio1 em 1º.
- SC: Sc1 e Sc2 idênticos → mesmo score e mesma população; desempata o municipio_id.
- DF: Brasília (2,9 milhões), fora da faixa → recorte DF vazio.
"""

import json
from decimal import Decimal

import psycopg
import pytest

from src.transformacao import runner
from tests.apoio import nova_execucao

pytestmark = pytest.mark.integracao

ARQUIVO_FUNCAO = runner.PASTA_SQL / runner.PASTA_DDL / "09_fn_ranking.sql"
ARQUIVO_RANKING = runner.PASTA_SQL / "20_gold" / "02_ranking_expansao.sql"

ALFA, BETA, GAMA = "3100001", "3100002", "3100003"
GRANDE, PEQUENA, SEM_DADOS = "3100004", "3100005", "3100006"
SERGIPANA = "2800001"
RIO1, RIO2, SC1, SC2 = "4300001", "4300002", "4200001", "4200002"
BRASILIA = "5300108"

# (municipio_id, nome, uf, regiao, populacao, pib_per_capita, cagr_pop_pct, cresc_real_pib_pc_pct, suficiente)
MUNICIPIOS = [
    (ALFA, "Alfa", "MG", "SE", 300000, 30000, 1.0, 2.0, True),
    (BETA, "Beta", "MG", "SE", 200000, 20000, 2.0, 1.0, True),
    (GAMA, "Gama", "MG", "SE", 100000, 10000, 0.5, 3.0, True),
    (GRANDE, "Grande", "MG", "SE", 600000, 40000, 3.0, 4.0, True),
    (PEQUENA, "Pequena", "MG", "SE", 99999, 50000, 4.0, 5.0, True),
    (SEM_DADOS, "Sem Dados", "MG", "SE", 250000, None, 1.5, None, False),
    (SERGIPANA, "Sergipana", "SE", "NE", 150000, 15000, 1.0, 1.0, True),
    (RIO1, "Rio1", "RS", "S", 400000, 10000, 1.0, 1.0, True),
    (RIO2, "Rio2", "RS", "S", 300000, 20000, 1.0, 1.0, True),
    (SC1, "Sc1", "SC", "S", 200000, 20000, 1.0, 1.0, True),
    (SC2, "Sc2", "SC", "S", 200000, 20000, 1.0, 1.0, True),
    (BRASILIA, "Brasília", "DF", "CO", 2900000, 90000, 1.0, 1.0, True),
]

REGIOES = [(1, "N", "Norte"), (2, "NE", "Nordeste"), (3, "SE", "Sudeste"), (4, "S", "Sul"), (5, "CO", "Centro-Oeste")]
UFS = [(28, "SE", "Sergipe", 2), (31, "MG", "Minas Gerais", 3), (42, "SC", "Santa Catarina", 4),
       (43, "RS", "Rio Grande do Sul", 4), (53, "DF", "Distrito Federal", 5)]

COLUNAS_CONTRIB = ("contrib_populacao", "contrib_pib_pc", "contrib_cresc_pop", "contrib_dinamismo")
COLUNAS_PCTL = ("pctl_populacao", "pctl_pib_pc", "pctl_cresc_pop", "pctl_dinamismo")


def ranking(conn, **params) -> list[dict]:
    """``gold.fn_ranking`` com parâmetros nomeados, em lista de dicts na ordem da posição."""
    argumentos = ", ".join(f"{nome} => %({nome})s" for nome in params)
    cur = conn.execute(f"SELECT * FROM gold.fn_ranking({argumentos}) ORDER BY posicao", params)
    nomes = [c.name for c in cur.description]
    return [dict(zip(nomes, linha)) for linha in cur.fetchall()]


def ids(linhas) -> list[str]:
    return [l["municipio_id"] for l in linhas]


@pytest.fixture
def indicadores(conn_teste):
    if conn_teste.execute("SELECT count(*) FROM gold.indicadores_municipio").fetchone()[0]:
        pytest.skip("gold.indicadores_municipio do banco de teste não está vazia")
    with conn_teste.cursor() as cur:
        cur.executemany(
            "INSERT INTO gold.indicadores_municipio (municipio_id, nome, uf_sigla, regiao_sigla, populacao,"
            " pib_per_capita, cagr_pop_pct, cresc_real_pib_pc_pct, dados_suficientes)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            MUNICIPIOS,
        )
    return conn_teste


@pytest.fixture
def dimensoes(indicadores):
    if indicadores.execute("SELECT count(*) FROM silver.dim_uf").fetchone()[0]:
        pytest.skip("silver.dim_uf do banco de teste não está vazia")
    with indicadores.cursor() as cur:
        cur.executemany("INSERT INTO silver.dim_regiao VALUES (%s, %s, %s)", REGIOES)
        cur.executemany("INSERT INTO silver.dim_uf VALUES (%s, %s, %s, %s)", UFS)
    return indicadores


def materializar(conn, execucao_id=None) -> None:
    """Roda só o arquivo do ranking pelo runner, que grava a etapa quando há ``execucao_id``."""
    params = {"execucao_id": execucao_id} if execucao_id else {}
    runner.executar_pasta(conn, "20_gold", params, prefixo="02_")


# --- regra ---------------------------------------------------------------------------------------


def test_valores_calculados_a_mao_em_mg(indicadores):
    linhas = ranking(indicadores, p_uf="MG")

    assert ids(linhas) == [ALFA, BETA, GAMA]
    alfa, beta, gama = linhas
    assert [alfa[c] for c in COLUNAS_PCTL] == [Decimal("100.00"), Decimal("100.00"), Decimal("50.00"), Decimal("50.00")]
    assert [beta[c] for c in COLUNAS_PCTL] == [Decimal("50.00"), Decimal("50.00"), Decimal("100.00"), Decimal("0.00")]
    assert [gama[c] for c in COLUNAS_PCTL] == [Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("100.00")]
    assert [alfa[c] for c in COLUNAS_CONTRIB] == [Decimal("30.00"), Decimal("30.00"), Decimal("12.50"), Decimal("7.50")]
    assert [l["score"] for l in linhas] == [Decimal("80.00"), Decimal("55.00"), Decimal("15.00")]
    assert [l["posicao"] for l in linhas] == [1, 2, 3]
    assert (alfa["nome"], alfa["uf_sigla"], alfa["regiao_sigla"]) == ("Alfa", "MG", "SE")


def test_elegibilidade_faixa_e_dados_suficientes(indicadores):
    no_brasil = set(ids(ranking(indicadores)))

    assert {GRANDE, PEQUENA, SEM_DADOS, BRASILIA}.isdisjoint(no_brasil)
    assert no_brasil == {ALFA, BETA, GAMA, SERGIPANA, RIO1, RIO2, SC1, SC2}


def test_faixa_e_parametro(indicadores):
    assert ids(ranking(indicadores, p_uf="MG", p_pop_min=500000, p_pop_max=700000)) == [GRANDE]
    assert ids(ranking(indicadores, p_uf="DF")) == []
    assert ids(ranking(indicadores, p_uf="DF", p_pop_max=3000000)) == [BRASILIA]


def test_faixa_padrao_vem_da_tabela(indicadores):
    """Issue #143: sem limite informado, vale gold.faixa_ranking; cada limite pode ser informado sozinho."""
    assert GRANDE not in ids(ranking(indicadores, p_uf="MG"))
    indicadores.execute("UPDATE gold.faixa_ranking SET pop_max = 700000 WHERE vertical = 'academia'")
    assert GRANDE in ids(ranking(indicadores, p_uf="MG"))
    assert ids(ranking(indicadores, p_uf="MG", p_pop_min=500000)) == [GRANDE]


def test_vertical_sem_faixa_nao_tem_ranking(indicadores):
    indicadores.execute("DELETE FROM gold.faixa_ranking")
    assert ranking(indicadores) == []
    assert ranking(indicadores, p_pop_min=100000, p_pop_max=500000) != []


def test_regiao_se_sudeste_diferente_de_uf_se_sergipe(indicadores):
    sudeste = ranking(indicadores, p_regiao="SE")
    sergipe = ranking(indicadores, p_uf="SE")

    assert ids(sudeste) == [ALFA, BETA, GAMA]
    assert ids(sergipe) == [SERGIPANA]


def test_um_unico_elegivel_tem_percentis_100(indicadores):
    [sergipana] = ranking(indicadores, p_uf="SE")

    assert [sergipana[c] for c in COLUNAS_PCTL] == [Decimal("100.00")] * 4
    assert sergipana["score"] == Decimal("100.00")
    assert sergipana["posicao"] == 1


def test_desempate_por_populacao_e_depois_por_id(indicadores):
    rs = ranking(indicadores, p_uf="RS")
    sc = ranking(indicadores, p_uf="SC")

    assert [l["score"] for l in rs] == [Decimal("30.00"), Decimal("30.00")]
    assert ids(rs) == [RIO1, RIO2]  # mesmo score: maior população primeiro
    assert rs[0]["score"] == rs[1]["score"]
    assert ids(sc) == [SC1, SC2]  # mesmo score e população: menor municipio_id
    assert sc[0]["score"] == sc[1]["score"]


def test_deterministica(indicadores):
    for params in ({}, {"p_regiao": "S"}, {"p_uf": "MG"}):
        assert ranking(indicadores, **params) == ranking(indicadores, **params)


def test_soma_das_contribuicoes_igual_ao_score(indicadores):
    linhas = ranking(indicadores)  # 8 elegíveis: percentis em sétimos, arredondados

    assert len(linhas) == 8
    for linha in linhas:
        assert abs(sum(linha[c] for c in COLUNAS_CONTRIB) - linha["score"]) <= Decimal("0.01")
    assert any(linha["pctl_populacao"] == Decimal("14.29") for linha in linhas)


def test_pesos_vem_da_tabela(indicadores):
    indicadores.execute(
        "UPDATE gold.pesos_ranking SET peso = CASE criterio WHEN 'populacao' THEN 1 ELSE 0 END"
        " WHERE vertical = 'academia'"
    )

    linhas = ranking(indicadores, p_uf="MG")

    assert [l["score"] for l in linhas] == [Decimal("100.00"), Decimal("50.00"), Decimal("0.00")]


def test_nenhum_peso_escrito_no_corpo_da_funcao(indicadores):
    corpo = indicadores.execute(
        "SELECT prosrc FROM pg_proc WHERE oid = 'gold.fn_ranking(text, text, int, int, text, jsonb)'::regprocedure"
    ).fetchone()[0]
    corpo_pesos = indicadores.execute(
        "SELECT prosrc FROM pg_proc WHERE oid = 'gold.fn_pesos_ranking(text, jsonb)'::regprocedure"
    ).fetchone()[0]
    pesos = [l[0] for l in indicadores.execute("SELECT DISTINCT peso FROM gold.pesos_ranking")]

    assert "gold.fn_pesos_ranking" in corpo
    assert "gold.pesos_ranking" in corpo_pesos
    for peso in pesos:
        for forma in {str(peso), str(peso.normalize()), f"{peso:.2f}"}:
            assert forma not in corpo, f"peso {forma} escrito no SQL da função"
            assert forma not in corpo_pesos, f"peso {forma} escrito no SQL de fn_pesos_ranking"


def test_vertical_sem_os_quatro_pesos_nao_devolve_linhas(indicadores):
    assert ranking(indicadores, p_vertical="inexistente") == []

    indicadores.execute("DELETE FROM gold.pesos_ranking WHERE vertical = 'academia' AND criterio = 'dinamismo'")

    assert ranking(indicadores) == []


def test_funcao_e_stable_com_a_assinatura_da_spec(indicadores):
    volatilidade, argumentos = indicadores.execute(
        "SELECT provolatile, pg_get_function_arguments(oid) FROM pg_proc"
        " WHERE oid = 'gold.fn_ranking(text, text, int, int, text, jsonb)'::regprocedure"
    ).fetchone()

    assert volatilidade == "s"
    assert argumentos == (
        "p_uf text DEFAULT NULL::text, p_regiao text DEFAULT NULL::text, p_pop_min integer DEFAULT NULL::integer,"
        " p_pop_max integer DEFAULT NULL::integer, p_vertical text DEFAULT 'academia'::text,"
        " p_pesos jsonb DEFAULT NULL::jsonb"
    )


# --- pesos personalizados (p_pesos, issue #36, PRD R11) -------------------------------------------

PESOS_CRITERIOS = ("populacao", "pib_per_capita", "crescimento_pop", "dinamismo")


def json_pesos(**pesos) -> str:
    return json.dumps(pesos)


def pesos_da_tabela(conn) -> dict[str, float]:
    linhas = conn.execute("SELECT criterio, peso FROM gold.pesos_ranking WHERE vertical = 'academia'").fetchall()
    return {criterio: float(peso) for criterio, peso in linhas}


def test_pesos_explicitos_iguais_aos_da_tabela_dao_o_resultado_padrao(indicadores):
    padrao = ranking(indicadores)
    explicito = ranking(indicadores, p_pesos=json.dumps(pesos_da_tabela(indicadores)))

    assert padrao and explicito == padrao


def test_pesos_diferentes_mudam_score_e_contribuicoes_e_a_soma_fecha(indicadores):
    padrao = {l["municipio_id"]: l for l in ranking(indicadores, p_uf="MG")}
    novos = {"populacao": 1, "pib_per_capita": 0, "crescimento_pop": 0, "dinamismo": 0}
    linhas = ranking(indicadores, p_uf="MG", p_pesos=json.dumps(novos))

    assert ids(linhas) == [ALFA, BETA, GAMA]  # só população pesa: ordem por população
    for linha in linhas:
        assert linha["score"] == linha["pctl_populacao"]
        assert linha["contrib_pib_pc"] == linha["contrib_cresc_pop"] == linha["contrib_dinamismo"] == 0
        assert sum(linha[c] for c in COLUNAS_CONTRIB) == linha["score"]
        assert linha["pctl_populacao"] == padrao[linha["municipio_id"]]["pctl_populacao"]  # notas não mudam
    assert [l["score"] for l in linhas] != [padrao[i]["score"] for i in ids(linhas)]


def test_p_pesos_ignora_a_tabela_e_a_vertical(indicadores):
    pesos = json_pesos(populacao=0.4, pib_per_capita=0.3, crescimento_pop=0.2, dinamismo=0.1)
    indicadores.execute("DELETE FROM gold.pesos_ranking WHERE vertical = 'academia'")

    assert ranking(indicadores, p_uf="MG") == []
    assert len(ranking(indicadores, p_uf="MG", p_pesos=pesos)) == 3
    # A vertical só serve para achar a faixa padrão (issue #143): com os limites informados, ela não importa.
    faixa = {"p_pop_min": 100000, "p_pop_max": 500000}
    assert len(ranking(indicadores, p_uf="MG", p_vertical="inexistente", p_pesos=pesos, **faixa)) == 3


@pytest.mark.parametrize(
    "pesos, trecho",
    [
        ({"populacao": 0.5, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}, "somar 1"),
        ({"populacao": 0.3, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}, "somar 1"),
        ({"populacao": 0.5, "pib_per_capita": 0.3, "crescimento_pop": 0.2}, "falta o criterio"),
        ({"populacao": 0.4, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1, "x": 0},
         "criterio desconhecido"),
        ({"populacao": 1.2, "pib_per_capita": -0.2, "crescimento_pop": 0, "dinamismo": 0}, "entre 0 e 1"),
        ({"populacao": 1.5, "pib_per_capita": 0, "crescimento_pop": 0, "dinamismo": -0.5}, "entre 0 e 1"),
        ({"populacao": "0.4", "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}, "numero"),
        ([0.4, 0.3, 0.2, 0.1], "objeto jsonb"),
    ],
)
def test_pesos_invalidos_levantam_erro(indicadores, pesos, trecho):
    with pytest.raises(psycopg.errors.InvalidParameterValue, match=trecho):
        ranking(indicadores, p_pesos=json.dumps(pesos))


def test_soma_dentro_da_tolerancia_passa(indicadores):
    pesos = json_pesos(populacao=0.33333, pib_per_capita=0.33333, crescimento_pop=0.33333, dinamismo=0.00001)
    assert len(ranking(indicadores, p_uf="MG", p_pesos=pesos)) == 3


# --- materialização ------------------------------------------------------------------------------


def test_arquivo_vem_depois_de_indicadores_municipio():
    nomes = [p.name for p in runner.listar_arquivos("20_gold")]
    assert nomes.index("02_ranking_expansao.sql") == nomes.index("01_indicadores_municipio.sql") + 1


def test_materializa_brasil_regioes_e_ufs_igual_a_funcao(dimensoes):
    materializar(dimensoes)

    recortes = [("brasil", "BR", {})]
    recortes += [("regiao", sigla, {"p_regiao": sigla}) for _, sigla, _ in REGIOES]
    recortes += [("uf", sigla, {"p_uf": sigla}) for _, sigla, _, _ in UFS]
    for tipo, recorte, params in recortes:
        cur = dimensoes.execute(
            "SELECT * FROM gold.ranking_expansao WHERE recorte_tipo = %s AND recorte = %s ORDER BY posicao",
            (tipo, recorte),
        )
        nomes = [c.name for c in cur.description]
        gravado = [{k: v for k, v in zip(nomes, l) if k not in ("recorte_tipo", "recorte")} for l in cur]
        assert gravado == ranking(dimensoes, **params), f"{tipo} {recorte}"

    tipos = dict(dimensoes.execute(
        "SELECT recorte_tipo, count(DISTINCT recorte) FROM gold.ranking_expansao GROUP BY 1"
    ).fetchall())
    assert tipos == {"brasil": 1, "regiao": 3, "uf": 4}  # N, CO e DF sem elegíveis


def test_reexecucao_reconstroi_sem_duplicar(dimensoes):
    materializar(dimensoes)
    materializar(dimensoes)

    assert dimensoes.execute("SELECT count(*) FROM gold.ranking_expansao").fetchone()[0] == 24


def test_etapa_gravada_com_execucao_id(dimensoes):
    execucao_id = nova_execucao(dimensoes)

    materializar(dimensoes, execucao_id)

    linhas, detalhe = dimensoes.execute(
        "SELECT linhas_inseridas, detalhe FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'gold' AND tabela = 'ranking_expansao'",
        (execucao_id,),
    ).fetchone()
    assert linhas == 24  # BR 8 + regiões (NE 1, SE 3, S 4) + UFs (MG 3, SE 1, RS 2, SC 2)
    assert detalhe == "8 de 11 recortes com municípios elegíveis; sem elegíveis: regiao:CO, regiao:N, uf:DF"


def test_sem_execucao_id_nao_grava_etapa(dimensoes):
    antes = dimensoes.execute("SELECT count(*) FROM ops.execucao_etapa").fetchone()[0]

    materializar(dimensoes)

    assert dimensoes.execute("SELECT count(*) FROM ops.execucao_etapa").fetchone()[0] == antes
