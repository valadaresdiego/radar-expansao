"""Página Termômetro, src/app/paginas/5_Termometro.py (issue #30, spec.md §5.6, §5.7, §8).

Sem banco: ``AppTest`` com ``dados.executar_consulta`` trocada por dados falsos.
"""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import componentes as c
from src.app import dados

PASTA_APP = Path(dados.__file__).resolve().parent
PAGINA = PASTA_APP / "paginas" / "5_Termometro.py"

RECORTES = pd.DataFrame([("SE", "Sudeste", "MG")], columns=["regiao_sigla", "regiao_nome", "uf_sigla"])
FONTES = pd.DataFrame(
    [
        ("dolar", "BCB", "10813", "BCB/SGS 10813"),
        ("ipca_12m", "IBGE", "7060", "IBGE 7060"),
        ("ipca_mensal", "IBGE", "7060", "IBGE 7060"),
        ("selic_meta", "BCB", "432", "BCB/SGS 432"),
    ],
    columns=["indicador", "fonte", "codigo", "rotulo"],
)
SINAIS = pd.DataFrame(
    [
        ("selic", date(2026, 12, 3), 14.25, date(2025, 12, 3), 15.0, -0.75, "p.p.", "favoravel",
         "Caiu 0,75 p.p. em 12 meses (favorável se cair ≥ 0,5 p.p.; desfavorável se subir ≥ 0,5 p.p.)"),
        ("ipca_12m", date(2026, 11, 1), 4.1, date(2026, 8, 1), 4.0, 0.1, "p.p.", "neutro",
         "Subiu 0,10 p.p. em 3 meses (favorável se cair ≥ 0,25 p.p. e estiver em até 4,5%; "
         "desfavorável se subir ≥ 0,25 p.p.)"),
        ("dolar", date(2026, 12, 3), 5.5, date(2025, 12, 3), 5.0, 10.0, "%", "desfavoravel",
         "Subiu 10,00% em 12 meses (favorável se cair ≥ 5%; desfavorável se subir ≥ 10%)"),
    ],
    columns=["indicador", "data_referencia", "valor_atual", "data_base", "valor_base", "variacao",
             "unidade_variacao", "sinal", "regra"],
)
VEREDITO = pd.DataFrame(
    [(date(2026, 12, 3), 1, 1, "Expandir com cautela", datetime(2026, 12, 4, tzinfo=timezone.utc))],
    columns=["data_referencia", "favoraveis", "desfavoraveis", "veredito", "calculado_em"],
)


def macro_falso(ipca_do_mes_corrente: bool) -> pd.DataFrame:
    meses = pd.date_range("2025-01-01", "2026-12-01", freq="MS")
    linhas = [
        (m.date(), 14.0, 5.5, 5.4, 0.4, 4.5) for m in meses
    ]
    quadro = pd.DataFrame(
        linhas, columns=["mes", "selic_meta", "dolar_fim_mes", "dolar_media", "ipca_mensal", "ipca_12m"]
    )
    if not ipca_do_mes_corrente:
        quadro.loc[quadro.index[-1], ["ipca_mensal", "ipca_12m"]] = None
    return quadro


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def banco_falso(monkeypatch):
    """Respostas fixas por consulta; ``estado`` permite trocar uma delas dentro do teste."""
    ontem = datetime.now(timezone.utc) - timedelta(days=1)
    estado = {
        "sinais": SINAIS.copy(),
        "veredito": VEREDITO.copy(),
        "macro": macro_falso(ipca_do_mes_corrente=False),
        "fontes": FONTES.copy(),
    }

    def executar(sql, params=None):
        respostas = {
            dados.SQL_FAIXA_PADRAO: lambda: pd.DataFrame({"pop_min": [100000], "pop_max": [500000]}),
            dados.SQL_RECORTES: lambda: RECORTES.copy(),
            dados.SQL_FRESCOR: lambda: pd.DataFrame(
                [{"ultimo_sucesso_em": ontem, "ultima_status": "sucesso",
                  "ultima_iniciado_em": ontem, "ultima_finalizado_em": ontem}]
            ),
            dados.SQL_TERMOMETRO_SINAIS: lambda: estado["sinais"],
            dados.SQL_TERMOMETRO_VEREDITO: lambda: estado["veredito"],
            dados.SQL_CONTEXTO_MACRO: lambda: estado["macro"],
            dados.SQL_FONTES_MACRO: lambda: estado["fontes"],
        }
        if sql not in respostas:
            raise AssertionError(f"consulta inesperada: {sql[:60]}")
        return respostas[sql]()

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))  # o que o "streamlit run" faz (import raiz)
    return estado


def rodar() -> AppTest:
    return AppTest.from_file(str(PAGINA), default_timeout=30).run()


def textos(app) -> str:
    elementos = [*app.markdown, *app.caption, *app.info, *app.subheader, *app.header, *app.title]
    return "\n".join(e.value for e in elementos)


def test_mostra_veredito_com_a_cor_do_veredito(banco_falso):
    app = rodar()
    assert not app.exception
    veredito = next(m.value for m in app.markdown if "Veredito do momento" in m.value)
    assert f":{c.CORES_VEREDITO['Expandir com cautela']}[**Expandir com cautela**]" in veredito
    assert "1 sinal(is) favorável(is) e 1 desfavorável(is) de 3" in textos(app)
    assert "03/12/2026" in textos(app)


def test_tres_cartoes_com_valor_base_variacao_e_regra(banco_falso):
    app = rodar()
    assert [m.value for m in app.metric] == ["14,25% a.a.", "4,10%", "R$ 5,50"]
    assert [m.delta for m in app.metric] == ["-0,75 p.p.", "+0,10 p.p.", "+10,00%"]
    texto = textos(app)
    assert "Valor base: **15,00% a.a.** em 03/12/2025" in texto
    assert "Valor base: **R$ 5,00** em 03/12/2025" in texto
    for regra in SINAIS["regra"]:
        assert regra in texto
    assert [m.value for m in app.markdown if m.value.startswith("**")] == [
        f"**{c.TITULOS_SINAL[i]}**" for i in ("selic", "ipca_12m", "dolar")
    ]


def test_fonte_de_cada_serie_vem_do_banco(banco_falso):
    app = rodar()
    legendas = [x.value for x in app.caption]
    assert "Fonte: BCB/SGS 432 · ano 2026" in legendas  # cartão da Selic
    assert "Fonte: IBGE 7060 · ano 2026" in legendas  # cartão do IPCA
    assert "Fonte: BCB/SGS 10813 · ano 2026" in legendas  # cartão do dólar
    assert "Fonte: BCB/SGS 432" in legendas  # gráfico da Selic
    assert "Fonte: BCB/SGS 10813" in legendas
    assert legendas.count("Fonte: IBGE 7060") == 1  # IPCA mensal e 12m: uma legenda só


def test_sem_fonte_no_banco_nao_inventa_codigo(banco_falso):
    banco_falso["fontes"] = FONTES.iloc[0:0]
    app = rodar()
    assert not app.exception
    legendas = [x.value for x in app.caption]
    assert "Fonte não informada · ano 2026" in legendas
    assert not any("SGS" in x or "IBGE 7060" in x for x in legendas)


def test_tres_graficos_e_nota_do_ipca_nao_divulgado(banco_falso):
    app = rodar()
    assert len(app.get("plotly_chart")) == 3
    nota = next(i.value for i in app.info if "ainda não foi divulgado" in i.value)
    assert "dez/2026" in nota


def test_sem_nota_quando_o_ipca_do_mes_corrente_existe(banco_falso):
    banco_falso["macro"] = macro_falso(ipca_do_mes_corrente=True)
    app = rodar()
    assert not any("ainda não foi divulgado" in i.value for i in app.info)


def test_indicador_sem_dado_aparece_como_traco_e_sem_sinal(banco_falso):
    sinais = banco_falso["sinais"]
    sinais.loc[sinais["indicador"] == "ipca_12m", ["data_base", "valor_base", "variacao", "unidade_variacao", "sinal"]] = None
    sinais.loc[sinais["indicador"] == "ipca_12m", "regra"] = "Sem dado: sem valor de base há 3 meses para comparar"
    app = rodar()
    assert not app.exception
    assert app.metric[1].delta in (None, "")
    texto = textos(app)
    assert "Valor base: **—** em —" in texto
    assert "Sem dado: sem valor de base há 3 meses para comparar" in texto


def test_gold_vazia_mostra_aviso_em_vez_de_quebrar(banco_falso):
    banco_falso["sinais"] = SINAIS.iloc[0:0]
    banco_falso["veredito"] = VEREDITO.iloc[0:0]
    banco_falso["macro"] = macro_falso(True).iloc[0:0]
    app = rodar()
    assert not app.exception
    assert any("ainda não tem dados" in i.value for i in app.info)
    assert not app.metric
    assert any("Sem série mensal" in i.value for i in app.info)


def test_graficos_em_pt_br_e_sem_zero_no_lugar_de_ausente(banco_falso):
    """Os builders puros: separadores pt-BR, eixos com unidade e lacuna (None) no IPCA ausente."""
    import importlib.util

    macro = banco_falso["macro"]
    spec = importlib.util.spec_from_file_location("pagina_termometro", PAGINA)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    figs = [modulo.grafico_selic(macro), modulo.grafico_dolar(macro), modulo.grafico_ipca(macro)]
    assert [f.layout.yaxis.title.text for f in figs] == ["% ao ano", "R$ por US$", "% (variação do IPCA)"]
    assert all(f.layout.separators == ",." for f in figs)
    assert figs[0].data[0].x[0] == "jan/2025" and figs[0].data[0].x[-1] == "dez/2026"
    assert len(figs[0].data[0].x) == 24
    assert figs[2].data[0].y[-1] is None and figs[2].data[1].y[-1] is None
