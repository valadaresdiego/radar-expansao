"""Gold atômica e checagens bloqueantes da gold (issue #22, spec.md §1.3, §11).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim; a transação
da gold vira savepoint, e o ROLLBACK dela volta só até ali.

Base: a silver sintética de tests/test_gold_indicadores.py (MG e MT). Só Alfa (3100001, 104.060
habitantes em 2026, dados completos) cai na faixa 100–500 mil, então o ranking tem 3 linhas:
Brasil, Sudeste e MG. Recortes conferidos: BR, SE, CO, MG e MT.
"""

import pytest

from src import pipeline
from src.transformacao import runner
from tests.apoio import A, carregar_silver_sintetica, gravar_fatos, nova_execucao

pytestmark = pytest.mark.integracao

CHECAGENS = ["pesos_soma_1", "ranking_contrib_igual_score", "ranking_recortes_elegiveis", "termometro_completo"]


def checagens(conn, execucao_id) -> dict:
    """Só as bloqueantes; os alertas ficam em tests/test_gold_alertas.py."""
    return {
        c: (b, p, d)
        for c, b, p, d in conn.execute(
            "SELECT checagem, bloqueante, passou, detalhe FROM ops.checagem_qualidade"
            " WHERE execucao_id = %s AND camada = 'gold' AND bloqueante",
            (execucao_id,),
        )
    }


def etapas(conn, execucao_id) -> dict:
    return {
        t: (s, d)
        for t, s, d in conn.execute(
            "SELECT tabela, status, detalhe FROM ops.execucao_etapa WHERE execucao_id = %s AND camada = 'gold'",
            (execucao_id,),
        )
    }


def foto_da_gold(conn) -> dict:
    """Conteúdo das tabelas da gold, para provar que o ROLLBACK as deixou como estavam."""
    return {
        tabela: conn.execute(f"SELECT * FROM gold.{tabela} ORDER BY 1, 2").fetchall()
        for tabela in ("indicadores_municipio", "ranking_expansao", "contexto_macro", "termometro_sinal")
    }


def rodar_checagens(conn) -> dict:
    return {r.checagem: r for r in runner.coletar_checagens(conn, "90_qualidade", "gold_")}


def montar_gold(conn):
    execucao_id = nova_execucao(conn)
    assert pipeline.reconstruir_gold(conn, execucao_id) is False
    return conn, execucao_id


CENARIOS = {"silver_sintetica": carregar_silver_sintetica, "gold_montada": montar_gold}


@pytest.fixture
def conn_teste(pilha_de_cenarios, request):
    """Uma conexão para o módulo: os cenários que o teste pede, mais um savepoint só dele."""
    with pilha_de_cenarios.isolar(CENARIOS, request.fixturenames) as conn:
        yield conn


@pytest.fixture
def silver_sintetica(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("silver_sintetica")


@pytest.fixture
def gold_montada(silver_sintetica, pilha_de_cenarios):
    return pilha_de_cenarios.valor("gold_montada")


# --- transação --------------------------------------------------------------------------------


def test_caminho_feliz_commit_e_as_4_checagens_passam(gold_montada):
    conn, execucao_id = gold_montada

    gravadas = checagens(conn, execucao_id)

    assert sorted(gravadas) == CHECAGENS
    assert all(bloqueante and passou for bloqueante, passou, _ in gravadas.values()), gravadas
    assert gravadas["ranking_recortes_elegiveis"][2] == "5 recortes conferidos (3 com linhas); faixa 100000–500000"
    assert conn.execute("SELECT recorte_tipo, recorte, municipio_id FROM gold.ranking_expansao ORDER BY 1, 2").fetchall() == [
        ("brasil", "BR", A), ("regiao", "SE", A), ("uf", "MG", A),
    ]
    assert {"indicadores_municipio", "ranking_expansao", "contexto_macro"} <= set(etapas(conn, execucao_id))
    assert "transacao_gold" not in etapas(conn, execucao_id)


def test_pesos_com_soma_diferente_de_1_fazem_rollback_e_mantem_a_gold_anterior(gold_montada):
    conn, _ = gold_montada
    antes = foto_da_gold(conn)
    gravar_fatos(conn, [(A, 2026, "populacao_estimada", 120000)])  # uma reconstrução mudaria a gold
    conn.execute("UPDATE gold.pesos_ranking SET peso = 0.5 WHERE vertical = 'academia' AND criterio = 'populacao'")
    execucao_id = nova_execucao(conn)

    assert pipeline.reconstruir_gold(conn, execucao_id) is True

    assert foto_da_gold(conn) == antes
    gravadas = checagens(conn, execucao_id)
    assert sorted(gravadas) == CHECAGENS  # persistidas apesar do ROLLBACK
    bloqueante, passou, detalhe = gravadas["pesos_soma_1"]
    assert bloqueante is True and passou is False
    assert detalhe == "verticais reprovadas: academia (4 critérios, soma 1.2000)"
    assert all(p for c, (_, p, _) in gravadas.items() if c != "pesos_soma_1")
    assert etapas(conn, execucao_id) == {  # as etapas gravadas pelos .sql da gold foram desfeitas
        "transacao_gold": (
            "falha",
            "ROLLBACK: checagem bloqueante reprovada: pesos_soma_1; a gold anterior foi mantida",
        )
    }


def test_execucao_completa_fica_parcial(gold_montada, monkeypatch):
    conn, _ = gold_montada
    conn.execute("UPDATE gold.pesos_ranking SET peso = 0 WHERE vertical = 'academia' AND criterio = 'dinamismo'")
    # A silver sintética não passa nas checagens da silver (27 UFs etc.): só a gold roda aqui.
    monkeypatch.setattr(runner, "executar_pasta", _so_gold(runner.executar_pasta))
    monkeypatch.setattr(pipeline.db, "contar_checagens_bloqueantes_falhas", lambda *a: 0)
    monkeypatch.setattr(pipeline, "coletar_bcb", lambda *a, **k: 0)

    resultado = pipeline.executar(conn, "bcb", gatilho="manual")

    assert resultado.status == "parcial"
    assert checagens(conn, resultado.execucao_id)["pesos_soma_1"][1] is False


def _so_gold(original):
    def executar(conn, pasta, params=None, prefixo=""):
        return original(conn, pasta, params, prefixo) if pasta == "20_gold" else []

    return executar


# --- cada checagem reprova o que deve ---------------------------------------------------------


def test_soma_das_contribuicoes_divergente_reprova(gold_montada):
    conn, _ = gold_montada
    conn.execute("UPDATE gold.ranking_expansao SET score = score + 0.02 WHERE recorte = 'MG'")

    resultado = rodar_checagens(conn)["ranking_contrib_igual_score"]

    assert resultado.passou is False
    assert resultado.detalhe.startswith(f"1 linha(s) divergente(s); primeiras: uf:MG/{A} soma ")


def test_recorte_faltando_reprova(gold_montada):
    conn, _ = gold_montada
    conn.execute("DELETE FROM gold.ranking_expansao WHERE recorte = 'SE'")

    resultado = rodar_checagens(conn)["ranking_recortes_elegiveis"]

    assert resultado.passou is False
    assert resultado.detalhe == "recorte com contagem errada: regiao:SE (0 linhas, 1 elegíveis)"


def test_municipio_inelegivel_e_recorte_desconhecido_reprovam(gold_montada):
    conn, _ = gold_montada
    conn.execute(
        "INSERT INTO gold.ranking_expansao (recorte_tipo, recorte, municipio_id, score)"
        " VALUES ('uf', 'MG', '3100002', 0), ('uf', 'XX', %s, 0)",
        (A,),
    )

    detalhe = rodar_checagens(conn)["ranking_recortes_elegiveis"].detalhe

    assert "recorte com contagem errada: uf:MG (2 linhas, 1 elegíveis)" in detalhe
    assert "recorte fora dos esperados: uf:XX" in detalhe
    assert "município fora do recorte, da faixa ou sem dados: uf:MG/3100002, uf:XX/3100001" in detalhe


def test_faixa_padrao_ausente_reprova(gold_montada):
    """Sem a faixa, o ranking e a contagem de elegíveis dariam zero os dois: a checagem não pode passar por isso."""
    conn, _ = gold_montada
    conn.execute("DELETE FROM gold.faixa_ranking")
    conn.execute("DELETE FROM gold.ranking_expansao")
    checagem = rodar_checagens(conn)["ranking_recortes_elegiveis"]
    assert not checagem.passou
    assert "faixa padrão ausente em gold.faixa_ranking: academia" in checagem.detalhe


def test_recorte_sem_elegiveis_passa(gold_montada):
    conn, _ = gold_montada

    assert conn.execute("SELECT count(*) FROM gold.ranking_expansao WHERE recorte IN ('MT', 'CO')").fetchone()[0] == 0
    assert rodar_checagens(conn)["ranking_recortes_elegiveis"].passou is True


def test_termometro_incompleto_reprova(gold_montada):
    conn, _ = gold_montada
    conn.execute("DELETE FROM gold.termometro_sinal WHERE indicador = 'dolar'")

    resultado = rodar_checagens(conn)["termometro_completo"]

    assert resultado.passou is False
    assert resultado.detalhe == "termometro_sinal tem 2 linha(s), termometro_veredito tem 1; esperado 3 e 1"


@pytest.mark.parametrize(
    ("sql", "detalhe"),
    [
        ("DELETE FROM gold.pesos_ranking", "gold.pesos_ranking vazia"),
        (
            "DELETE FROM gold.pesos_ranking WHERE criterio = 'dinamismo'",
            "verticais reprovadas: academia (3 critérios, soma 0.8500)",
        ),
    ],
)
def test_pesos_incompletos_reprovam(gold_montada, sql, detalhe):
    conn, _ = gold_montada
    conn.execute(sql)

    resultado = rodar_checagens(conn)["pesos_soma_1"]

    assert (resultado.passou, resultado.detalhe) == (False, detalhe)


def test_checagens_nao_gravam_nada(gold_montada):
    conn, _ = gold_montada
    antes = conn.execute("SELECT count(*) FROM ops.checagem_qualidade").fetchone()[0]

    rodar_checagens(conn)

    assert conn.execute("SELECT count(*) FROM ops.checagem_qualidade").fetchone()[0] == antes
