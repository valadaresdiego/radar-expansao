"""Testes da CLI do pipeline e do registro em ops (issue #12).

Sem rede: ``responses`` + fixtures reais. Os de integração rodam em ``conn_teste``, numa
transação desfeita no fim; os ``conn.transaction()`` do pipeline viram savepoints.
"""

import contextlib

import psycopg
import pytest
import requests

from src import db, pipeline
from src.ingestao import ibge
from src.ingestao.http import criar_sessao
from src.transformacao import runner

URL_432 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados"
URL_10813 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.10813/dados"
URL_LOCALIDADES = ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES
BASE_AGREGADOS = ibge.IBGE_URL_BASE + ibge.ENDPOINT_AGREGADOS


def corpo(pasta_fixtures, nome: str) -> bytes:
    return (pasta_fixtures / f"{nome}.json").read_bytes()


def url_enviada(url: str) -> str:
    """URL como o ``requests`` a envia (o ``|`` do caminho vira ``%7C``); é a que o mock casa."""
    return requests.Request("GET", url).prepare().url


def mockar_bcb(mock_http, pasta_fixtures):
    # Sem query na URL registrada, o mock serve todas as janelas de 5 anos da série.
    mock_http.get(URL_432, body=corpo(pasta_fixtures, "bcb_432"), content_type="application/json")
    mock_http.get(URL_10813, body=corpo(pasta_fixtures, "bcb_10813"), content_type="application/json")


def rodar(conn, fonte="bcb", **kwargs):
    kwargs.setdefault("gatilho", "manual")
    return pipeline.executar(conn, fonte, sessao=criar_sessao(0), pausa=0, **kwargs)


def ler_execucao(conn, execucao_id):
    return conn.execute(
        "SELECT status, finalizado_em, erro, gatilho, escopo, modo FROM ops.execucao WHERE execucao_id = %s",
        (execucao_id,),
    ).fetchone()


def ler_etapas(conn, execucao_id):
    return conn.execute(
        "SELECT camada, tabela, status, linhas_inseridas, detalhe FROM ops.execucao_etapa"
        " WHERE execucao_id = %s ORDER BY id",
        (execucao_id,),
    ).fetchall()


def ids_execucao(conn) -> set:
    return {linha[0] for linha in conn.execute("SELECT execucao_id FROM ops.execucao").fetchall()}


@pytest.fixture
def sem_pastas_sql(monkeypatch, tmp_path):
    """``sql/`` vazio: o pipeline não roda nenhum .sql de silver, qualidade ou gold."""
    monkeypatch.setattr(runner, "PASTA_SQL", tmp_path)
    return tmp_path


# --- unitários (sem banco) -----------------------------------------------------


@pytest.mark.parametrize(
    "evento, esperado", [("schedule", "agenda"), ("workflow_dispatch", "manual"), ("push", "manual")]
)
def test_gatilho_pelo_evento_do_github(monkeypatch, evento, esperado):
    monkeypatch.setenv("GITHUB_EVENT_NAME", evento)
    assert pipeline.determinar_gatilho() == esperado


def test_gatilho_sem_github_e_manual(monkeypatch):
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    assert pipeline.determinar_gatilho() == "manual"


def test_parser_aceita_fonte_e_full():
    args = pipeline.montar_parser().parse_args(["--fonte", "todas", "--full"])
    assert (args.fonte, args.full) == ("todas", True)
    assert pipeline.montar_parser().parse_args(["--fonte", "bcb"]).full is False


@pytest.mark.parametrize("argv", [[], ["--fonte", "sidra"]])
def test_parser_rejeita_fonte_ausente_ou_invalida(argv):
    with pytest.raises(SystemExit) as saida:
        pipeline.montar_parser().parse_args(argv)
    assert saida.value.code == 2


def test_main_com_banco_fora_sai_com_1(monkeypatch):
    def conectar_falha(**_):
        raise psycopg.OperationalError("connection refused (simulado)")

    monkeypatch.setattr(db, "conectar", conectar_falha)
    assert pipeline.main(["--fonte", "bcb"]) == 1


# --- helpers de ops em db.py ---------------------------------------------------


def test_helpers_de_ops(conn_teste):
    execucao_id = db.iniciar_execucao(conn_teste, "manual", "bcb", "full")
    assert ler_execucao(conn_teste, execucao_id)[0] == "rodando"

    etapa_id = db.registrar_etapa(
        conn_teste, execucao_id, "bronze", "bcb_sgs", "sucesso",
        linhas_inseridas=4, nulos={"dolar": 1}, duracao_ms=12, detalhe="ok",
    )
    etapa = conn_teste.execute(
        "SELECT camada, tabela, status, linhas_inseridas, linhas_atualizadas, linhas_descartadas,"
        " nulos, duracao_ms, detalhe FROM ops.execucao_etapa WHERE id = %s",
        (etapa_id,),
    ).fetchone()
    assert etapa == ("bronze", "bcb_sgs", "sucesso", 4, 0, 0, {"dolar": 1}, 12, "ok")

    db.finalizar_execucao(conn_teste, execucao_id, "falha", "x" * 5000)
    status, finalizado_em, erro, *_ = ler_execucao(conn_teste, execucao_id)
    assert status == "falha" and finalizado_em is not None
    assert len(erro) == db.TAMANHO_MAX_ERRO


def test_listar_indicadores_vem_de_dim_indicador(conn_teste):
    assert pipeline.listar_indicadores(conn_teste, "BCB") == ["selic_meta", "dolar"]
    assert pipeline.listar_indicadores(conn_teste, "IBGE") == [
        "populacao_censo", "pib", "populacao_estimada", "ipca_mensal", "ipca_12m",
    ]


# --- execução do pipeline --------------------------------------------------------


def test_bcb_caminho_feliz_sem_pastas_sql(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    """As pastas 10_silver, 20_gold e 90_qualidade ainda não existem e não quebram nada."""
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb", full=True)

    assert resultado.status == "sucesso"
    status, finalizado_em, erro, gatilho, escopo, modo = ler_execucao(conn_teste, resultado.execucao_id)
    assert (status, erro, gatilho, escopo, modo) == ("sucesso", None, "manual", "bcb", "full")
    assert finalizado_em is not None
    [etapa] = ler_etapas(conn_teste, resultado.execucao_id)
    assert etapa[:3] == ("bronze", "bcb_sgs", "sucesso")
    assert etapa[3] == len(mock_http.calls) > 0  # uma linha nova por janela coletada
    assert etapa[4] == "séries: selic_meta, dolar"


def test_segunda_execucao_nao_grava_nada_novo(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    mockar_bcb(mock_http, pasta_fixtures)

    def contar() -> int:
        return conn_teste.execute("SELECT count(*) FROM bronze.bcb_sgs").fetchone()[0]

    primeira = rodar(conn_teste, "bcb")
    linhas = contar()
    segunda = rodar(conn_teste, "bcb")

    assert linhas > 0 and contar() == linhas
    assert segunda.status == "sucesso"
    assert [e[3] for e in ler_etapas(conn_teste, segunda.execucao_id)] == [0]
    assert ler_execucao(conn_teste, primeira.execucao_id)[5] == "incremental"


def test_serie_bcb_com_erro_fica_parcial(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    mock_http.get(URL_432, body=corpo(pasta_fixtures, "bcb_432"), content_type="application/json")
    mock_http.get(URL_10813, body="nao achei", status=404)

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "parcial"
    etapas = ler_etapas(conn_teste, resultado.execucao_id)
    falha = [e for e in etapas if e[2] == "falha" and e[4].startswith("dolar:")]
    assert len(falha) == 1 and URL_10813 in falha[0][4]
    assert conn_teste.execute("SELECT count(*) FROM bronze.bcb_sgs WHERE serie_codigo = 10813").fetchone()[0] == 0


def test_particao_ibge_com_erro_fica_parcial_e_registra_url(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, monkeypatch, sem_pastas_sql
):
    monkeypatch.setattr(
        pipeline, "listar_indicadores",
        lambda conn, fonte: ["populacao_estimada"] if fonte == "IBGE" else [],
    )
    localidades = carregar_fixture("ibge_localidades_br")
    ufs = sorted({m["UF-id"] for m in localidades})
    periodos = "|".join(p["id"] for p in carregar_fixture("ibge_6579_periodos"))
    uf_com_erro = ufs[0]

    mock_http.get(URL_LOCALIDADES, body=corpo(pasta_fixtures, "ibge_localidades_br"),
                  content_type="application/json")
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", body=corpo(pasta_fixtures, "ibge_6579_metadados"),
                  content_type="application/json")
    mock_http.get(f"{BASE_AGREGADOS}/6579/periodos", body=corpo(pasta_fixtures, "ibge_6579_periodos"),
                  content_type="application/json")
    urls = {
        uf: url_enviada(
            f"{BASE_AGREGADOS}/6579/periodos/{periodos}/variaveis/9324?localidades=N6[N3[{uf}]]"
        )
        for uf in ufs
    }
    mock_http.get(urls[uf_com_erro], body="nao achei", status=404)  # 404 não bissecta
    for uf in ufs[1:]:
        mock_http.get(urls[uf], body=corpo(pasta_fixtures, "ibge_6579_mg"), content_type="application/json")

    resultado = rodar(conn_teste, "ibge")

    assert resultado.status == "parcial"
    etapas = ler_etapas(conn_teste, resultado.execucao_id)
    por_tabela = {(e[1], e[2]): e for e in etapas}
    assert por_tabela[("ibge_localidades", "sucesso")][3] == 1
    assert por_tabela[("ibge_agregados", "falha")][3] == len(ufs) - 1  # etapa da tabela, com o total
    [falha] = [e for e in etapas if e[4] and f"N6[N3[{uf_com_erro}]]" in e[4]]
    assert falha[2] == "falha" and "status=404" in falha[4]
    assert falha[4].startswith("populacao_estimada: https://servicodados.ibge.gov.br/api/v3/agregados/6579")


def test_checagem_bloqueante_da_silver_fica_parcial_e_pula_gold(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql
):
    (sem_pastas_sql / "90_qualidade").mkdir()
    (sem_pastas_sql / "90_qualidade" / "silver_teste.sql").write_text(
        "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'silver', 'teste', true, false);",
        encoding="utf-8",
    )
    (sem_pastas_sql / "90_qualidade" / "gold_teste.sql").write_text("SELECT 1/0;", encoding="utf-8")
    (sem_pastas_sql / "20_gold").mkdir()
    (sem_pastas_sql / "20_gold" / "01_falharia.sql").write_text("SELECT 1/0;", encoding="utf-8")
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "parcial"  # e a gold não rodou: o 1/0 teria virado falha


def test_pastas_sql_rodam_em_ordem_com_execucao_id(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    for pasta, arquivo, camada in [
        ("10_silver", "01_x.sql", "silver"),
        ("90_qualidade", "silver_x.sql", "silver"),
        ("20_gold", "01_x.sql", "gold"),
        ("90_qualidade", "gold_x.sql", "gold"),
    ]:
        (sem_pastas_sql / pasta).mkdir(exist_ok=True)
        (sem_pastas_sql / pasta / arquivo).write_text(
            "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou)"
            f" VALUES (current_setting('radar.execucao_id')::uuid, '{camada}', '{pasta}/{arquivo}', false, true);",
            encoding="utf-8",
        )
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "sucesso"
    ordem = conn_teste.execute(
        "SELECT checagem FROM ops.checagem_qualidade WHERE execucao_id = %s ORDER BY id",
        (resultado.execucao_id,),
    ).fetchall()
    assert [c[0] for c in ordem] == [
        "10_silver/01_x.sql", "90_qualidade/silver_x.sql", "20_gold/01_x.sql", "90_qualidade/gold_x.sql",
    ]


def test_excecao_grava_falha_e_relanca(conn_teste, mock_http, pasta_fixtures, monkeypatch, sem_pastas_sql):
    mockar_bcb(mock_http, pasta_fixtures)

    def quebrar(conn, execucao_id):
        raise psycopg.OperationalError("conexão perdida (simulado)")

    monkeypatch.setattr(pipeline, "executar_transformacao", quebrar)
    antes = ids_execucao(conn_teste)

    with pytest.raises(psycopg.OperationalError):
        rodar(conn_teste, "bcb")

    [nova] = ids_execucao(conn_teste) - antes
    status, finalizado_em, erro, *_ = ler_execucao(conn_teste, nova)
    assert status == "falha" and finalizado_em is not None
    assert erro == "OperationalError: conexão perdida (simulado)"


def test_main_com_falha_sai_com_1_e_sucesso_com_0(
    conn_teste, mock_http, pasta_fixtures, monkeypatch, sem_pastas_sql
):
    mockar_bcb(mock_http, pasta_fixtures)
    monkeypatch.setattr(db, "conectar", lambda **_: contextlib.nullcontext(conn_teste))
    monkeypatch.setattr(pipeline, "criar_sessao", lambda: criar_sessao(0))

    assert pipeline.main(["--fonte", "bcb"]) == 0

    def quebrar(conn, execucao_id):
        raise RuntimeError("bug simulado")

    monkeypatch.setattr(pipeline, "executar_transformacao", quebrar)
    antes = ids_execucao(conn_teste)
    assert pipeline.main(["--fonte", "bcb"]) == 1
    [nova] = ids_execucao(conn_teste) - antes
    status, _, erro, *_ = ler_execucao(conn_teste, nova)
    assert (status, erro) == ("falha", "RuntimeError: bug simulado")


def test_falha_sem_conexao_usa_reconectar(conn_teste):
    execucao_id = db.iniciar_execucao(conn_teste, "manual", "bcb", "full")

    class ConexaoCaida:
        def execute(self, *a, **k):
            raise psycopg.OperationalError("server closed the connection (simulado)")

    pipeline.finalizar_com_falha(
        ConexaoCaida(), execucao_id, RuntimeError("x"), lambda: contextlib.nullcontext(conn_teste)
    )

    status, _, erro, *_ = ler_execucao(conn_teste, execucao_id)
    assert (status, erro) == ("falha", "RuntimeError: x")

