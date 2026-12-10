"""Página Brasil por região, src/app/paginas/4_Brasil_por_Regiao.py (issue #29; PRD M5), com dados falsos."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import dados
from tests.apoio import texto_exibido

PASTA_APP = Path(__file__).resolve().parents[1] / "src" / "app"
PAGINA = PASTA_APP / "paginas" / "4_Brasil_por_Regiao.py"

REGIOES = pd.DataFrame(
    [
        ("Sudeste", 1668, 500, 29.98),
        ("Sul", 1191, 420, 35.26),
        ("Centro-Oeste", 466, 100, 21.46),
        ("Nordeste", 1794, 90, 5.02),
        ("Norte", 450, 10, 2.22),
    ],
    columns=["regiao_nome", "municipios", "municipios_pib_pc_alto", "pct_pib_pc_alto"],
)
CORTE = {"corte_pib_per_capita": 45123.4, "ano_pib": 2023, "fonte_pib": "IBGE, tabela 5938, PIB 2023"}
RECORTES = pd.DataFrame(
    [("S", "Sul", "RS"), ("SE", "Sudeste", "MG")], columns=["regiao_sigla", "regiao_nome", "uf_sigla"]
)


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def pagina_falsa(monkeypatch):
    ontem = datetime.now(timezone.utc) - timedelta(days=1)
    estado = {"regioes": REGIOES, "corte": CORTE}

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame(
                [{"ultimo_sucesso_em": ontem, "ultima_status": "sucesso", "ultima_iniciado_em": ontem,
                  "ultima_finalizado_em": ontem}]
            )
        if sql == dados.SQL_REGIAO_PIB_ALTO:
            return estado["regioes"].copy()
        if sql == dados.SQL_CORTE_PIB_PC_ALTO:
            return pd.DataFrame([estado["corte"]]) if estado["corte"] else pd.DataFrame()
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))  # o que o "streamlit run" faz
    return estado


def rodar() -> AppTest:
    return AppTest.from_file(str(PAGINA), default_timeout=30).run()


def test_frase_e_corte_por_percentual(pagina_falsa):
    app = rodar()
    assert not app.exception
    assert app.subheader[0].value == (
        "**Sul** concentra 35,3% dos seus municípios com PIB per capita alto (420 de 1.191), "
        "a maior proporção do Brasil."
    )
    corte = " ".join(i.value for i in app.info)
    assert "percentil 75 nacional" in corte
    assert "R$ 45.123" in corte
    assert "2023" in corte


def test_ordenacao_por_percentual_e_alternancia_para_contagem(pagina_falsa):
    app = rodar()
    assert list(app.dataframe[0].value["Região"]) == ["Sul", "Sudeste", "Centro-Oeste", "Nordeste", "Norte"]

    app.radio[0].set_value("Quantidade de municípios").run()
    assert not app.exception
    assert list(app.dataframe[0].value["Região"]) == ["Sudeste", "Sul", "Centro-Oeste", "Nordeste", "Norte"]
    assert app.subheader[0].value.startswith("**Sudeste** tem o maior número de municípios")
    assert "500 (de 1.668)" in app.subheader[0].value


def test_fonte_e_ano_visiveis(pagina_falsa):
    legendas = [c.value for c in rodar().caption]
    assert "Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023" in legendas


def test_tabela_formata_em_pt_br(pagina_falsa):
    elemento = rodar().dataframe[0]
    assert elemento.value["Municípios com PIB per capita"].max() > 1000  # dado numérico
    tabela = texto_exibido(elemento)
    sul = tabela[tabela["Região"] == "Sul"].iloc[0]
    assert sul["Municípios com PIB per capita"] == "1.191"
    assert sul["% com PIB per capita alto"] == "35,3%"


def test_regiao_sem_municipios_com_pib_aparece_com_traco(pagina_falsa):
    vazia = pd.DataFrame(
        [("Sul", 10, 5, 50.0), ("Norte", 0, 0, float("nan"))],
        columns=REGIOES.columns,
    )
    pagina_falsa["regioes"] = vazia
    app = rodar()
    assert not app.exception
    tabela = app.dataframe[0].value
    assert list(tabela["Região"]) == ["Sul", "Norte"]
    assert pd.isna(tabela.iloc[1]["% com PIB per capita alto"])  # ausente no dado, nunca zero
    assert texto_exibido(app.dataframe[0]).iloc[1]["% com PIB per capita alto"] == "—"


def test_sem_corte_nao_quebra(pagina_falsa):
    pagina_falsa["corte"] = None
    app = rodar()
    assert not app.exception
    assert any("corte de PIB per capita alto não está disponível" in c.value for c in app.caption)


def test_sem_dados_mostra_aviso(pagina_falsa):
    pagina_falsa["regioes"] = REGIOES.iloc[0:0]
    app = rodar()
    assert not app.exception
    assert any("Ainda não há dados" in w.value for w in app.warning)
    assert len(app.radio) == 0


def test_sem_banco_mostra_erro_amigavel(monkeypatch):
    import psycopg

    def falhar(sql, params=None):
        raise psycopg.OperationalError("sem conexão")

    monkeypatch.setattr(dados, "executar_consulta", falhar)
    monkeypatch.syspath_prepend(str(PASTA_APP))
    app = rodar()
    assert not app.exception
    assert any("Não foi possível ler os dados" in e.value for e in app.error)
