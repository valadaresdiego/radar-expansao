"""Malha municipal do IBGE (issue #38, PRD R13; spec.md §2.4, §3, §7): coletor, bronze → silver → gold,
role ``radar_app`` e ``dados.ler_malha``.

Sem rede: ``responses`` + fixtures reais da API de Malhas (AC, RR e DF, qualidade mínima) e o recorte
real da Localidades (``ibge_localidades_br``: AC, RR, AP e DF). Os de banco rodam em ``conn_teste``.
"""

import json
from contextlib import contextmanager

import pandas as pd
import pytest
import responses
import streamlit as st
from psycopg.types.json import Jsonb
from psycopg.types.numeric import FloatLoader
from responses import matchers

from src import pipeline
from src.app import dados
from src.ingestao import ibge, malha
from src.ingestao.http import calcular_hash, criar_sessao
from src.transformacao import runner

URL_AC = "https://servicodados.ibge.gov.br/api/v3/malhas/estados/12"
PARAMETROS = {
    "formato": "application/vnd.geo+json",
    "qualidade": "minima",
    "intrarregiao": "municipio",
}
UFS_FIXTURE = {12: "ibge_malhas_12_ac", 14: "ibge_malhas_14_rr", 53: "ibge_malhas_53_df"}
CODIGO_BRASILIA = "5300108"


def url_uf(uf_id: int) -> str:
    return f"https://servicodados.ibge.gov.br/api/v3/malhas/estados/{uf_id}"


def mockar_ufs(mock_http, pasta_fixtures, ufs=(12, 14, 53)) -> None:
    for uf in ufs:
        mock_http.get(
            url_uf(uf),
            body=(pasta_fixtures / f"{UFS_FIXTURE[uf]}.json").read_bytes(),
            content_type="application/vnd.geo+json",
            match=[matchers.query_param_matcher(PARAMETROS)],
        )


def nova_execucao(conn):
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'ibge', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


def gravar_localidades(conn, payload) -> None:
    texto = json.dumps(payload, ensure_ascii=False)
    conn.execute(
        ibge.SQL_INSERIR_LOCALIDADES,
        (
            nova_execucao(conn),
            ibge.ENDPOINT_LOCALIDADES,
            Jsonb(ibge.PARAMETROS_LOCALIDADES),
            ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES + "?view=nivelado",
            200,
            Jsonb(payload),
            calcular_hash(texto.encode()),
        ),
    )


@pytest.fixture
def localidades(conn_teste, carregar_fixture):
    """Bronze com a Localidades real (AC, RR, AP, DF). Devolve o payload."""
    payload = carregar_fixture("ibge_localidades_br")
    gravar_localidades(conn_teste, payload)
    return payload


@pytest.fixture
def execucao_id(conn_teste):
    return nova_execucao(conn_teste)


def contar_malhas(conn) -> int:
    return conn.execute("SELECT count(*) FROM bronze.ibge_malhas").fetchone()[0]


def gravar_malha(conn, uf_id: int, payload: dict, execucao_id) -> None:
    corpo = json.dumps(payload).encode()
    conn.execute(
        malha.SQL_INSERIR_MALHA,
        (
            execucao_id,
            malha.montar_endpoint(uf_id),
            Jsonb(malha.montar_parametros()),
            url_uf(uf_id),
            200,
            Jsonb(payload),
            calcular_hash(corpo),
            uf_id,
            malha.QUALIDADE_MALHA,
            malha.INTRARREGIAO_MALHA,
        ),
    )


# --- Coletor (bronze) ---------------------------------------------------------------------------


def test_coleta_uma_uf_com_url_e_particao_corretas(
    conn_teste, mock_http, pasta_fixtures, carregar_fixture, execucao_id
):
    mockar_ufs(mock_http, pasta_fixtures, ufs=(12,))

    inseridas = malha.coletar_malha_uf(conn_teste, execucao_id, 12, sessao=criar_sessao(0))

    assert inseridas == 1
    [chamada] = mock_http.calls
    assert chamada.request.url.startswith(URL_AC + "?")
    assert "qualidade=minima" in chamada.request.url and "intrarregiao=municipio" in chamada.request.url
    linha = conn_teste.execute(
        "SELECT fonte, endpoint, parametros, url, http_status, payload, payload_hash, uf_id,"
        " qualidade, intrarregiao, execucao_id FROM bronze.ibge_malhas"
    ).fetchone()
    assert linha[0] == "IBGE"
    assert linha[1] == "/api/v3/malhas/estados/12"
    assert linha[2] == PARAMETROS
    assert linha[3] == chamada.request.url
    assert linha[4] == 200
    assert linha[5] == carregar_fixture("ibge_malhas_12_ac")  # resposta inteira, sem transformar
    assert linha[6] == calcular_hash((pasta_fixtures / "ibge_malhas_12_ac.json").read_bytes())
    assert linha[7:10] == (12, "minima", "municipio")
    assert linha[10] == execucao_id


def test_coleta_completa_uma_chamada_por_uf_da_localidades(
    conn_teste, mock_http, pasta_fixtures, localidades, execucao_id
):
    ufs = sorted({m["UF-id"] for m in localidades})
    assert ufs == [12, 14, 16, 53]
    mockar_ufs(mock_http, pasta_fixtures, ufs=(12, 14, 53))
    mock_http.get(url_uf(16), body="nao achei", status=404)

    resultado = malha.coletar_malhas(conn_teste, execucao_id, incremental=False, sessao=criar_sessao(0))

    assert resultado.ufs == ufs and resultado.chamadas == 4
    assert resultado.inseridas == 3
    assert [f.uf_id for f in resultado.falhas] == [16]  # o erro de uma UF não derruba as demais
    assert resultado.falhas[0].status == 404 and resultado.falhas[0].url.startswith(url_uf(16))
    assert contar_malhas(conn_teste) == 3
    assert {l[0] for l in conn_teste.execute("SELECT uf_id FROM bronze.ibge_malhas").fetchall()} == {12, 14, 53}


def test_segunda_coleta_com_o_mesmo_hash_nao_duplica(
    conn_teste, mock_http, pasta_fixtures, localidades, execucao_id
):
    mock_http.assert_all_requests_are_fired = False
    mockar_ufs(mock_http, pasta_fixtures)
    mock_http.get(url_uf(16), body=b'{"type":"FeatureCollection","features":[]}',
                  content_type="application/vnd.geo+json")

    primeira = malha.coletar_malhas(conn_teste, execucao_id, incremental=False, sessao=criar_sessao(0))
    segunda = malha.coletar_malhas(conn_teste, execucao_id, incremental=False, sessao=criar_sessao(0))

    assert primeira.inseridas == 4 and segunda.inseridas == 0 and not segunda.falhas
    assert contar_malhas(conn_teste) == 4


def test_incremental_so_busca_ufs_sem_malha(conn_teste, mock_http, pasta_fixtures, localidades, execucao_id):
    gravar_malha(conn_teste, 12, json.loads((pasta_fixtures / "ibge_malhas_12_ac.json").read_text()), execucao_id)
    gravar_malha(conn_teste, 14, json.loads((pasta_fixtures / "ibge_malhas_14_rr.json").read_text()), execucao_id)
    gravar_malha(conn_teste, 16, {"type": "FeatureCollection", "features": []}, execucao_id)
    assert malha.listar_ufs_pendentes(conn_teste) == [53]
    mockar_ufs(mock_http, pasta_fixtures, ufs=(53,))  # só o DF é chamado; qualquer outra UF seria ConnectionError

    resultado = malha.coletar_malhas(conn_teste, execucao_id, incremental=True, sessao=criar_sessao(0))

    assert (resultado.ufs, resultado.chamadas, resultado.inseridas) == ([53], 1, 1)
    # tudo carregado: o incremental não faz nenhuma chamada (mock_http sem rotas)
    assert malha.coletar_malhas(conn_teste, execucao_id, incremental=True).chamadas == 0


def test_sem_localidades_na_bronze_nao_coleta_nada(conn_teste, mock_http, execucao_id):
    if conn_teste.execute("SELECT count(*) FROM bronze.ibge_localidades").fetchone()[0]:
        pytest.skip("bronze.ibge_localidades do banco de teste não está vazia")
    resultado = malha.coletar_malhas(conn_teste, execucao_id, incremental=False)
    assert resultado.ufs == [] and resultado.chamadas == 0


def test_etapa_do_pipeline_registra_sucesso_e_falha_sem_derrubar(
    conn_teste, mock_http, pasta_fixtures, localidades, execucao_id
):
    mockar_ufs(mock_http, pasta_fixtures, ufs=(12, 14, 53))
    mock_http.get(url_uf(16), body="erro interno", status=500)

    falhas = pipeline.coletar_malhas(conn_teste, execucao_id, criar_sessao(0), pausa=0, incremental=False)

    assert falhas == 1
    etapas = conn_teste.execute(
        "SELECT status, linhas_inseridas, detalhe FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND tabela = 'ibge_malhas' AND camada = 'bronze' ORDER BY id",
        (execucao_id,),
    ).fetchall()
    detalhes_falha = [e[2] for e in etapas if e[0] == "falha"]
    assert any("uf 16: " + url_uf(16) in d and "status=500" in d for d in detalhes_falha)
    assert any(e[1] == 3 for e in etapas)  # etapa da tabela, com as 3 UFs gravadas


# --- bronze → silver → gold ---------------------------------------------------------------------


def carregar_malha_e_transformar(conn, carregar_fixture, *, sem_malha=(), fora_da_dimensao=()):
    """Localidades real + malhas reais de AC, RR e DF; roda 10_silver e depois 20_gold/06_.

    ``sem_malha``: códigos tirados das Features (município sem geometria).
    ``fora_da_dimensao``: códigos tirados da Localidades (a Feature fica sem município na dimensão).
    """
    execucao_id = nova_execucao(conn)
    localidades = [
        m for m in carregar_fixture("ibge_localidades_br") if str(m["municipio-id"]) not in fora_da_dimensao
    ]
    gravar_localidades(conn, localidades)
    for uf_id, nome in UFS_FIXTURE.items():
        payload = carregar_fixture(nome)
        payload["features"] = [f for f in payload["features"] if f["properties"]["codarea"] not in sem_malha]
        gravar_malha(conn, uf_id, payload, execucao_id)
    params = {"execucao_id": execucao_id}
    runner.executar_pasta(conn, "10_silver", params)
    runner.executar_pasta(conn, "20_gold", params, prefixo="06_")
    return execucao_id


def etapa(conn, execucao_id, camada, tabela):
    return conn.execute(
        "SELECT status, linhas_inseridas, linhas_atualizadas, linhas_descartadas FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = %s AND tabela = %s",
        (execucao_id, camada, tabela),
    ).fetchone()


def test_gold_tem_um_poligono_por_municipio_com_codigo_de_7_digitos(conn_teste, carregar_fixture):
    execucao_id = carregar_malha_e_transformar(conn_teste, carregar_fixture)

    linhas = conn_teste.execute(
        "SELECT municipio_id, nome, uf_sigla, regiao_sigla, geometria FROM gold.malha_municipio ORDER BY 1"
    ).fetchall()
    assert len(linhas) == 22 + 15 + 1  # AC, RR e DF das fixtures
    assert all(len(l[0]) == 7 and l[0].isdigit() for l in linhas)
    assert conn_teste.execute(
        "SELECT format_type(atttypid, atttypmod) FROM pg_attribute"
        " WHERE attrelid = 'gold.malha_municipio'::regclass AND attname = 'municipio_id'"
    ).fetchone()[0] == "character(7)"
    por_id = {l[0]: l for l in linhas}
    brasilia = por_id[CODIGO_BRASILIA]
    assert brasilia[1:4] == ("Brasília", "DF", "CO")
    assert por_id["1200013"][1:4] == ("Acrelândia", "AC", "N")
    assert all(l[4]["type"] in ("Polygon", "MultiPolygon") and l[4]["coordinates"] for l in linhas)
    assert etapa(conn_teste, execucao_id, "silver", "dim_malha_municipio") == ("sucesso", 38, 0, 0)
    assert etapa(conn_teste, execucao_id, "gold", "malha_municipio") == ("sucesso", 38, None, 0) or \
        etapa(conn_teste, execucao_id, "gold", "malha_municipio")[:2] == ("sucesso", 38)


def test_municipio_sem_geometria_fica_fora_da_gold(conn_teste, carregar_fixture):
    carregar_malha_e_transformar(conn_teste, carregar_fixture, sem_malha={"1200013"})

    assert conn_teste.execute("SELECT count(*) FROM gold.malha_municipio").fetchone()[0] == 37
    assert conn_teste.execute(
        "SELECT count(*) FROM gold.malha_municipio WHERE municipio_id = '1200013'"
    ).fetchone()[0] == 0
    # o município continua na dimensão: só não tem o que desenhar
    assert conn_teste.execute(
        "SELECT count(*) FROM silver.dim_municipio WHERE municipio_id = '1200013'"
    ).fetchone()[0] == 1


def test_feature_sem_municipio_na_dimensao_e_descartada_e_contada(conn_teste, carregar_fixture):
    execucao_id = carregar_malha_e_transformar(conn_teste, carregar_fixture, fora_da_dimensao={"1200013"})

    assert etapa(conn_teste, execucao_id, "silver", "dim_malha_municipio") == ("sucesso", 37, 0, 1)
    assert conn_teste.execute("SELECT count(*) FROM gold.malha_municipio").fetchone()[0] == 37


def test_silver_e_idempotente_e_so_atualiza_geometria_que_mudou(conn_teste, carregar_fixture):
    carregar_malha_e_transformar(conn_teste, carregar_fixture)
    segunda = nova_execucao(conn_teste)
    runner.executar_pasta(conn_teste, "10_silver", {"execucao_id": segunda})
    assert etapa(conn_teste, segunda, "silver", "dim_malha_municipio") == ("sucesso", 0, 0, 0)

    # nova versão da malha do AC (mesma UF, hash novo): vale a mais recente, uma linha atualizada
    payload = carregar_fixture("ibge_malhas_12_ac")
    payload["features"][0]["geometry"]["coordinates"][0][0][0] += 0.5
    gravar_malha(conn_teste, 12, payload, segunda)
    terceira = nova_execucao(conn_teste)
    runner.executar_pasta(conn_teste, "10_silver", {"execucao_id": terceira})
    assert etapa(conn_teste, terceira, "silver", "dim_malha_municipio") == ("sucesso", 0, 1, 0)

    runner.executar_pasta(conn_teste, "20_gold", {}, prefixo="06_")
    runner.executar_pasta(conn_teste, "20_gold", {}, prefixo="06_")  # sincronizada, sem duplicar
    assert conn_teste.execute("SELECT count(*) FROM gold.malha_municipio").fetchone()[0] == 38


# --- gold sincronizada, sem regravar o que não mudou (issue #93) ---------------------------------


def escritas_na_gold(conn) -> tuple[int, int, int, int]:
    """Linhas inseridas, atualizadas e apagadas em gold.malha_municipio nesta transação, e o relfilenode.

    O ``conn_teste`` roda tudo numa transação só, então ``xmin`` e ``now()`` não distinguem uma linha
    regravada; os contadores da transação, sim. O relfilenode muda com ``TRUNCATE``.
    """
    return conn.execute(
        "SELECT pg_stat_get_xact_tuples_inserted(o), pg_stat_get_xact_tuples_updated(o),"
        "       pg_stat_get_xact_tuples_deleted(o), pg_relation_filenode(o)"
        " FROM (SELECT 'gold.malha_municipio'::regclass::oid AS o) AS t"
    ).fetchone()


def rodar_silver_e_gold_da_malha(conn) -> object:
    execucao_id = nova_execucao(conn)
    params = {"execucao_id": execucao_id}
    runner.executar_pasta(conn, "10_silver", params)
    runner.executar_pasta(conn, "20_gold", params, prefixo="06_")
    return execucao_id


def detalhe_da_etapa(conn, execucao_id):
    return conn.execute(
        "SELECT detalhe FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'gold' AND tabela = 'malha_municipio'",
        (execucao_id,),
    ).fetchone()[0]


def test_gold_sem_mudanca_na_silver_nao_regrava_a_malha(conn_teste, carregar_fixture):
    """Execução do BCB: a malha não muda, então nenhuma linha da gold é escrita (nem TRUNCATE)."""
    carregar_malha_e_transformar(conn_teste, carregar_fixture)
    antes = escritas_na_gold(conn_teste)

    execucao_id = rodar_silver_e_gold_da_malha(conn_teste)

    assert escritas_na_gold(conn_teste) == antes
    assert etapa(conn_teste, execucao_id, "gold", "malha_municipio") == ("sucesso", 0, 0, 0)
    assert detalhe_da_etapa(conn_teste, execucao_id) is None
    assert conn_teste.execute("SELECT count(*) FROM gold.malha_municipio").fetchone()[0] == 38


def test_geometria_nova_na_silver_chega_a_gold_na_mesma_execucao(conn_teste, carregar_fixture):
    primeira = carregar_malha_e_transformar(conn_teste, carregar_fixture)
    payload = carregar_fixture("ibge_malhas_12_ac")
    payload["features"][0]["geometry"]["coordinates"][0][0][0] += 0.5
    municipio = payload["features"][0]["properties"]["codarea"]
    gravar_malha(conn_teste, 12, payload, primeira)
    inseridas, atualizadas, apagadas, filenode = escritas_na_gold(conn_teste)

    execucao_id = rodar_silver_e_gold_da_malha(conn_teste)

    assert escritas_na_gold(conn_teste) == (inseridas, atualizadas + 1, apagadas, filenode)
    assert etapa(conn_teste, execucao_id, "gold", "malha_municipio") == ("sucesso", 0, 1, 0)
    geometria = conn_teste.execute(
        "SELECT geometria FROM gold.malha_municipio WHERE municipio_id = %s", (municipio,)
    ).fetchone()[0]
    assert geometria == payload["features"][0]["geometry"]


def test_nome_novo_na_dimensao_chega_a_gold(conn_teste, carregar_fixture):
    """A gold copia o nome do município: renomear na Localidades também atualiza a malha."""
    carregar_malha_e_transformar(conn_teste, carregar_fixture)
    localidades = carregar_fixture("ibge_localidades_br")
    alvo = next(m for m in localidades if str(m["municipio-id"]) == "1200013")
    alvo["municipio-nome"] = "Acrelândia do Teste"
    gravar_localidades(conn_teste, localidades)

    execucao_id = rodar_silver_e_gold_da_malha(conn_teste)

    assert etapa(conn_teste, execucao_id, "gold", "malha_municipio") == ("sucesso", 0, 1, 0)
    assert conn_teste.execute(
        "SELECT nome FROM gold.malha_municipio WHERE municipio_id = '1200013'"
    ).fetchone()[0] == "Acrelândia do Teste"


def test_municipio_que_sai_da_silver_sai_da_gold(conn_teste, carregar_fixture):
    """Mesmo estado final de uma reconstrução: o que não está mais na silver é apagado da gold."""
    carregar_malha_e_transformar(conn_teste, carregar_fixture)
    conn_teste.execute("DELETE FROM silver.dim_malha_municipio WHERE municipio_id = '1200013'")
    execucao_id = nova_execucao(conn_teste)

    runner.executar_pasta(conn_teste, "20_gold", {"execucao_id": execucao_id}, prefixo="06_")

    assert conn_teste.execute(
        "SELECT count(*) FROM gold.malha_municipio WHERE municipio_id = '1200013'"
    ).fetchone()[0] == 0
    assert etapa(conn_teste, execucao_id, "gold", "malha_municipio") == ("sucesso", 0, 0, 0)
    assert detalhe_da_etapa(conn_teste, execucao_id) == "1 removida(s): sem geometria na silver"


def test_bronze_vazia_deixa_a_gold_vazia(conn_teste, carregar_fixture):
    if contar_malhas(conn_teste):
        pytest.skip("bronze.ibge_malhas do banco de teste não está vazia")
    gravar_localidades(conn_teste, carregar_fixture("ibge_localidades_br"))
    execucao_id = nova_execucao(conn_teste)
    runner.executar_pasta(conn_teste, "10_silver", {"execucao_id": execucao_id})
    runner.executar_pasta(conn_teste, "20_gold", {"execucao_id": execucao_id}, prefixo="06_")
    assert conn_teste.execute("SELECT count(*) FROM gold.malha_municipio").fetchone()[0] == 0
    assert etapa(conn_teste, execucao_id, "silver", "dim_malha_municipio")[:2] == ("sucesso", 0)


# --- Role radar_app -----------------------------------------------------------------------------


@contextmanager
def como_radar_app(conn):
    with conn.transaction():
        conn.execute("SET LOCAL ROLE radar_app")
        yield
        conn.execute("RESET ROLE")


def test_radar_app_le_a_gold_da_malha(conn_teste, carregar_fixture):
    carregar_malha_e_transformar(conn_teste, carregar_fixture)
    with como_radar_app(conn_teste):
        assert conn_teste.execute("SELECT count(*) FROM gold.malha_municipio").fetchone()[0] == 38


@pytest.mark.parametrize("tabela", ["bronze.ibge_malhas", "silver.dim_malha_municipio"])
def test_radar_app_nao_le_bronze_nem_silver_da_malha(conn_teste, tabela):
    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
        with como_radar_app(conn_teste):
            conn_teste.execute(f"SELECT 1 FROM {tabela} LIMIT 1")


def test_radar_app_nao_escreve_na_gold_da_malha(conn_teste):
    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with como_radar_app(conn_teste):
            conn_teste.execute("DELETE FROM gold.malha_municipio")


# --- dados.ler_malha ----------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def test_ler_malha_passa_filtros_como_parametros(monkeypatch):
    chamadas = []
    monkeypatch.setattr(dados, "executar_consulta", lambda sql, params=None: chamadas.append((sql, params)) or pd.DataFrame())

    dados.ler_malha("MG", None)
    dados.ler_malha(None, "SE")
    dados.ler_malha()

    assert chamadas == [
        (dados.SQL_MALHA, {"uf": "MG", "regiao": None}),
        (dados.SQL_MALHA, {"uf": None, "regiao": "SE"}),
        (dados.SQL_MALHA, {"uf": None, "regiao": None}),
    ]
    assert "MG" not in dados.SQL_MALHA and "{" not in dados.SQL_MALHA
    assert "gold.malha_municipio" in dados.SQL_MALHA


def test_ler_malha_como_radar_app_filtra_por_uf_e_regiao(conn_teste, carregar_fixture, monkeypatch):
    carregar_malha_e_transformar(conn_teste, carregar_fixture)
    conn_teste.adapters.register_loader("numeric", FloatLoader)

    def executar(sql, params=None):
        with como_radar_app(conn_teste):
            cur = conn_teste.execute(sql, params)
            return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])

    monkeypatch.setattr(dados, "executar_consulta", executar)

    ac = dados.ler_malha("AC", None)
    assert list(ac.columns) == ["municipio_id", "nome", "uf_sigla", "regiao_sigla", "geometria"]
    assert len(ac) == 22 and set(ac["uf_sigla"]) == {"AC"}
    assert isinstance(ac["geometria"].iloc[0], dict) and ac["geometria"].iloc[0]["type"] == "Polygon"
    assert len(dados.ler_malha(None, "N")) == 22 + 15
    assert len(dados.ler_malha(None, "CO")) == 1
    assert dados.ler_malha("AC", "CO").empty  # filtros se cruzam
    assert len(dados.ler_malha()) == 38
