"""Testes da carga incremental por watermark (issue #33, spec.md §7).

Sem rede: ``responses`` + fixtures reais. O watermark vem da silver, que a maioria dos testes semeia
dentro da transação desfeita no fim (``conn_teste``). Os testes de ponta a ponta (issue #62) rodam
duas execuções seguidas com a ``10_silver/`` de verdade, sem semear nada. Requisição sem mock vira
``ConnectionError``: é assim que os testes provam que uma chamada NÃO aconteceu.
"""

import copy
import json
import re
import shutil
from datetime import date, datetime
from urllib.parse import unquote

import pytest
import requests
import responses
from psycopg.types.json import Jsonb
from responses import matchers

from src import pipeline
from src.ingestao import bcb, ibge, malha
from src.ingestao.http import criar_sessao
from src.transformacao import runner
from tests.apoio import DATA_REFERENCIA, montar_localidades_de

URL_432 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados"
URL_10813 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.10813/dados"
URL_LOCALIDADES = ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES
BASE_AGREGADOS = ibge.IBGE_URL_BASE + ibge.ENDPOINT_AGREGADOS
JSON = "application/json"


def corpo(pasta_fixtures, nome: str) -> bytes:
    return (pasta_fixtures / f"{nome}.json").read_bytes()


def url_enviada(url: str) -> str:
    """URL como o ``requests`` a envia (o ``|`` do caminho vira ``%7C``); é a que o mock casa."""
    return requests.Request("GET", url).prepare().url


def rodar(conn, fonte, data_final_bcb=DATA_REFERENCIA, **kwargs):
    return pipeline.executar(
        conn, fonte, gatilho="manual", sessao=criar_sessao(0), pausa=0, data_final_bcb=data_final_bcb, **kwargs
    )


def etapas(conn, execucao_id):
    return conn.execute(
        "SELECT camada, tabela, status, linhas_inseridas, detalhe FROM ops.execucao_etapa"
        " WHERE execucao_id = %s ORDER BY id",
        (execucao_id,),
    ).fetchall()


def contar(conn, tabela: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0]


@pytest.fixture
def execucao_id(conn_teste):
    return conn_teste.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'incremental')"
        " RETURNING execucao_id"
    ).fetchone()[0]


# --- semeadura da silver ---------------------------------------------------------


def semear_calendario(conn, *datas: date) -> None:
    for dia in datas:
        conn.execute(
            "INSERT INTO silver.dim_calendario"
            " (data, ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util)"
            " VALUES (%s, %s, %s, %s, 'mes', date_trunc('month', %s::date), 1, true)"
            " ON CONFLICT DO NOTHING",
            (dia, dia.year, (dia.month - 1) // 3 + 1, dia.month, dia),
        )


def semear_macro(conn, indicador: str, dia: date) -> None:
    semear_calendario(conn, dia)
    conn.execute(
        "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES (%s, %s, 1)",
        (indicador, dia),
    )


def gravar_malha_vazia(conn, ufs) -> None:
    """Malha já na bronze para ``ufs``: a coleta incremental da malha (#38) não faz chamada."""
    execucao_id = conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'ibge', 'full') RETURNING execucao_id"
    ).fetchone()[0]
    for uf in ufs:
        conn.execute(
            malha.SQL_INSERIR_MALHA,
            (execucao_id, malha.montar_endpoint(uf), Jsonb(malha.montar_parametros()), "u", 200,
             Jsonb({"type": "FeatureCollection", "features": []}), f"hash-{uf}", uf,
             malha.QUALIDADE_MALHA, malha.INTRARREGIAO_MALHA),
        )


@pytest.fixture
def malha_carregada(conn_teste):
    """Malha já na bronze para as UFs da fixture da Localidades."""
    gravar_malha_vazia(conn_teste, (12, 14, 16, 53))


def semear_municipal(conn, indicador: str, ano: int) -> None:
    semear_calendario(conn, date(ano, 1, 1))
    conn.execute(
        "INSERT INTO silver.dim_regiao VALUES (1, 'XX', 'Regiao teste') ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO silver.dim_uf VALUES (99, 'ZZ', 'UF teste', 1) ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO silver.dim_municipio (municipio_id, nome, uf_id) VALUES ('9900001', 'Teste', 99)"
        " ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor)"
        " VALUES ('9900001', %s, %s, 1)",
        (ano, indicador),
    )


# --- BCB ---------------------------------------------------------------------------


def mockar_bcb_janela(mock_http, pasta_fixtures, inicial: str, final: str):
    """Mock das duas séries só para a janela ``inicial``-``final`` (``dd/mm/aaaa``)."""
    params = {"formato": "json", "dataInicial": inicial, "dataFinal": final}
    for url, nome in ((URL_432, "bcb_432"), (URL_10813, "bcb_10813")):
        mock_http.get(
            url,
            body=corpo(pasta_fixtures, nome),
            content_type=JSON,
            match=[matchers.query_param_matcher(params)],
        )


def test_watermark_bcb_em_2026_11_30_busca_desde_20_11_2026(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql
):
    semear_macro(conn_teste, "selic_meta", date(2026, 11, 30))
    semear_macro(conn_teste, "dolar", date(2026, 11, 30))
    mockar_bcb_janela(mock_http, pasta_fixtures, "20/11/2026", "03/12/2026")  # qualquer outra janela falha

    resultado = rodar(conn_teste, "bcb")

    assert resultado.status == "sucesso"
    assert len(mock_http.calls) == 2  # uma janela por série
    assert {c.request.params["dataInicial"] for c in mock_http.calls} == {"20/11/2026"}


def test_bcb_sem_watermark_busca_desde_data_inicio_carga(conn_teste, mock_http, pasta_fixtures):
    inicio = conn_teste.execute(
        "SELECT data_inicio_carga FROM silver.dim_indicador WHERE indicador = 'selic_meta'"
    ).fetchone()[0]
    mock_http.get(URL_432, body=corpo(pasta_fixtures, "bcb_432"), content_type=JSON)
    execucao = conn_teste.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'bcb', 'incremental')"
        " RETURNING execucao_id"
    ).fetchone()[0]

    bcb.coletar_serie(
        conn_teste, execucao, "selic_meta", data_final=DATA_REFERENCIA, sessao=criar_sessao(0), incremental=True
    )

    assert mock_http.calls[0].request.params["dataInicial"] == inicio.strftime("%d/%m/%Y")


def test_full_ignora_o_watermark_do_bcb(conn_teste, mock_http, pasta_fixtures, sem_pastas_sql):
    semear_macro(conn_teste, "selic_meta", date(2026, 11, 30))
    semear_macro(conn_teste, "dolar", date(2026, 11, 30))
    mock_http.get(URL_432, body=corpo(pasta_fixtures, "bcb_432"), content_type=JSON)
    mock_http.get(URL_10813, body=corpo(pasta_fixtures, "bcb_10813"), content_type=JSON)

    resultado = rodar(conn_teste, "bcb", full=True)

    assert resultado.status == "sucesso"
    assert mock_http.calls[0].request.params["dataInicial"] != "20/11/2026"
    assert conn_teste.execute(
        "SELECT modo FROM ops.execucao WHERE execucao_id = %s", (resultado.execucao_id,)
    ).fetchone()[0] == "full"


def test_duas_execucoes_bcb_no_mesmo_dia_gravam_zero_na_segunda(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql
):
    semear_macro(conn_teste, "selic_meta", date(2026, 11, 30))
    semear_macro(conn_teste, "dolar", date(2026, 11, 30))
    mockar_bcb_janela(mock_http, pasta_fixtures, "20/11/2026", "03/12/2026")

    primeira = rodar(conn_teste, "bcb")
    linhas = contar(conn_teste, "bronze.bcb_sgs")
    segunda = rodar(conn_teste, "bcb")

    assert linhas == 2 and contar(conn_teste, "bronze.bcb_sgs") == linhas
    assert etapas(conn_teste, primeira.execucao_id)[0][3] == 2
    assert etapas(conn_teste, segunda.execucao_id)[0][3] == 0
    assert segunda.status == "sucesso"


# --- IBGE --------------------------------------------------------------------------


def periodos_com_2027(carregar_fixture) -> list[dict]:
    periodos = carregar_fixture("ibge_6579_periodos")
    assert periodos[-1]["id"] == "2026"
    return periodos + [{"id": "2027", "literals": ["2027"], "modificacao": "01/12/2026"}]


def mockar_localidades_e_periodos(mock_http, pasta_fixtures, periodos_json: bytes):
    mock_http.get(URL_LOCALIDADES, body=corpo(pasta_fixtures, "ibge_localidades_br"), content_type=JSON)
    mock_http.get(f"{BASE_AGREGADOS}/6579/periodos", body=periodos_json, content_type=JSON)


@pytest.fixture
def so_populacao_estimada(monkeypatch):
    monkeypatch.setattr(
        pipeline, "listar_indicadores",
        lambda conn, fonte: ["populacao_estimada"] if fonte == "IBGE" else [],
    )


def test_sem_periodo_novo_so_chama_periodos_e_localidades_e_reconstroi_a_gold(
    conn_teste, mock_http, pasta_fixtures, sem_pastas_sql, so_populacao_estimada, malha_carregada
):
    semear_municipal(conn_teste, "populacao_estimada", 2026)  # a 6579 termina em 2026
    mockar_localidades_e_periodos(mock_http, pasta_fixtures, corpo(pasta_fixtures, "ibge_6579_periodos"))
    (sem_pastas_sql / "20_gold" / "01_x.sql").write_text(
        "INSERT INTO ops.execucao_etapa (execucao_id, camada, tabela, status)"
        " VALUES (current_setting('radar.execucao_id')::uuid, 'gold', 'gold_reconstruida', 'sucesso');",
        encoding="utf-8",
    )

    resultado = rodar(conn_teste, "ibge")

    assert resultado.status == "sucesso"
    urls = [c.request.url for c in mock_http.calls]
    assert urls == [URL_LOCALIDADES + "?view=nivelado", f"{BASE_AGREGADOS}/6579/periodos"]
    por_tabela = {e[1]: e for e in etapas(conn_teste, resultado.execucao_id)}
    assert por_tabela["ibge_agregados"][3] == 0
    assert por_tabela["ibge_agregados"][4].startswith("0 chamada(s) de dados")
    assert "gold_reconstruida" in por_tabela  # a gold roda mesmo sem dado novo
    assert contar(conn_teste, "bronze.ibge_agregados") == 0


def test_surge_2027_na_6579_busca_periodos_2026_e_2027(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, sem_pastas_sql, so_populacao_estimada, malha_carregada
):
    semear_municipal(conn_teste, "populacao_estimada", 2026)
    periodos_json = json.dumps(periodos_com_2027(carregar_fixture)).encode()
    mockar_localidades_e_periodos(mock_http, pasta_fixtures, periodos_json)
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", body=corpo(pasta_fixtures, "ibge_6579_metadados"),
                  content_type=JSON)
    ufs = sorted({m["UF-id"] for m in carregar_fixture("ibge_localidades_br")})
    for uf in ufs:  # só estas URLs, com exatamente 2026|2027, são aceitas
        mock_http.get(
            url_enviada(f"{BASE_AGREGADOS}/6579/periodos/2026|2027/variaveis/9324?localidades=N6[N3[{uf}]]"),
            body=corpo(pasta_fixtures, "ibge_6579_mg"),
            content_type=JSON,
        )

    resultado = rodar(conn_teste, "ibge")

    assert resultado.status == "sucesso"
    por_tabela = {e[1]: e for e in etapas(conn_teste, resultado.execucao_id)}
    assert por_tabela["ibge_agregados"][4].startswith(f"{len(ufs)} chamada(s) de dados")
    periodos_gravados = conn_teste.execute("SELECT DISTINCT periodos FROM bronze.ibge_agregados").fetchall()
    assert periodos_gravados == [("2026|2027",)]


def test_duas_execucoes_ibge_no_mesmo_dia_gravam_zero_na_segunda(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, sem_pastas_sql, so_populacao_estimada, malha_carregada
):
    semear_municipal(conn_teste, "populacao_estimada", 2026)
    mockar_localidades_e_periodos(
        mock_http, pasta_fixtures, json.dumps(periodos_com_2027(carregar_fixture)).encode()
    )
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", body=corpo(pasta_fixtures, "ibge_6579_metadados"),
                  content_type=JSON)
    for uf in sorted({m["UF-id"] for m in carregar_fixture("ibge_localidades_br")}):
        mock_http.get(
            url_enviada(f"{BASE_AGREGADOS}/6579/periodos/2026|2027/variaveis/9324?localidades=N6[N3[{uf}]]"),
            body=corpo(pasta_fixtures, "ibge_6579_mg"),
            content_type=JSON,
        )

    primeira = rodar(conn_teste, "ibge")
    segunda = rodar(conn_teste, "ibge")

    def linhas(resultado):
        return {e[1]: e[3] for e in etapas(conn_teste, resultado.execucao_id) if e[0] == "bronze"}

    assert linhas(primeira)["ibge_agregados"] > 0
    assert linhas(segunda) == {"ibge_localidades": 0, "ibge_agregados": 0, "ibge_malhas": 0}


def test_full_ignora_o_watermark_do_ibge(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, sem_pastas_sql, so_populacao_estimada, malha_carregada
):
    semear_municipal(conn_teste, "populacao_estimada", 2026)
    mockar_localidades_e_periodos(mock_http, pasta_fixtures, corpo(pasta_fixtures, "ibge_6579_periodos"))
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", body=corpo(pasta_fixtures, "ibge_6579_metadados"),
                  content_type=JSON)
    todos = "|".join(p["id"] for p in carregar_fixture("ibge_6579_periodos"))
    for uf in sorted({m["UF-id"] for m in carregar_fixture("ibge_localidades_br")}):
        mock_http.get(
            url_enviada(f"{BASE_AGREGADOS}/6579/periodos/{todos}/variaveis/9324?localidades=N6[N3[{uf}]]"),
            body=corpo(pasta_fixtures, "ibge_6579_mg"),
            content_type=JSON,
        )

    for uf in (12, 14, 16, 53):  # --full também recoleta a malha (as respostas iguais não duplicam)
        mock_http.get(
            f"{ibge.IBGE_URL_BASE}/api/v3/malhas/estados/{uf}",
            body=b'{"type": "FeatureCollection", "features": []}',
            content_type="application/vnd.geo+json",
        )

    resultado = rodar(conn_teste, "ibge", full=True)

    assert resultado.status == "sucesso"
    assert conn_teste.execute("SELECT DISTINCT periodos FROM bronze.ibge_agregados").fetchall() == [(todos,)]


# --- ponta a ponta: duas execuções com a silver real (issue #62) -------------------
#
# Nada é semeado: a primeira execução grava bronze e silver, e a segunda tem de achar o watermark
# nessa silver. A "API" devolve a fixture real cortada no que foi pedido (períodos ou datas), como a
# API de verdade faz. Se a silver não fosse atualizada entre as duas, a segunda não teria watermark e
# pediria tudo de novo: os testes falham.


@pytest.fixture
def so_silver(monkeypatch, tmp_path):
    """``sql/`` só com a ``10_silver/`` real: bronze → silver de verdade, sem qualidade nem gold."""
    shutil.copytree(runner.PASTA_SQL / "10_silver", tmp_path / "10_silver")
    for vazia in ("20_gold", "90_qualidade"):
        (tmp_path / vazia).mkdir()
    monkeypatch.setattr(runner, "PASTA_SQL", tmp_path)


def ler_data_bcb(texto: str) -> date:
    return datetime.strptime(texto, bcb.FORMATO_DATA).date()


def responder_bcb(dias: list[dict]):
    """SGS a partir da fixture real: só os dias entre ``dataInicial`` e ``dataFinal``."""

    def responder(request):
        inicio, fim = (ler_data_bcb(request.params[p]) for p in ("dataInicial", "dataFinal"))
        return 200, {}, json.dumps([d for d in dias if inicio <= ler_data_bcb(d["data"]) <= fim])

    return responder


def periodos_pedidos(url: str) -> str:
    """``2025|2026`` de ``.../periodos/2025%7C2026/variaveis/...``."""
    return unquote(url).split("/periodos/")[1].split("/")[0]


def responder_agregado(payload: list[dict]):
    """Agregados a partir da fixture real: cada série só com os períodos pedidos na URL."""

    def responder(request):
        pedidos = set(periodos_pedidos(request.url).split("|"))
        resposta = copy.deepcopy(payload)
        for variavel in resposta:
            for resultado in variavel["resultados"]:
                for serie in resultado["series"]:
                    serie["serie"] = {p: v for p, v in serie["serie"].items() if p in pedidos}
        return 200, {}, json.dumps(resposta, ensure_ascii=False)

    return responder


def test_ponta_a_ponta_bcb_segunda_execucao_parte_da_silver_da_primeira(
    conn_teste, mock_http, carregar_fixture, so_silver
):
    for url, nome in ((URL_432, "bcb_432"), (URL_10813, "bcb_10813")):
        mock_http.add_callback(responses.GET, url, callback=responder_bcb(carregar_fixture(nome)), content_type=JSON)

    primeira = rodar(conn_teste, "bcb", data_final_bcb=date(2026, 11, 30))  # silver vazia: desde 2019
    na_primeira = len(mock_http.calls)
    assert bcb.ler_watermark(conn_teste, "selic_meta") == date(2026, 11, 30)
    assert bcb.ler_watermark(conn_teste, "dolar") == date(2026, 11, 30)

    segunda = rodar(conn_teste, "bcb", data_final_bcb=date(2026, 12, 3))

    janelas = [(c.request.params["dataInicial"], c.request.params["dataFinal"]) for c in mock_http.calls[na_primeira:]]
    assert janelas == [("20/11/2026", "03/12/2026")] * 2  # 30/11 menos 10 dias, uma janela por série
    assert (primeira.status, segunda.status) == ("sucesso", "sucesso")
    assert bcb.ler_watermark(conn_teste, "selic_meta") == date(2026, 12, 3)
    assert bcb.ler_watermark(conn_teste, "dolar") == date(2026, 12, 3)


def test_ponta_a_ponta_ibge_segunda_execucao_pede_so_2025_e_2026(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, so_silver, so_populacao_estimada
):
    pop_mg = carregar_fixture("ibge_6579_mg")  # séries de 2024 a 2026
    periodos = carregar_fixture("ibge_6579_periodos")
    assert periodos[-1]["id"] == "2026"
    ate_2025 = [p for p in periodos if p["id"] != "2026"]
    gravar_malha_vazia(conn_teste, (31,))
    mock_http.get(URL_LOCALIDADES, json=montar_localidades_de(pop_mg))
    mock_http.get(f"{BASE_AGREGADOS}/6579/periodos", json=ate_2025)
    mock_http.get(f"{BASE_AGREGADOS}/6579/metadados", body=corpo(pasta_fixtures, "ibge_6579_metadados"),
                  content_type=JSON)
    mock_http.add_callback(
        responses.GET,
        re.compile(re.escape(f"{BASE_AGREGADOS}/6579/periodos/") + r"[^/]+/variaveis/9324\?"),
        callback=responder_agregado(pop_mg),
        content_type=JSON,
    )
    populacao = ibge.ler_indicador_ibge(conn_teste, "populacao_estimada")

    def pedidos_de_dados(chamadas) -> set[str]:
        return {periodos_pedidos(c.request.url) for c in chamadas if "/variaveis/" in c.request.url}

    primeira = rodar(conn_teste, "ibge")  # silver vazia: todos os períodos até 2025
    na_primeira = len(mock_http.calls)
    assert pedidos_de_dados(mock_http.calls) == {"|".join(p["id"] for p in ate_2025)}
    assert ibge.ler_watermark(conn_teste, populacao) == "2025"

    mock_http.replace(responses.GET, f"{BASE_AGREGADOS}/6579/periodos", json=periodos)  # sai 2026
    segunda = rodar(conn_teste, "ibge")

    assert pedidos_de_dados(mock_http.calls[na_primeira:]) == {"2025|2026"}
    assert (primeira.status, segunda.status) == ("sucesso", "sucesso")
    assert ibge.ler_watermark(conn_teste, populacao) == "2026"


# --- funções puras e leitura do watermark ----------------------------------------


@pytest.mark.parametrize(
    "disponiveis, watermark, esperado",
    [
        (["2024", "2025", "2026"], None, ["2024", "2025", "2026"]),
        (["2024", "2025", "2026"], "2026", []),
        (["2024", "2025", "2026", "2027"], "2026", ["2026", "2027"]),
        (["2024", "2025", "2026", "2027", "2028"], "2025", ["2025", "2026", "2027", "2028"]),
        (["2010", "2022", "2030"], "2022", ["2022", "2030"]),
        (["202609", "202610", "202611"], "202610", ["202610", "202611"]),
        ([], "2026", []),
    ],
)
def test_selecionar_periodos_novos(disponiveis, watermark, esperado):
    assert ibge.selecionar_periodos_novos(disponiveis, watermark) == esperado


def test_watermark_do_ibge_municipal_e_macro(conn_teste):
    populacao = ibge.ler_indicador_ibge(conn_teste, "populacao_estimada")
    ipca = ibge.ler_indicador_ibge(conn_teste, "ipca_mensal")
    assert ibge.ler_watermark(conn_teste, populacao) is None
    assert ibge.ler_watermark(conn_teste, ipca) is None

    semear_municipal(conn_teste, "populacao_estimada", 2025)
    semear_municipal(conn_teste, "populacao_estimada", 2026)
    semear_macro(conn_teste, "ipca_mensal", date(2026, 9, 1))
    semear_macro(conn_teste, "ipca_mensal", date(2026, 10, 1))

    assert ibge.ler_watermark(conn_teste, populacao) == "2026"
    assert ibge.ler_watermark(conn_teste, ipca) == "202610"


def test_ipca_sem_periodo_novo_nao_chama_dados(conn_teste, mock_http, pasta_fixtures, execucao_id):
    semear_macro(conn_teste, "ipca_mensal", date(2026, 10, 1))
    periodos = [{"id": "202609"}, {"id": "202610"}]
    mock_http.get(f"{BASE_AGREGADOS}/7060/periodos", body=json.dumps(periodos).encode(), content_type=JSON)

    resultado = ibge.coletar_agregado(
        conn_teste, execucao_id, "ipca_mensal", sessao=criar_sessao(0), pausa=0, incremental=True
    )

    assert (resultado.chamadas, resultado.inseridas) == (0, 0)
    assert len(mock_http.calls) == 1
