"""Mapa da página Ranking (issue #38, PRD R13; spec.md §8), com ``AppTest`` e dados falsos.

Sem banco e sem rede: ``dados.executar_consulta`` devolve DataFrames fixos conforme o SQL pedido.
A malha é feita de quadrados sintéticos (um por município); a malha real é testada em ``test_malha.py``.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.io as pio
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import dados
from src.app.formatacao import formatar_numero
from src.app.mapa import orientar_geometria_d3

RAIZ = Path(__file__).resolve().parents[1]
PASTA_APP = RAIZ / "src" / "app"
PAGINA = PASTA_APP / "paginas" / "1_Ranking.py"

RECORTES = pd.DataFrame(
    [("SE", "Sudeste", "MG"), ("SE", "Sudeste", "SP"), ("S", "Sul", "RS")],
    columns=["regiao_sigla", "regiao_nome", "uf_sigla"],
)
PESOS = {"populacao": 0.30, "pib_per_capita": 0.30, "crescimento_pop": 0.25, "dinamismo": 0.15}
NO_RANKING = 4  # municípios no ranking
FORA = 2  # municípios do recorte sem posição (fora da faixa ou sem dados)


def fabricar_ranking(n: int) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "posicao": i + 1, "municipio_id": f"31{i:05d}", "nome": f"Cidade {i + 1}", "uf_sigla": "MG",
                "regiao_sigla": "SE", "score": 90.0 - 10 * i + 0.25,
                "pctl_populacao": 50.0, "pctl_pib_pc": 50.0, "pctl_cresc_pop": 50.0, "pctl_dinamismo": 50.0,
                "contrib_populacao": 15.0, "contrib_pib_pc": 15.0, "contrib_cresc_pop": 12.5,
                "contrib_dinamismo": 7.5, "populacao": 300000, "ano_populacao": 2026, "cagr_pop_pct": 1.0,
                "janela_pop": "Censo 2022 → 2026", "pib_per_capita": 40000.0, "ano_pib": 2023,
                "cresc_real_pib_pc_pct": 2.0, "janela_pib": "2020 → 2023",
                "fonte_populacao": "IBGE, tabela 6579, estimativa 2026", "fonte_pib": "IBGE, tabela 5938, PIB 2023",
            }
            for i in range(n)
        ]
    )


def quadrado(i: int) -> dict:
    x = float(i)
    return {"type": "Polygon", "coordinates": [[[x, 0.0], [x + 1, 0.0], [x + 1, 1.0], [x, 1.0], [x, 0.0]]]}


def fabricar_malha(uf: str = "MG", regiao: str = "SE") -> pd.DataFrame:
    """``NO_RANKING`` municípios do ranking (ids ``31000xx``) e ``FORA`` fora dele (``39000xx``)."""
    ids = [f"31{i:05d}" for i in range(NO_RANKING)] + [f"39{i:05d}" for i in range(FORA)]
    return pd.DataFrame(
        {
            "municipio_id": ids,
            "nome": [f"Cidade {i + 1}" for i in range(NO_RANKING)] + ["Pequena", "Sem Dados"],
            "uf_sigla": uf,
            "regiao_sigla": regiao,
            "geometria": [quadrado(i) for i in range(len(ids))],
        }
    )


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def banco_falso(monkeypatch):
    ontem = datetime.now(UTC) - timedelta(days=1)
    estado = {"ranking": fabricar_ranking(NO_RANKING), "malha": fabricar_malha(), "chamadas_malha": []}

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([{"ultimo_sucesso_em": ontem, "ultima_status": "sucesso",
                                  "ultima_iniciado_em": ontem, "ultima_finalizado_em": ontem}])
        if sql == dados.SQL_PESOS:
            return pd.DataFrame({"criterio": list(PESOS), "peso": list(PESOS.values())})
        if sql == dados.SQL_SEM_DADOS:
            return pd.DataFrame(columns=["municipio_id", "nome", "uf_sigla", "regiao_sigla", "populacao",
                                         "ano_populacao", "motivo_exclusao"])
        if sql in (dados.SQL_RANKING, dados.SQL_FN_RANKING):
            return estado["ranking"].copy()
        if sql == dados.SQL_MALHA:
            estado["chamadas_malha"].append(dict(params))
            return estado["malha"].copy()
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))
    return estado


def rodar() -> AppTest:
    return AppTest.from_file(str(PAGINA), default_timeout=30).run()


def valores(eixo) -> list:
    """Lista comum ou array binário (``{"dtype", "bdata"}``) do plotly 6."""
    if isinstance(eixo, dict):
        return np.frombuffer(base64.b64decode(eixo["bdata"]), dtype=eixo["dtype"]).tolist()
    return list(eixo)


def mapa(app):
    """Figura do mapa (a que tem choropleth); a outra figura da página é o gráfico de barras."""
    figuras = [pio.from_json(g.proto.spec) for g in app.get("plotly_chart")]
    achadas = [f for f in figuras if any(t.type == "choropleth" for t in f.data)]
    return achadas[0] if achadas else None


def selecionar(app, rotulo: str, valor: str):
    next(s for s in app.sidebar.selectbox if s.label == rotulo).set_value(valor).run()


def info(app) -> str:
    return "\n".join(i.value for i in app.info)


def test_mapa_pinta_o_ranking_pela_nota_e_o_resto_de_cinza(banco_falso):
    app = rodar()
    assert not app.exception
    assert "Mapa do ranking" in [s.value for s in app.subheader]
    assert banco_falso["chamadas_malha"] == [{"uf": "MG", "regiao": None}]  # filtro padrão: UF MG

    figura = mapa(app)
    por_nome = {t.name: t for t in figura.data}
    colorida, cinza = por_nome["Nota final"], por_nome["Fora do ranking"]
    assert list(colorida.locations) == [f"31{i:05d}" for i in range(NO_RANKING)]
    # mesma nota do DataFrame de ranking da tela
    assert valores(colorida.z) == pytest.approx(list(banco_falso["ranking"]["score"]))
    assert (colorida.zmin, colorida.zmax) == (0, 100)
    assert list(cinza.locations) == ["3900000", "3900001"]
    assert {cor for _, cor in cinza.colorscale} == {"#BDBDBD"} and cinza.showscale is False
    # cada polígono vai uma vez só, na camada certa
    assert [f["id"] for f in colorida.geojson["features"]] == list(colorida.locations)
    assert [f["id"] for f in cinza.geojson["features"]] == list(cinza.locations)
    assert figura.layout.geo.fitbounds == "locations" and figura.layout.geo.visible is False
    assert figura.layout.separators == ",."


def test_hover_com_nome_posicao_e_nota_em_pt_br(banco_falso):
    figura = mapa(rodar())
    colorida = next(t for t in figura.data if t.name == "Nota final")
    primeiro = colorida.customdata[0]
    assert list(primeiro) == ["Cidade 1", "MG", "1º", formatar_numero(90.25, 1)]
    assert formatar_numero(90.25, 1) in ("90,3", "90,2")  # vírgula decimal
    assert "Posição" in colorida.hovertemplate and "Nota final" in colorida.hovertemplate
    cinza = next(t for t in figura.data if t.name == "Fora do ranking")
    assert list(cinza.customdata[0]) == ["Pequena", "MG"] and "Fora do ranking" in cinza.hovertemplate


def test_mapa_segue_o_filtro_de_uf(banco_falso):
    app = rodar()
    banco_falso["malha"] = fabricar_malha("RS", "S")
    banco_falso["ranking"] = fabricar_ranking(2)
    selecionar(app, "UF", "RS")

    assert banco_falso["chamadas_malha"][-1] == {"uf": "RS", "regiao": None}
    figura = mapa(app)
    colorida = next(t for t in figura.data if t.name == "Nota final")
    assert list(colorida.locations) == ["3100000", "3100001"]  # só quem está no ranking atual
    cinza = next(t for t in figura.data if t.name == "Fora do ranking")
    assert len(cinza.locations) == NO_RANKING - 2 + FORA  # quem saiu do ranking passa a cinza


def test_filtro_de_regiao_sem_uf_pede_a_malha_da_regiao(banco_falso):
    app = rodar()
    selecionar(app, "UF", "Todas")
    selecionar(app, "Região", "Sudeste")
    assert banco_falso["chamadas_malha"][-1] == {"uf": None, "regiao": "SE"}
    assert mapa(app) is not None


def test_brasil_inteiro_pede_para_escolher_regiao_ou_uf(banco_falso):
    app = rodar()
    selecionar(app, "UF", "Todas")
    chamadas_antes = len(banco_falso["chamadas_malha"])

    assert mapa(app) is None
    assert "Escolha uma região ou uma UF" in info(app)
    assert len(banco_falso["chamadas_malha"]) == chamadas_antes  # nem lê as 5,6 mil geometrias
    assert not app.exception


def test_malha_nao_carregada_mostra_aviso_sem_quebrar(banco_falso):
    banco_falso["malha"] = fabricar_malha().iloc[0:0]
    app = rodar()
    assert not app.exception
    assert mapa(app) is None
    assert "malha dos municípios ainda não foi carregada" in info(app)
    assert len(app.dataframe) >= 1  # o restante da página segue


def test_todos_fora_do_ranking_ficam_cinza(banco_falso):
    banco_falso["ranking"] = fabricar_ranking(NO_RANKING)
    banco_falso["malha"] = fabricar_malha().iloc[NO_RANKING:]  # só os fora do ranking
    figura = mapa(rodar())
    assert [t.name for t in figura.data] == ["Fora do ranking"]


# --- Orientação dos anéis (issue #105) ---------------------------------------------------------
# O IBGE entrega GeoJSON RFC 7946 (anel externo anti-horário); o d3-geo do Plotly quer o externo
# horário. Anel externo anti-horário vira "o globo menos o município" e pinta o quadro inteiro.


def area_com_sinal(anel) -> float:
    """Fórmula do laço em (lon, lat): > 0 anti-horário, < 0 horário."""
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise(anel)) / 2


def aneis(geometria: dict) -> list[list]:
    """Polígonos da geometria, cada um como lista de anéis (o primeiro é o externo)."""
    if geometria["type"] == "Polygon":
        return [geometria["coordinates"]]
    return geometria["coordinates"]


def assert_convencao_d3(geometria: dict):
    for poligono in aneis(geometria):
        externo, *buracos = poligono
        assert area_com_sinal(externo) < 0, "anel externo precisa ser horário"
        assert all(area_com_sinal(b) > 0 for b in buracos), "buraco precisa ser anti-horário"


def test_malha_real_do_ibge_vem_anti_horaria_e_sai_horaria():
    """Fixture real (AC): o IBGE manda o externo anti-horário; a função o inverte."""
    malha = json.loads((RAIZ / "tests" / "fixtures" / "ibge_malhas_12_ac.json").read_text(encoding="utf-8"))
    geometrias = [f["geometry"] for f in malha["features"]]
    assert all(area_com_sinal(p[0]) > 0 for g in geometrias for p in aneis(g))  # premissa da issue
    for geometria in geometrias:
        orientada = orientar_geometria_d3(geometria)
        assert_convencao_d3(orientada)
        assert orientada["type"] == geometria["type"]


def test_orientacao_e_idempotente_e_nao_altera_a_entrada():
    original = quadrado(0)  # anti-horário
    copia = json.loads(json.dumps(original))
    uma_vez = orientar_geometria_d3(original)
    assert original == copia  # a geometria em cache não é alterada
    assert orientar_geometria_d3(uma_vez) == uma_vez
    assert sorted(map(tuple, uma_vez["coordinates"][0])) == sorted(map(tuple, original["coordinates"][0]))


def test_buraco_e_multipolygon_seguem_a_convencao_do_d3():
    externo = [[0.0, 0.0], [4.0, 0.0], [4.0, 4.0], [0.0, 4.0], [0.0, 0.0]]  # anti-horário
    buraco = [[1.0, 1.0], [1.0, 2.0], [2.0, 2.0], [2.0, 1.0], [1.0, 1.0]]  # horário
    ilha = [[10.0, 0.0], [10.0, 1.0], [11.0, 1.0], [11.0, 0.0], [10.0, 0.0]]  # já horário
    multi = {"type": "MultiPolygon", "coordinates": [[externo, buraco], [ilha]]}
    orientada = orientar_geometria_d3(multi)
    assert_convencao_d3(orientada)
    assert orientada["coordinates"][1][0] == ilha  # o que já está certo não muda


def test_malha_e_orientada_uma_vez_por_recorte(banco_falso, monkeypatch):
    """Issue #148: mexer num peso refaz a figura, mas não a orientação dos polígonos."""
    orientadas = []
    monkeypatch.setattr(dados, "orientar_geometria_d3", lambda g: orientadas.append(1) or orientar_geometria_d3(g))
    app = rodar()
    antes = mapa(app)
    assert len(orientadas) == NO_RANKING + FORA
    app.slider[0].set_value(31).run()
    assert not app.exception
    assert mapa(app) == antes
    assert len(orientadas) == NO_RANKING + FORA


def test_figura_do_mapa_leva_os_aneis_na_convencao_do_d3(banco_falso):
    figura = mapa(rodar())
    for camada in figura.data:
        for feature in camada.geojson["features"]:
            assert_convencao_d3(feature["geometry"])
