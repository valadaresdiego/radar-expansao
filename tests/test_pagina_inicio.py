"""Página Início, src/app/main.py (issue #25, spec.md §8): AppTest com dados falsos, sem banco."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import componentes as c
from src.app import dados

PASTA_APP = Path(__file__).resolve().parents[1] / "src" / "app"

RECORTES = pd.DataFrame(
    {
        "regiao_sigla": ["SE", "SE", "S"],
        "regiao_nome": ["Sudeste", "Sudeste", "Sul"],
        "uf_sigla": ["MG", "SP", "RS"],
    }
)

CRITERIO_DESTAQUE = ["pib_pc", "populacao", "cresc_pop", "dinamismo", "pib_pc", "populacao"]


def ranking_falso(linhas: int = 6) -> pd.DataFrame:
    registros = []
    for i in range(linhas):
        registro = {
            "posicao": i + 1,
            "municipio_id": f"31{i:05d}",
            "nome": f"Cidade {i + 1}",
            "uf_sigla": "MG",
            "regiao_sigla": "SE",
            "score": 90.0 - i,
            "populacao": 300000 - i * 1000,
        }
        for sufixo in ("populacao", "pib_pc", "cresc_pop", "dinamismo"):
            registro[f"pctl_{sufixo}"] = 40.0
            registro[f"contrib_{sufixo}"] = 5.0
        registro[f"pctl_{CRITERIO_DESTAQUE[i]}"] = 87.0
        registro[f"contrib_{CRITERIO_DESTAQUE[i]}"] = 30.0
        registros.append(registro)
    return pd.DataFrame(registros)


SINAIS = pd.DataFrame(
    {
        "indicador": ["selic", "ipca_12m", "dolar"],
        "sinal": ["favoravel", "favoravel", None],
        "variacao": [-0.75, -0.4, None],
    }
)
VEREDITO = pd.DataFrame(
    [{"data_referencia": "2026-12-03", "favoraveis": 2, "desfavoraveis": 0, "veredito": "Expandir agora", "calculado_em": None}]
)
PESOS = pd.DataFrame(
    {"criterio": ["populacao", "pib_per_capita", "crescimento_pop", "dinamismo"], "peso": [0.35, 0.3, 0.2, 0.15]}
)


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def app_falso(monkeypatch):
    ontem = datetime.now(timezone.utc) - timedelta(days=1)
    estado = {
        "ranking": ranking_falso(),
        "sinais": SINAIS,
        "veredito": VEREDITO,
        "consultas": [],
        "resumo": None,
        "consultas_resumo": [],
        "frescor": {
            "ultimo_sucesso_em": ontem,
            "ultima_status": "sucesso",
            "ultima_iniciado_em": ontem,
            "ultima_finalizado_em": ontem,
        },
    }

    def executar(sql, params=None):
        estado["consultas"].append(sql)
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([estado["frescor"]])
        if sql == dados.SQL_RANKING:
            return estado["ranking"]
        if sql == dados.SQL_FN_RANKING:
            return estado["ranking"]
        if sql == dados.SQL_RESUMO_IA:
            estado["consultas_resumo"].append(params)
            return pd.DataFrame() if estado["resumo"] is None else pd.DataFrame([estado["resumo"]])
        if sql == dados.SQL_PESOS:
            return PESOS
        if sql == dados.SQL_TERMOMETRO_SINAIS:
            return estado["sinais"]
        if sql == dados.SQL_TERMOMETRO_VEREDITO:
            return estado["veredito"]
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))
    return estado


def rodar() -> AppTest:
    return AppTest.from_file(str(PASTA_APP / "main.py"), default_timeout=30).run()


def textos(app) -> str:
    """Todo o texto visível (markdown, legendas, métricas), para procurar frases."""
    partes = [m.value for m in app.markdown] + [x.value for x in app.caption]
    partes += [f"{m.label} {m.value}" for m in app.metric]
    # st.page_link não aparece em markdown/caption.
    partes += [link.proto.label for link in app.get("page_link")]
    return "\n".join(partes)


def test_abre_com_veredito_top5_motivo_e_data_sem_clique(app_falso):
    app = rodar()
    assert not app.exception
    texto = textos(app)
    assert ":green[Expandir agora]" in texto  # veredito em destaque, com a cor do veredito
    assert "Selic meta: Favorável" in texto and "Dólar (câmbio livre): Sem dado" in texto
    assert [m.value for m in app.metric] == ["90,0", "89,0", "88,0", "87,0", "86,0"]  # top 5, não 6
    for i in range(1, 6):
        assert f"**Cidade {i}** (MG)" in texto
    assert "Cidade 6" not in texto
    assert "Destaque: poder de compra (PIB per capita, nota 87 de 100)" in texto
    assert "Destaque: tamanho de mercado (número de habitantes, nota 87 de 100)" in texto
    assert any(x.value.startswith(":material/schedule: Dados atualizados em") for x in app.caption)  # data dos dados
    assert not app.main.button and not app.tabs and not app.expander  # nada escondido atrás de clique


def test_pesos_vem_do_banco_e_recorte_padrao(app_falso):
    app = rodar()
    texto = textos(app)
    assert "Tamanho de mercado 35%; Poder de compra 30%; Crescimento populacional 20%; Dinamismo econômico 15%" in texto
    assert "Cidades para priorizar: MG" in [s.value for s in app.subheader]
    assert "100 mil a 500 mil habitantes" in texto
    assert dados.SQL_PESOS in app_falso["consultas"]


def test_ausente_vira_traco_nunca_zero(app_falso):
    ranking = ranking_falso()
    ranking.loc[0, "score"] = None
    ranking.loc[0, "populacao"] = None
    for sufixo in ("populacao", "pib_pc", "cresc_pop", "dinamismo"):
        ranking.loc[1, f"contrib_{sufixo}"] = None
    app_falso["ranking"] = ranking
    app = rodar()
    assert not app.exception
    assert [m.value for m in app.metric][:2] == ["—", "89,0"]
    texto = textos(app)
    assert "— habitantes" in texto
    assert not any(m.value == "0" or m.value == "0,0" for m in app.metric)
    assert any(m.value == "—" for m in app.metric)
    # Cidade 2 sem nenhuma contribuição: motivo "—", sem inventar critério
    assert c.TRACO in [x.value for x in app.markdown]


def test_filtro_vazio_mostra_mensagem_e_mantem_veredito(app_falso):
    app_falso["ranking"] = ranking_falso(0)
    app = rodar()
    assert not app.exception
    assert [i.value for i in app.info] == [c.MENSAGEM_FILTRO_VAZIO]
    assert not app.metric
    assert ":green[Expandir agora]" in textos(app)


def test_sem_veredito_avisa_e_mostra_top5(app_falso):
    app_falso["veredito"] = pd.DataFrame()
    app_falso["sinais"] = pd.DataFrame()
    app = rodar()
    assert not app.exception
    assert any("ainda não tem veredito" in i.value for i in app.info)
    assert len(app.metric) == 5


def test_links_para_as_demais_paginas(app_falso):
    app = rodar()
    texto = textos(app)
    for nome in ("Ranking", "Mercado da UF", "Municípios", "Brasil por região", "Termômetro", "Status do pipeline"):
        assert nome in texto


def test_banner_de_frescor_alerta_com_dados_velhos(app_falso):
    velho = datetime.now(timezone.utc) - timedelta(days=30)
    app_falso["frescor"] = {
        "ultimo_sucesso_em": velho,
        "ultima_status": "sucesso",
        "ultima_iniciado_em": velho,
        "ultima_finalizado_em": velho,
    }
    app = rodar()
    assert len(app.warning) == 1 and "Dados desatualizados" in app.warning[0].value


def resumo_falso(ranking: pd.DataFrame | None = None, texto: str = "Cidade 1 lidera o ranking de MG com nota 90,0.") -> dict:
    """Linha de ``gold.resumo_ia`` cuja entrada tem as mesmas cidades do top 5 do ranking falso."""
    ranking = ranking_falso() if ranking is None else ranking
    return {
        "texto": texto,
        "modelo": "openai/gpt-oss-120b",
        "prompt_versao": "1",
        "entrada": {"ranking": [{"nome": nome} for nome in ranking.head(5)["nome"]]},
        "gerado_em": datetime(2026, 12, 4, 12, 30, tzinfo=timezone.utc),
    }


def test_resumo_ia_aparece_com_selo_e_data_de_geracao(app_falso):
    app_falso["resumo"] = resumo_falso(texto="Cidade 1 lidera com R$ 45.123 de PIB per capita.")
    app = rodar()
    assert not app.exception
    assert app_falso["consultas_resumo"] == [{"recorte_tipo": "uf", "recorte": "MG"}]
    texto = textos(app)
    assert "Gerado por IA" in texto and "04/12/2026 às 09:30" in texto  # data em horário de Brasília
    assert "Cidade 1 lidera com R$ 45.123 de PIB per capita." not in texto  # "$" escapado: não vira fórmula
    assert r"Cidade 1 lidera com R\$ 45.123 de PIB per capita." in texto


def test_sem_resumo_nada_aparece(app_falso):
    app = rodar()
    assert not app.exception
    assert "Gerado por IA" not in textos(app)
    assert len(app.metric) == 5  # o resto da página segue igual


def test_resumo_de_outro_top5_nao_aparece(app_falso):
    antigo = ranking_falso()
    antigo["nome"] = [f"Antiga {i}" for i in range(6)]
    app_falso["resumo"] = resumo_falso(antigo)
    app = rodar()
    assert not app.exception
    assert "Gerado por IA" not in textos(app)


def test_resumo_so_vale_na_faixa_padrao(app_falso):
    app_falso["resumo"] = resumo_falso()
    app = AppTest.from_file(str(PASTA_APP / "main.py"), default_timeout=30)
    app.session_state[c.CHAVE_POP_MIN] = 50000
    app.run()
    assert not app.exception
    assert app_falso["consultas_resumo"] == []  # nem consulta
    assert "Gerado por IA" not in textos(app)


# --- Menu lateral (issue #103) ----------------------------------------------------------------

MENU = [  # (título no menu, caminho na URL pública); as URLs já foram compartilhadas e não mudam
    ("Início", ""),
    ("Ranking", "Ranking"),
    ("Mercado da UF", "Mercado_da_UF"),
    ("Municípios", "Municipios"),
    ("Brasil por região", "Brasil_por_Regiao"),
    ("Termômetro", "Termometro"),
    ("Status do pipeline", "Status"),
]


@pytest.fixture
def menu(app_falso, monkeypatch):
    """Roda a Início e devolve as páginas que ela entregou ao ``st.navigation``."""
    chamadas = []
    navigation = st.navigation

    def espiar(paginas, **kwargs):
        chamadas.append(paginas)
        return navigation(paginas, **kwargs)

    monkeypatch.setattr(st, "navigation", espiar)
    app = rodar()
    assert not app.exception
    assert len(chamadas) == 1
    return chamadas[0]


def test_menu_tem_os_titulos_acentuados_e_as_urls_de_sempre(menu):
    assert [(p.title, p.url_path) for p in menu] == MENU


def test_links_da_inicio_levam_as_paginas_do_menu(app_falso):
    links = rodar().get("page_link")
    assert [link.proto.page for link in links] == [url for _, url in MENU[1:]]
    assert [link.proto.label.split(":")[0] for link in links] == [titulo for titulo, _ in MENU[1:]]


def test_sem_pasta_pages_o_menu_automatico_nao_volta():
    """Com páginas em ``src/app/pages/``, abrir ``/Ranking`` num processo novo não passa por ``main.py``: volta o menu "main"."""
    assert not list((PASTA_APP / "pages").glob("*.py"))
