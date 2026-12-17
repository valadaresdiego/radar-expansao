"""Testes da CLI do pipeline e do registro em ops (issue #12).

Sem rede: ``responses`` + fixtures reais. Os de integração rodam em ``conn_teste``, numa
transação desfeita no fim; os ``conn.transaction()`` do pipeline viram savepoints.
"""

import contextlib
from datetime import timedelta

import psycopg
import pytest
import requests

from src import db, pipeline
from src.ingestao import ibge
from src.ingestao.http import criar_sessao
from src.transformacao import runner
from tests.apoio import DATA_REFERENCIA, completar_ufs, gravar_localidades, montar_localidades_de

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
    kwargs.setdefault("data_final_bcb", DATA_REFERENCIA)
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


def escrever_checagem_gold(pasta_sql, arquivo, checagem, *, bloqueante=True, passou=True, detalhe="teste"):
    """``90_qualidade/<arquivo>`` no contrato da gold: um SELECT, sem gravar nada."""
    (pasta_sql / "90_qualidade" / arquivo).write_text(
        f"SELECT '{checagem}' AS checagem, {str(bloqueante).lower()} AS bloqueante,"
        f" {str(passou).lower()} AS passou, '{detalhe}' AS detalhe;",
        encoding="utf-8",
    )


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


def test_main_com_banco_fora_sai_com_1(monkeypatch, tmp_path):
    def conectar_falha(**_):
        raise psycopg.OperationalError("connection refused (simulado)")

    saida = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(saida))
    monkeypatch.setattr(db, "conectar", conectar_falha)
    assert pipeline.main(["--fonte", "bcb"]) == 1
    assert not saida.exists()  # falha já deixa o Actions vermelho; não há status a entregar


# --- aviso de execução parcial (issue #120, spec.md §9.4) ------------------------

PASSO_PARCIAL = "Marcar execução parcial"


def test_status_vai_para_a_saida_do_actions(monkeypatch, tmp_path):
    saida = tmp_path / "github_output"
    saida.write_text("outra=1\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(saida))
    pipeline.registrar_status_no_actions("parcial")
    assert saida.read_text(encoding="utf-8") == "outra=1\nstatus=parcial\n"


def test_status_fora_do_actions_nao_grava_nada(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.chdir(tmp_path)
    pipeline.registrar_status_no_actions("sucesso")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("status", ["sucesso", "parcial"])
def test_main_entrega_o_status_ao_actions_e_sai_com_0(monkeypatch, tmp_path, status):
    saida = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(saida))
    monkeypatch.setattr(db, "conectar", lambda **_: contextlib.nullcontext(None))
    monkeypatch.setattr(pipeline, "executar", lambda *a, **k: pipeline.Resultado("id-simulado", status))
    assert pipeline.main(["--fonte", "bcb"]) == 0
    assert saida.read_text(encoding="utf-8") == f"status={status}\n"


def test_aviso_de_parcial_casa_com_o_passo_dos_workflows(pasta_fixtures):
    """O avisos.yml acha a parcial pelo nome do passo: renomear de um lado só cala o aviso."""
    pasta = pasta_fixtures.parents[1] / ".github" / "workflows"
    texto = (pasta / "pipeline.yml").read_text(encoding="utf-8")
    assert "        id: pipeline\n" in texto
    assert (
        f"      - name: {PASSO_PARCIAL}\n"
        "        if: steps.pipeline.outputs.status == 'parcial'\n"
    ) in texto
    assert f"PASSO_PARCIAL: {PASSO_PARCIAL}\n" in (pasta / "avisos.yml").read_text(encoding="utf-8")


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


def abrir_execucao_antiga(conn, minutos: int, status: str = "rodando"):
    """Execução que começou há ``minutos`` e não registrou o fim."""
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo, status, iniciado_em)"
        " VALUES ('agenda', 'bcb', 'incremental', %s, now() - %s::interval) RETURNING execucao_id",
        (status, timedelta(minutes=minutos)),
    ).fetchone()[0]


def test_encerrar_execucoes_travadas(conn_teste):
    limite = db.MINUTOS_EXECUCAO_TRAVADA
    travada = abrir_execucao_antiga(conn_teste, limite + 1)
    em_andamento = abrir_execucao_antiga(conn_teste, limite - 1)
    parcial = abrir_execucao_antiga(conn_teste, limite + 1, status="parcial")

    assert db.encerrar_execucoes_travadas(conn_teste) == 1

    status, finalizado_em, erro, *_ = ler_execucao(conn_teste, travada)
    assert (status, finalizado_em) == ("falha", None)  # a hora do fim não é conhecida
    assert f"{limite} minutos" in erro
    assert ler_execucao(conn_teste, em_andamento)[0] == "rodando"
    assert ler_execucao(conn_teste, parcial)[0] == "parcial"
    assert db.encerrar_execucoes_travadas(conn_teste) == 0


@pytest.mark.parametrize("nome, workflow", [("bcb.yml", "Pipeline BCB"), ("ibge.yml", "Pipeline IBGE")])
def test_workflows_dos_pipelines_so_chamam_o_comum(pasta_fixtures, nome, workflow):
    """Os passos ficam no pipeline.yml (issue #151); quem chama guarda o nome que o avisos.yml observa."""
    pasta = pasta_fixtures.parents[1] / ".github" / "workflows"
    texto = (pasta / nome).read_text(encoding="utf-8")
    assert "    uses: ./.github/workflows/pipeline.yml\n" in texto and "steps:" not in texto
    assert texto.startswith(f"name: {workflow}\n")
    assert workflow in (pasta / "avisos.yml").read_text(encoding="utf-8").split("workflows: [")[1].split("]")[0]
    assert "concurrency:\n  group: pipeline\n" in texto


def test_limite_de_execucao_travada_passa_do_timeout_dos_workflows(pasta_fixtures):
    """Um limite menor marcaria como travada uma execução que ainda pode estar rodando."""
    pasta = pasta_fixtures.parents[1] / ".github" / "workflows"
    timeouts = [
        int(linha.split(":")[1])
        for nome in ("bcb.yml", "ibge.yml")
        for linha in (pasta / nome).read_text(encoding="utf-8").splitlines()
        if linha.strip().startswith("timeout:")
    ]
    assert len(timeouts) == 2
    assert db.MINUTOS_EXECUCAO_TRAVADA > max(timeouts)


def test_listar_indicadores_vem_de_dim_indicador(conn_teste):
    assert pipeline.listar_indicadores(conn_teste, "BCB") == ["selic_meta", "dolar"]
    assert pipeline.listar_indicadores(conn_teste, "IBGE") == [
        "populacao_censo", "pib", "populacao_estimada", "ipca_mensal", "ipca_12m",
    ]


# --- execução do pipeline --------------------------------------------------------


def test_bcb_caminho_feliz_sem_pastas_sql(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    """Sem nenhum .sql nas pastas, a execução só coleta e termina em sucesso."""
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


def test_execucao_nova_encerra_a_que_travou(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    travada = abrir_execucao_antiga(conn_teste, db.MINUTOS_EXECUCAO_TRAVADA + 1)
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb")

    assert ler_execucao(conn_teste, travada)[0] == "falha"
    assert resultado.status == "sucesso"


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


def test_bcb_com_200_que_nao_e_json_mostra_o_motivo_no_log_e_em_ops(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql, caplog
):
    """Issue #186: o log do Actions dizia só "2 falha(s)"."""
    mock_http.get(URL_432, body=corpo(pasta_fixtures, "bcb_432"), content_type="application/json")
    mock_http.get(URL_10813, body="<html>\nEm manutenção\x00</html>", content_type="text/html")

    with caplog.at_level("WARNING"):
        resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "parcial"
    motivo = "(status=200): Resposta não é JSON (Content-Type: text/html): <html> Em manutenção </html>"
    [falha] = [e for e in ler_etapas(conn_teste, resultado.execucao_id) if e[2] == "falha" and e[4].startswith("dolar:")]
    assert falha[4].endswith(motivo)
    assert any(m.startswith("Falha de coleta em bcb_sgs: dolar:") and m.endswith(motivo) for m in caplog.messages)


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
    (sem_pastas_sql / "90_qualidade" / "silver_teste.sql").write_text(
        "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'silver', 'teste', true, false);",
        encoding="utf-8",
    )
    (sem_pastas_sql / "90_qualidade" / "gold_teste.sql").write_text("SELECT 1/0;", encoding="utf-8")
    (sem_pastas_sql / "20_gold" / "01_falharia.sql").write_text("SELECT 1/0;", encoding="utf-8")
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "parcial"  # e a gold não rodou: o 1/0 teria virado falha


def test_pastas_sql_rodam_em_ordem_com_execucao_id(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    for pasta, arquivo, camada in [
        ("10_silver", "01_x.sql", "silver"),
        ("90_qualidade", "silver_x.sql", "silver"),
        ("20_gold", "01_x.sql", "gold"),
    ]:
        (sem_pastas_sql / pasta / arquivo).write_text(
            "INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou)"
            f" VALUES (current_setting('radar.execucao_id')::uuid, '{camada}', '{pasta}/{arquivo}', false, true);",
            encoding="utf-8",
        )
    # Checagem da gold: SELECT no contrato (spec.md §11); quem grava é o Python, depois do COMMIT.
    escrever_checagem_gold(sem_pastas_sql, "gold_x.sql", "90_qualidade/gold_x.sql", bloqueante=False, passou=True)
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


def test_checagem_bloqueante_da_gold_faz_rollback_e_fica_parcial(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql
):
    (sem_pastas_sql / "20_gold" / "01_x.sql").write_text(
        "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'gold', 'gravado_pela_gold', 'sucesso');",
        encoding="utf-8",
    )
    escrever_checagem_gold(sem_pastas_sql, "gold_1.sql", "passa", passou=True)
    escrever_checagem_gold(sem_pastas_sql, "gold_2.sql", "reprova", passou=False, detalhe="motivo")
    escrever_checagem_gold(sem_pastas_sql, "gold_3.sql", "alerta", bloqueante=False, passou=False)
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "parcial"
    etapas = ler_etapas(conn_teste, resultado.execucao_id)
    assert not [e for e in etapas if e[1] == "gravado_pela_gold"]  # o ROLLBACK desfez a gold
    [transacao] = [e for e in etapas if e[1] == "transacao_gold"]
    assert transacao[0] == "gold" and transacao[2] == "falha"
    assert transacao[4] == "ROLLBACK: checagem bloqueante reprovada: reprova; a gold anterior foi mantida"
    checagens = conn_teste.execute(
        "SELECT checagem, camada, bloqueante, passou, detalhe FROM ops.checagem_qualidade"
        " WHERE execucao_id = %s ORDER BY id",
        (resultado.execucao_id,),
    ).fetchall()
    assert checagens == [  # gravadas fora da transação: sobrevivem ao ROLLBACK
        ("passa", "gold", True, True, "teste"),
        ("reprova", "gold", True, False, "motivo"),
        ("alerta", "gold", False, False, "teste"),
    ]


def test_sem_coleta_refaz_silver_e_gold_sem_chamar_api(conn_teste, mock_http, carregado, macro, pop_mg, pop_mt):
    """Issue #142: nenhuma rota no mock, então qualquer requisição quebraria. Bronze real, SQL real."""
    gravar_localidades(conn_teste, completar_ufs(montar_localidades_de(pop_mg, pop_mt)))
    conn_teste.execute("UPDATE silver.fato_indicador_municipal SET valor = 1 WHERE indicador = 'populacao_estimada'")

    resultado = pipeline.executar(conn_teste, sem_coleta=True, gatilho="manual")

    assert len(mock_http.calls) == 0
    status, finalizado_em, erro, _, escopo, modo = ler_execucao(conn_teste, resultado.execucao_id)
    assert (status, erro, escopo, modo) == ("sucesso", None, "todas", "sem_coleta") and finalizado_em is not None
    etapas = ler_etapas(conn_teste, resultado.execucao_id)
    assert {e[0] for e in etapas} == {"silver", "gold"} and all(e[2] == "sucesso" for e in etapas)
    # A silver voltou a ser o que está na bronze, e a gold foi montada sobre ela.
    minimo = conn_teste.execute(
        "SELECT min(valor) FROM silver.fato_indicador_municipal WHERE indicador = 'populacao_estimada'"
    ).fetchone()[0]
    assert minimo > 1
    assert conn_teste.execute("SELECT count(*) FROM gold.indicadores_municipio").fetchone()[0] == 853 + 1 + 25  # MG, Boa Esperança do Norte e uma por UF


def test_sem_coleta_com_checagem_bloqueante_desfaz_a_gold(conn_teste, mock_http, sem_pastas_sql):
    (sem_pastas_sql / "20_gold" / "01_x.sql").write_text(
        "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'gold', 'gravado_pela_gold', 'sucesso');",
        encoding="utf-8",
    )
    escrever_checagem_gold(sem_pastas_sql, "gold_1.sql", "reprova", passou=False)
    resultado = pipeline.executar(conn_teste, sem_coleta=True, gatilho="manual")
    assert resultado.status == "parcial"
    assert [e[1] for e in ler_etapas(conn_teste, resultado.execucao_id)] == ["transacao_gold"]


@pytest.mark.parametrize("opcoes", [{"full": True}, {"fonte": "bcb"}])
def test_sem_coleta_nao_combina_com_fonte_nem_full(opcoes):
    with pytest.raises(ValueError, match="sem_coleta"):
        pipeline.executar(None, sem_coleta=True, **opcoes)


@pytest.mark.parametrize(
    "argv", [[], ["--fonte", "bcb", "--sem-coleta"], ["--sem-coleta", "--full"]], ids=["nada", "com_fonte", "com_full"]
)
def test_cli_exige_fonte_ou_sem_coleta(argv, capsys):
    with pytest.raises(SystemExit) as saida:
        pipeline.main(argv)
    assert saida.value.code == 2


def test_checagem_nao_bloqueante_da_gold_nao_desfaz(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    (sem_pastas_sql / "20_gold" / "01_x.sql").write_text(
        "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'gold', 'gravado_pela_gold', 'sucesso');",
        encoding="utf-8",
    )
    escrever_checagem_gold(sem_pastas_sql, "gold_1.sql", "alerta", bloqueante=False, passou=False)
    mockar_bcb(mock_http, pasta_fixtures)

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "sucesso"
    tabelas = [e[1] for e in ler_etapas(conn_teste, resultado.execucao_id)]
    assert "gravado_pela_gold" in tabelas and "transacao_gold" not in tabelas


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'x' AS checagem, true AS passou, true AS bloqueante, 'd' AS detalhe;",  # ordem errada
        "SELECT 'x' AS checagem, true AS bloqueante, true AS passou;",  # falta detalhe
        "SELECT 'x' AS checagem, true AS bloqueante, NULL::boolean AS passou, 'd' AS detalhe;",
        (
            "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
            " VALUES (current_setting('radar.execucao_id')::uuid, 'gold', 'x', 'sucesso');"
        ),  # não é SELECT
    ],
)
def test_checagem_gold_fora_do_contrato_vira_falha(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql, sql
):
    (sem_pastas_sql / "90_qualidade" / "gold_x.sql").write_text(sql, encoding="utf-8")
    mockar_bcb(mock_http, pasta_fixtures)
    antes = ids_execucao(conn_teste)

    with pytest.raises(runner.ErroExecucaoSql, match="gold_x.sql"):
        rodar(conn_teste, "bcb")

    [nova] = ids_execucao(conn_teste) - antes
    assert ler_execucao(conn_teste, nova)[0] == "falha"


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

