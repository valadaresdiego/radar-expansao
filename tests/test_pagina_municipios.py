"""Página Municípios (issue #28) renderizada com ``AppTest`` e dados falsos, sem rede nem banco."""

import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.io
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import dados
from tests.apoio import texto_exibido

RAIZ = Path(__file__).resolve().parents[1]
PASTA_APP = RAIZ / "src" / "app"
PAGINA = PASTA_APP / "paginas" / "3_Municipios.py"

RECORTES = pd.DataFrame(
    {
        "regiao_sigla": ["SE", "SE", "S"],
        "regiao_nome": ["Sudeste", "Sudeste", "Sul"],
        "uf_sigla": ["MG", "SP", "RS"],
    }
)


def municipio(mid, nome, uf="MG", pop=200000, **extra):
    base = {
        "municipio_id": mid, "nome": nome, "uf_sigla": uf, "regiao_sigla": "SE", "regiao_nome": "Sudeste",
        "populacao": pop, "ano_populacao": 2026, "cagr_pop_pct": 1.2345, "janela_pop": "Censo 2022 → 2026",
        "pib_mil_reais": 5000000.0, "pib_per_capita": 25000.0, "ano_pib": 2023, "cresc_real_pib_pc_pct": 2.5,
        "janela_pib": "2020 → 2023", "pib_pc_uf": 30000.0, "acima_media_uf": False, "pib_pc_alto": False,
        "dados_suficientes": True, "motivo_exclusao": None,
        "fonte_populacao": "IBGE, tabela 6579, estimativa 2026", "fonte_pib": "IBGE, tabela 5938, PIB 2023",
        "atualizado_em": None,
    }
    base.update(extra)
    return base


INDICADORES = pd.DataFrame(
    [
        municipio("3170206", "Uberlândia", pop=700000),  # fora da faixa padrão 100–500 mil
        municipio("3136702", "Juiz de Fora", pop=450000),
        municipio("3118601", "Contagem", pop=300000),
        municipio("3106200", "São João del-Rei", pop=90000),  # abaixo da faixa
        municipio(
            "5101837", "Sem Dados", uf="MG", pop=None, ano_populacao=2026, cagr_pop_pct=None, pib_mil_reais=None,
            pib_per_capita=None, cresc_real_pib_pc_pct=None, janela_pop=None, dados_suficientes=False,
            motivo_exclusao="sem Censo 2022; sem PIB 2023",
        ),
    ]
)

POSICOES = {
    "3136702": pd.DataFrame(
        {
            "recorte_tipo": ["uf", "regiao", "brasil"], "recorte": ["MG", "SE", "BR"],
            "posicao": [3, 10, 80], "score": [71.2, 71.2, 71.2], "total_recorte": [40, 200, 1500],
        }
    ),
}


COLUNAS_SERIE = ["ano", "populacao", "origem_populacao", "base_populacao", "pib_mil_reais", "pib_per_capita", "pib_pc_uf"]
PRE, POS = "projeção anterior ao Censo 2022", "Censo 2022"
SERIE = {
    "3136702": pd.DataFrame(
        [
            (2020, 440000, "estimativa", PRE, 9000000.0, 20454.55, 24000.0),
            (2022, 445000, "censo", POS, None, None, None),
            (2023, 447000, "interpolada", POS, 11175000.0, 25000.0, 27000.0),
            (2024, 449000, "estimativa", POS, None, None, None),
        ],
        columns=COLUNAS_SERIE,
    ),
}
PERCENTIS = {
    "3136702": pd.DataFrame(
        {
            "recorte_tipo": ["uf", "brasil"], "recorte": ["MG", "BR"], "pctl_populacao": [90.0, 80.0],
            "pctl_pib_pc": [55.5, 60.0], "pctl_cresc_pop": [None, 40.0], "pctl_dinamismo": [10.0, 20.0],
        }
    ),
}


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def app_falso(monkeypatch):
    ontem = datetime.now(UTC) - timedelta(days=1)
    chamadas = {"indicadores": []}

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([{"ultimo_sucesso_em": ontem, "ultima_execucao_status": "sucesso", "ultima_execucao_em": ontem}])
        if sql == dados.SQL_INDICADORES:
            chamadas["indicadores"].append(params)
            df = INDICADORES.copy()
            if params["uf"]:
                df = df[df["uf_sigla"] == params["uf"]]
            return df
        if sql == dados.SQL_POSICOES_MUNICIPIO:
            return POSICOES.get(params["municipio_id"], pd.DataFrame(columns=["recorte_tipo", "recorte", "posicao", "score", "total_recorte"]))
        if sql == dados.SQL_SERIE_MUNICIPIO:
            return SERIE.get(params["municipio_id"], pd.DataFrame(columns=COLUNAS_SERIE))
        if sql == dados.SQL_PERCENTIS_MUNICIPIO:
            return PERCENTIS.get(params["municipio_id"], pd.DataFrame(columns=["recorte_tipo", "recorte", "pctl_populacao", "pctl_pib_pc", "pctl_cresc_pop", "pctl_dinamismo"]))
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))
    return chamadas


def rodar(app=None) -> AppTest:
    app = app or AppTest.from_file(str(PAGINA), default_timeout=30)
    return app.run()


def nomes_na_tabela(app) -> list[str]:
    return list(app.dataframe[0].value["Município"])


def texto_da_pagina(app) -> str:
    partes = [m.value for m in app.metric] + [c.value for c in app.caption] + [w.value for w in app.warning]
    partes += [i.value for i in app.info] + [h.value for h in app.header]
    return "\n".join(map(str, partes))


def test_tabela_respeita_filtros_globais_e_mantem_sem_populacao(app_falso):
    app = rodar()
    assert not app.exception
    # UF padrão MG, faixa 100–500 mil: Uberlândia e São João del-Rei saem; o sem população fica.
    assert nomes_na_tabela(app) == ["Juiz de Fora", "Contagem", "Sem Dados"]
    assert app_falso["indicadores"][-1]["uf"] == "MG"


def test_busca_com_e_sem_acento(app_falso):
    app = rodar()
    app.text_input[0].set_value("juiz").run()
    assert nomes_na_tabela(app) == ["Juiz de Fora"]
    app.text_input[0].set_value("JUIZ DE FORA").run()
    assert nomes_na_tabela(app) == ["Juiz de Fora"]
    # Com acento digitado e nome sem acento, e o inverso (nome com acento, busca sem).
    app.text_input[0].set_value("uberlandia").run()
    assert nomes_na_tabela(app) == ["Uberlândia"]
    app.text_input[0].set_value("Uberlândia").run()
    assert nomes_na_tabela(app) == ["Uberlândia"]
    app.text_input[0].set_value("sao joao").run()
    assert nomes_na_tabela(app) == ["São João del-Rei"]


def test_busca_acha_cidade_fora_da_faixa_e_leva_aos_indicadores(app_falso):
    """Com o filtro padrão (MG, 100 a 500 mil), Uberlândia (700 mil) aparece na busca (issue #153)."""
    app = rodar()
    app.text_input[0].set_value("uberlandia").run()
    assert not app.exception
    assert [h.value for h in app.main.header] == ["Uberlândia (MG)"]
    assert "700.000" in [m.value for m in app.metric]
    assert "1 município(s), 1 fora da faixa de população do filtro." in texto_da_pagina(app)
    # Dentro da faixa, sem o aviso; com a busca apagada, a faixa volta a valer.
    app.text_input[0].set_value("juiz").run()
    assert "fora da faixa de população do filtro" not in texto_da_pagina(app)
    app.text_input[0].set_value("  ").run()
    assert "Uberlândia" not in nomes_na_tabela(app)


def test_busca_sem_resultado_diz_o_que_fazer(app_falso):
    app = rodar()
    app.text_input[0].set_value("zzzz").run()
    assert not app.exception
    assert any("Nenhum município com “zzzz” no nome" in i.value for i in app.info)
    assert not [s for s in app.selectbox if s.label == "Município selecionado"]


def test_faixa_sem_municipio_mostra_mensagem_de_filtro_vazio(app_falso, monkeypatch):
    monkeypatch.setattr(dados, "ler_indicadores", lambda uf=None, regiao=None: INDICADORES.iloc[:1])
    app = rodar()
    assert not app.exception
    assert any("Nenhum município nesta faixa" in i.value for i in app.info)


def test_municipio_sem_dados_mostra_traco_e_motivo_nunca_zero(app_falso):
    app = rodar()
    dado = app.dataframe[0].value.set_index("Município").loc["Sem Dados"]
    linha = texto_exibido(app.dataframe[0]).set_index("Município").loc["Sem Dados"]
    for coluna in ("População", "PIB (R$ mil)", "PIB per capita", "Crescimento pop. (% ao ano)", "Dinamismo (% ao ano)"):
        assert pd.isna(dado[coluna])
        assert linha[coluna] == "—"
    assert "sem Censo 2022; sem PIB 2023" in linha["Situação"]

    escolha = next(s for s in app.selectbox if s.label == "Município selecionado")
    escolha.set_value("5101837").run()
    assert not app.exception
    metricas = {m.label: m.value for m in app.metric}
    assert metricas["População"] == "—"
    assert metricas["PIB per capita"] == "—"
    assert metricas["Crescimento da população"] == "—"
    texto = texto_da_pagina(app)
    assert "sem Censo 2022; sem PIB 2023" in texto
    assert "Fora do ranking" in texto
    assert not any(m.value in ("0", "R$ 0", "0,0%") for m in app.metric)


def test_cartao_mostra_valores_com_fonte_ano_e_posicoes(app_falso):
    app = rodar()
    escolha = next(s for s in app.selectbox if s.label == "Município selecionado")
    escolha.set_value("3136702").run()
    assert not app.exception
    metricas = {m.label: m.value for m in app.metric}
    assert metricas["População"] == "450.000"
    assert metricas["PIB per capita"] == "R$ 25.000"
    assert metricas["Crescimento da população"] == "+1,23% ao ano"
    assert metricas["Posição na UF MG"] == "3º de 40"
    assert metricas["Posição na região"] == "10º de 200"
    assert metricas["Posição no Brasil"] == "80º de 1.500"
    legendas = [c.value for c in app.caption]
    assert "Fonte: IBGE, tabela 6579, estimativa 2026 · ano 2026" in legendas
    assert "Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023" in legendas


def test_municipio_elegivel_fora_da_faixa_explica_o_motivo(app_falso):
    app = rodar()
    app.sidebar.number_input[1].set_value(1000).run()  # máx. 1 milhão: Uberlândia entra na tabela
    escolha = next(s for s in app.selectbox if s.label == "Município selecionado")
    escolha.set_value("3170206").run()
    assert any("Fora do ranking da faixa padrão" in i.value for i in app.info)


def valores(y) -> list:
    """``y`` de um traço plotly lido do JSON: lista simples ou ``{"dtype", "bdata"}`` (binário)."""
    if isinstance(y, dict):
        return np.frombuffer(base64.b64decode(y["bdata"]), dtype=np.dtype(y["dtype"])).tolist()
    return list(y)


def selecionar(app, municipio_id):
    escolha = next(s for s in app.selectbox if s.label == "Município selecionado")
    escolha.set_value(municipio_id).run()
    assert not app.exception
    return app


def test_ficha_mostra_graficos_de_populacao_e_pib_com_quebra_de_base(app_falso):
    app = selecionar(rodar(), "3136702")
    graficos = app.get("plotly_chart")
    assert len(graficos) == 2
    populacao, pib = (plotly.io.from_json(g.proto.spec) for g in graficos)
    assert valores(populacao.data[0].y) == [440000, 445000, 447000, 449000]
    assert {t.name for t in populacao.data if t.mode == "markers"} == {"Estimativa", "Censo", "Interpolada"}
    assert [a.text for a in populacao.layout.annotations] == ["Quebra de base: Censo 2022"]
    assert populacao.layout.shapes[0].x0 == 2022  # ano do Censo = primeiro ano da base nova
    assert [t.name for t in pib.data] == ["Município", "Média da UF MG"]
    assert valores(pib.data[0].y) == [20454.55, 25000.0]  # anos sem PIB não viram zero


def test_ficha_mostra_percentis_e_comparacao_com_a_uf(app_falso):
    app = selecionar(rodar(), "3136702")
    percentis = texto_exibido(app.dataframe[len(app.dataframe) - 1])
    percentis.index = app.dataframe[len(app.dataframe) - 1].value.index
    assert list(percentis.columns) == ["Na UF", "No Brasil"]
    assert percentis.loc["Tamanho de mercado", "Na UF"] == "P90"
    assert percentis.loc["Crescimento populacional", "Na UF"] == "—"  # ausente, nunca zero
    metricas = {m.label: m.value for m in app.metric}
    assert metricas["PIB per capita do município"] == "R$ 25.000"
    assert metricas["PIB per capita médio da UF"] == "R$ 30.000"
    assert metricas["Diferença para a UF"] == "-16,7%"
    legendas = [c.value for c in app.caption]
    assert "Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023" in legendas


def test_municipio_sem_serie_mostra_mensagem_sem_quebrar(app_falso):
    app = selecionar(rodar(), "3118601")  # Contagem: sem série nem percentis nos dados falsos
    assert any("Sem série histórica" in i.value for i in app.info)
    assert len(app.get("plotly_chart")) == 0
    assert any("Sem percentis" in c.value for c in app.caption)


def test_tabela_ordena_como_numero_e_mostra_pt_br(app_falso):
    """Issue #80: como texto, "1.000" vinha antes de "200"."""
    elemento = rodar().dataframe[0]
    tela = texto_exibido(elemento)
    for coluna in (
        "População", "Ano da população", "PIB (R$ mil)", "Ano do PIB", "PIB per capita",
        "Crescimento pop. (% ao ano)", "Dinamismo (% ao ano)",
    ):
        assert pd.api.types.is_float_dtype(elemento.value[coluna]), coluna
    com_dado = elemento.value["População"].notna().to_numpy()
    assert com_dado.any()
    exibida = tela["População"][com_dado].str.replace(".", "", regex=False).astype(float)
    assert exibida.tolist() == elemento.value["População"][com_dado].tolist()
    assert tela["PIB per capita"].str.fullmatch(r"—|R\$ \d{1,3}(\.\d{3})*").all()
    assert tela["Ano do PIB"].str.fullmatch(r"—|\d{4}").all()  # ano sem separador de milhar
    assert tela["Crescimento pop. (% ao ano)"].str.fullmatch(r"—|[+-]?\d+,\d{2}%").all()
