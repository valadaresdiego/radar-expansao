"""Testes do coletor BCB SGS (issue #11). Sem rede: ``responses`` + fixtures reais."""

import json
from datetime import date

import pytest
from responses import matchers

from src.ingestao import bcb
from src.ingestao.http import ErroColeta, calcular_hash

URL_432 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados"
URL_10813 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.10813/dados"


def _params(inicio: str, fim: str) -> dict:
    return {"formato": "json", "dataInicial": inicio, "dataFinal": fim}


def _mock(mock_http, url, corpo, inicio, fim, **kw):
    mock_http.get(
        url,
        body=corpo,
        content_type="application/json",
        match=[matchers.query_param_matcher(_params(inicio, fim))],
        **kw,
    )


def _corpo(pasta_fixtures, codigo) -> bytes:
    return (pasta_fixtures / f"bcb_{codigo}.json").read_bytes()


def criar_execucao(conn):
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


# ---------- gerar_janelas (unitário) ----------

def test_janelas_2019_ate_hoje_sao_duas():
    assert bcb.gerar_janelas(date(2019, 1, 1), date(2026, 12, 3)) == [
        (date(2019, 1, 1), date(2023, 12, 31)),
        (date(2024, 1, 1), date(2026, 12, 3)),
    ]


def test_janela_unica_quando_cabe():
    assert bcb.gerar_janelas(date(2026, 9, 3), date(2026, 12, 3)) == [(date(2026, 9, 3), date(2026, 12, 3))]
    assert bcb.gerar_janelas(date(2026, 1, 1), date(2026, 1, 1)) == [(date(2026, 1, 1), date(2026, 1, 1))]


def test_janela_de_exatamente_5_anos_e_um_dia_vira_duas():
    assert bcb.gerar_janelas(date(2019, 1, 1), date(2024, 1, 1)) == [
        (date(2019, 1, 1), date(2023, 12, 31)),
        (date(2024, 1, 1), date(2024, 1, 1)),
    ]
    assert len(bcb.gerar_janelas(date(2019, 1, 1), date(2023, 12, 31))) == 1


def test_janelas_contiguas_sem_buraco_e_no_maximo_5_anos():
    janelas = bcb.gerar_janelas(date(2000, 3, 15), date(2026, 12, 3))
    assert janelas[0][0] == date(2000, 3, 15) and janelas[-1][1] == date(2026, 12, 3)
    for (_, fim), (inicio, _) in zip(janelas, janelas[1:]):
        assert (inicio - fim).days == 1
    for inicio, fim in janelas:
        assert inicio <= fim
        assert fim < date(inicio.year + 5, inicio.month, inicio.day)


def test_janelas_com_29_de_fevereiro():
    # inicio em 29/02/2020: +5 anos cai em 28/02/2025 -> fim 27/02/2025
    janelas = bcb.gerar_janelas(date(2020, 2, 29), date(2030, 1, 1))
    assert janelas[0] == (date(2020, 2, 29), date(2025, 2, 27))
    assert janelas[1][0] == date(2025, 2, 28)
    # fim exatamente em 29/02 de ano bissexto: 5 anos de 01/03/2019 terminam em 29/02/2024
    assert bcb.gerar_janelas(date(2019, 3, 1), date(2024, 2, 29)) == [(date(2019, 3, 1), date(2024, 2, 29))]


def test_janelas_data_inicial_maior_que_final():
    with pytest.raises(ValueError, match="posterior"):
        bcb.gerar_janelas(date(2026, 12, 4), date(2026, 12, 3))


# ---------- coletar_serie (integração + mock HTTP) ----------

def test_coleta_duas_janelas_grava_como_veio(conn_teste, mock_http, pasta_fixtures):
    corpo = _corpo(pasta_fixtures, 432)
    _mock(mock_http, URL_432, corpo, "01/01/2019", "31/12/2023")
    _mock(mock_http, URL_432, corpo + b" ", "01/01/2024", "03/12/2026")  # hash diferente
    execucao_id = criar_execucao(conn_teste)

    n = bcb.coletar_serie(conn_teste, execucao_id, "selic_meta", date(2019, 1, 1), date(2026, 12, 3))

    assert n == 2
    linhas = conn_teste.execute(
        "SELECT fonte, endpoint, parametros, url, http_status, payload, payload_hash,"
        " serie_codigo, data_inicial, data_final FROM bronze.bcb_sgs ORDER BY data_inicial"
    ).fetchall()
    assert len(linhas) == 2
    fonte, endpoint, parametros, url, status, payload, hash_, serie, ini, fim = linhas[0]
    assert fonte == "BCB"
    assert endpoint == "/dados/serie/bcdata.sgs.432/dados"
    assert parametros == _params("01/01/2019", "31/12/2023")
    assert url.startswith(URL_432 + "?")
    assert status == 200
    assert hash_ == calcular_hash(corpo)
    assert (serie, ini, fim) == (432, date(2019, 1, 1), date(2023, 12, 31))
    assert linhas[1][7:] == (432, date(2024, 1, 1), date(2026, 12, 3))
    # valores como vieram: string com ponto decimal, sem conversão
    assert payload == carregar_json(pasta_fixtures, 432)
    assert all(isinstance(p["valor"], str) for p in payload)


def carregar_json(pasta, codigo):
    return json.loads((pasta / f"bcb_{codigo}.json").read_text(encoding="utf-8"))


def test_valor_decimal_preservado_no_dolar(conn_teste, mock_http, pasta_fixtures):
    corpo = _corpo(pasta_fixtures, 10813)
    _mock(mock_http, URL_10813, corpo, "03/09/2026", "03/12/2026")
    execucao_id = criar_execucao(conn_teste)
    bcb.coletar_serie(conn_teste, execucao_id, "dolar", date(2026, 9, 3), date(2026, 12, 3))
    valor = conn_teste.execute("SELECT payload -> 0 ->> 'valor' FROM bronze.bcb_sgs").fetchone()[0]
    assert valor == carregar_json(pasta_fixtures, 10813)[0]["valor"]
    assert isinstance(valor, str) and "." in valor


def test_reexecucao_com_mesma_resposta_nao_cria_linha(conn_teste, mock_http, pasta_fixtures):
    corpo = _corpo(pasta_fixtures, 432)
    for _ in range(2):
        _mock(mock_http, URL_432, corpo, "03/09/2026", "03/12/2026")
    execucao_id = criar_execucao(conn_teste)
    args = (conn_teste, execucao_id, "selic_meta", date(2026, 9, 3), date(2026, 12, 3))
    assert bcb.coletar_serie(*args) == 1
    assert bcb.coletar_serie(*args) == 0
    assert conn_teste.execute("SELECT count(*) FROM bronze.bcb_sgs").fetchone()[0] == 1


def test_padroes_usam_data_inicio_carga_e_hoje(conn_teste, mock_http, pasta_fixtures, monkeypatch):
    class DataFalsa(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 3)

    monkeypatch.setattr(bcb, "date", DataFalsa)
    corpo = _corpo(pasta_fixtures, 432)
    _mock(mock_http, URL_432, corpo, "01/01/2019", "31/12/2023")
    _mock(mock_http, URL_432, corpo + b" ", "01/01/2024", "03/12/2026")
    n = bcb.coletar_serie(conn_teste, criar_execucao(conn_teste), "selic_meta")
    assert n == 2
    assert len(mock_http.calls) == 2  # nenhuma chamada sem dataInicial


def test_406_vira_erro_coleta_com_mensagem_da_api(conn_teste, mock_http):
    mock_http.get(URL_432, status=406, body="Parâmetro dataInicial obrigatório")
    execucao_id = criar_execucao(conn_teste)
    with pytest.raises(ErroColeta) as erro:
        bcb.coletar_serie(conn_teste, execucao_id, "selic_meta", date(2026, 9, 3), date(2026, 12, 3))
    assert erro.value.status == 406
    assert "dataInicial obrigatório" in erro.value.mensagem
    assert conn_teste.execute("SELECT count(*) FROM bronze.bcb_sgs").fetchone()[0] == 0


def test_falha_na_segunda_janela_mantem_a_primeira_na_transacao(conn_teste, mock_http, pasta_fixtures):
    _mock(mock_http, URL_432, _corpo(pasta_fixtures, 432), "01/01/2019", "31/12/2023")
    mock_http.get(URL_432, status=406, body="erro")
    execucao_id = criar_execucao(conn_teste)
    with pytest.raises(ErroColeta):
        bcb.coletar_serie(conn_teste, execucao_id, "selic_meta", date(2019, 1, 1), date(2026, 12, 3))
    assert conn_teste.execute("SELECT count(*) FROM bronze.bcb_sgs").fetchone()[0] == 1


def test_indicador_inexistente(conn_teste):
    with pytest.raises(ValueError, match="inexistente"):
        bcb.coletar_serie(conn_teste, criar_execucao(conn_teste), "nao_existe")


def test_indicador_que_nao_e_do_bcb(conn_teste):
    with pytest.raises(ValueError, match="não é do BCB"):
        bcb.coletar_serie(conn_teste, criar_execucao(conn_teste), "pib")
