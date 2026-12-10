"""Página Mercado da UF (M1–M4) renderizada com ``AppTest`` e dados falsos (issue #27, spec.md §8)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import componentes as c
from src.app import dados
from tests.apoio import texto_exibido

RAIZ = Path(__file__).resolve().parents[1]
PASTA_APP = RAIZ / "src" / "app"
PAGINA = PASTA_APP / "paginas" / "2_Mercado_da_UF.py"

RECORTES = pd.DataFrame(
    [("SE", "Sudeste", "MG"), ("SE", "Sudeste", "SP"), ("S", "Sul", "RS")],
    columns=["regiao_sigla", "regiao_nome", "uf_sigla"],
)
FONTE_POP = "IBGE, tabela 6579, estimativa 2026"
FONTE_PIB = "IBGE, tabela 5938, PIB 2023"
PIB_PC_UF = {"MG": 40000.0, "SP": 60000.0, "RS": 50000.0}


def linha(i, uf, nome, pop, cagr, pib_pc):
    return {
        "municipio_id": f"{i:07d}", "nome": nome, "uf_sigla": uf, "regiao_sigla": "SE", "regiao_nome": "Sudeste",
        "populacao": pop, "ano_populacao": 2026, "cagr_pop_pct": cagr,
        "janela_pop": None if cagr is None else "Censo 2022 → 2026",
        "pib_mil_reais": None, "pib_per_capita": pib_pc, "ano_pib": 2023, "cresc_real_pib_pc_pct": None,
        "janela_pib": None, "pib_pc_uf": PIB_PC_UF[uf],
        "acima_media_uf": None if pib_pc is None else pib_pc > PIB_PC_UF[uf],
        "pib_pc_alto": False, "dados_suficientes": True, "motivo_exclusao": None,
        "fonte_populacao": FONTE_POP, "fonte_pib": FONTE_PIB, "atualizado_em": None,
    }


def montar_indicadores() -> pd.DataFrame:
    linhas = []
    # MG: 12 municípios, populações decrescentes; "Pequena" tem PIB pc negativo já convertido em NULL.
    for k in range(12):
        linhas.append(linha(k + 1, "MG", f"Cidade {k + 1:02d}", 1_000_000 - k * 70_000, 3.0 - k * 0.2, 30000.0 + k * 3000))
    linhas.append(linha(50, "MG", "Pequena", 5_000, 9.99, None))
    linhas.append(linha(51, "MG", "Sem Populacao", None, None, 99_000.0))
    linhas.append(linha(60, "SP", "Paulista", 2_000_000, 1.0, 70_000.0))
    linhas.append(linha(70, "RS", "Gaucha", 300_000, 0.5, 45_000.0))
    return pd.DataFrame(linhas)


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def app_falso(monkeypatch):
    ontem = datetime.now(timezone.utc) - timedelta(days=1)
    indicadores = montar_indicadores()
    chamadas = []

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([{
                "ultimo_sucesso_em": ontem, "ultima_status": "sucesso",
                "ultima_iniciado_em": ontem, "ultima_finalizado_em": ontem,
            }])
        if sql == dados.SQL_INDICADORES:
            chamadas.append(dict(params))
            df = indicadores
            if params["uf"]:
                df = df[df["uf_sigla"] == params["uf"]]
            if params["regiao"]:
                df = df[df["regiao_sigla"] == params["regiao"]]
            return df.sort_values("populacao", ascending=False, na_position="last").reset_index(drop=True)
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))  # o que o "streamlit run" faz
    return chamadas


def rodar() -> AppTest:
    return AppTest.from_file(str(PAGINA), default_timeout=30).run()


def subheaders(app) -> list[str]:
    return [s.value for s in app.subheader]


def legendas(app) -> list[str]:
    return [x.value for x in app.caption]


def barras(app) -> list:
    """Os 4 gráficos Plotly, como dicionários do JSON da figura."""
    import json

    return [json.loads(e.proto.spec) for e in app.get("plotly_chart")]


def test_quatro_blocos_com_titulo_em_forma_de_pergunta(app_falso):
    app = rodar()
    assert not app.exception
    titulos = subheaders(app)
    assert len(titulos) == 4
    assert all(t.endswith("?") for t in titulos)
    assert titulos[0] == "Quais são os 10 municípios mais populosos em MG?"
    assert titulos[1].startswith("Quais 10 municípios mais cresceram em população em MG")
    assert titulos[2].startswith("Quais 10 municípios têm o maior PIB per capita em MG")
    assert titulos[3].startswith("Quais cidades médias (100 mil a 500 mil habitantes)")


def test_m1_top10_populosos_sem_filtro_de_faixa(app_falso):
    app = rodar()
    m1 = barras(app)[0]["data"][0]
    # "Cidade 01" (1.000.000) e "Cidade 02" (930.000) estão fora da faixa 100–500 mil e entram no M1
    assert list(m1["y"]) == [f"Cidade {k:02d}" for k in range(1, 11)]
    assert list(m1["x"]) == sorted(m1["x"], reverse=True)
    assert m1["text"][0] == "1.000.000"  # milhar com ponto
    assert "Sem Populacao" not in m1["y"] and "Pequena" not in m1["y"][:10]


def test_m2_crescimento_com_janela_e_ausente_fora(app_falso):
    app = rodar()
    m2 = barras(app)[1]["data"][0]
    assert m2["y"][0] == "Pequena"  # maior CAGR, mesmo com 5 mil habitantes
    assert m2["text"][0] == "9,99%"
    assert "Sem Populacao" not in m2["y"]  # CAGR nulo não vira zero nem entra
    assert any("Censo 2022 → 2026" in x for x in legendas(app))


def test_m3_pib_pc_ignora_nulo_e_mostra_ano(app_falso):
    app = rodar()
    m3 = barras(app)[2]["data"][0]
    assert m3["y"][0] == "Sem Populacao"  # tem PIB pc, só não tem população
    assert m3["text"][0] == "R$ 99.000"
    assert "Pequena" not in m3["y"]  # PIB pc NULL
    assert any("Fonte: " + FONTE_PIB + " · ano 2023" in x for x in legendas(app))


def test_m4_cidades_medias_acima_da_media_com_linha_de_referencia(app_falso):
    app = rodar()
    fig = barras(app)[3]
    m4 = fig["data"][0]
    # faixa 100–500 mil e PIB pc > 40.000 em MG: Cidade 03..12 têm pop <= 860 mil; só pop <= 500 mil entram
    nomes = list(m4["y"])
    assert nomes[0] == "Cidade 12"  # maior PIB pc entre as médias
    assert all(n.startswith("Cidade") for n in nomes)
    assert "Cidade 01" not in nomes and "Pequena" not in nomes and "Sem Populacao" not in nomes
    linhas_ref = [s for s in fig["layout"]["shapes"] if s["type"] == "line"]
    assert len(linhas_ref) == 1 and linhas_ref[0]["x0"] == 40000.0
    assert "Média de MG: R$ 40.000" in fig["layout"]["annotations"][0]["text"]


def test_fonte_e_ano_sob_cada_bloco(app_falso):
    app = rodar()
    textos = legendas(app)
    assert sum(FONTE_POP in x for x in textos) == 2  # M1 e M2
    assert sum(FONTE_PIB in x for x in textos) == 2  # M3 e M4
    assert all("ano 2026" in x for x in textos if FONTE_POP in x)


def test_uf_todas_sem_regiao_vale_para_o_brasil(app_falso):
    app = rodar()
    next(s for s in app.sidebar.selectbox if s.label == "UF").set_value(c.OPCAO_TODAS).run()
    assert not app.exception
    assert app_falso[-1]["uf"] is None and app_falso[-1]["regiao"] is None
    assert subheaders(app)[0] == "Quais são os 10 municípios mais populosos no Brasil?"
    assert "de cada UF" in subheaders(app)[3]
    m1 = barras(app)[0]["data"][0]
    assert m1["y"][0] == "Paulista (SP)"  # com mais de uma UF o rótulo leva a sigla
    fig_m4 = barras(app)[3]
    assert not fig_m4["layout"].get("shapes")  # sem linha: a média é de cada UF


def test_uf_todas_com_regiao_vale_para_a_regiao(app_falso):
    app = rodar()
    next(s for s in app.sidebar.selectbox if s.label == "Região").set_value("S").run()
    assert app_falso[-1]["regiao"] == "S" and app_falso[-1]["uf"] is None
    app = rodar()  # sessão nova: Sudeste, todas as UFs
    next(s for s in app.sidebar.selectbox if s.label == "Região").set_value("SE").run()
    next(s for s in app.sidebar.selectbox if s.label == "UF").set_value(c.OPCAO_TODAS).run()
    assert subheaders(app)[0] == "Quais são os 10 municípios mais populosos na região Sudeste?"


def test_recorte_vazio_mostra_mensagem_padrao(app_falso, monkeypatch):
    original = dados.executar_consulta

    def vazio(sql, params=None):
        if sql == dados.SQL_INDICADORES:
            return montar_indicadores().iloc[0:0]
        return original(sql, params)

    monkeypatch.setattr(dados, "executar_consulta", vazio)
    app = rodar()
    assert not app.exception
    assert any(i.value == c.MENSAGEM_FILTRO_VAZIO for i in app.info)
    assert not app.subheader


def test_m4_sem_cidade_media_acima_da_media(app_falso):
    app = rodar()
    app.session_state[c.CHAVE_POP_MIN] = 9_000_000
    app.session_state[c.CHAVE_POP_MAX] = 9_500_000
    app.run()
    assert not app.exception
    assert len(subheaders(app)) == 4
    assert any("Nenhuma cidade média" in i.value for i in app.info)
    assert len(barras(app)) == 3


def test_tabelas_ordenam_como_numero_e_mostram_pt_br(app_falso):
    """Issue #80: como texto, "1.000.000" vinha antes de "930.000"."""
    populosos, crescimento, ricos, medias = rodar().dataframe
    assert populosos.value["População"].tolist()[:2] == [1_000_000.0, 930_000.0]
    tela = texto_exibido(populosos)
    assert tela["População"].tolist()[:2] == ["1.000.000", "930.000"]
    assert tela["Ano"].tolist()[0] == "2026"
    assert pd.api.types.is_float_dtype(crescimento.value["Crescimento ao ano"])
    assert texto_exibido(crescimento)["Crescimento ao ano"].tolist()[0] == "9,99%"
    assert texto_exibido(crescimento)["Janela"].tolist()[0] == "Censo 2022 → 2026"  # texto segue texto
    assert pd.api.types.is_float_dtype(ricos.value["PIB per capita"])
    assert texto_exibido(ricos)["PIB per capita"].tolist()[0] == "R$ 99.000"
    assert pd.api.types.is_float_dtype(medias.value["Média da UF"])
    assert texto_exibido(medias)["Média da UF"].tolist()[0] == "R$ 40.000"
