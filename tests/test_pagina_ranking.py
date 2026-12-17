"""Página Ranking, src/app/paginas/1_Ranking.py (issue #26, spec.md §8), com ``AppTest`` e dados falsos.

Sem banco e sem rede: ``dados.executar_consulta`` devolve DataFrames fixos conforme o SQL pedido.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import componentes as c
from src.app import dados
from src.criterios import CRITERIOS, identificar_criterio_principal, rotular_motivo
from tests.apoio import texto_exibido

RAIZ = Path(__file__).resolve().parents[1]
PASTA_APP = RAIZ / "src" / "app"
PAGINA = PASTA_APP / "paginas" / "1_Ranking.py"

RECORTES = pd.DataFrame(
    [("SE", "Sudeste", "MG"), ("SE", "Sudeste", "SP"), ("S", "Sul", "RS")],
    columns=["regiao_sigla", "regiao_nome", "uf_sigla"],
)
PESOS = {"populacao": 0.30, "pib_per_capita": 0.30, "crescimento_pop": 0.25, "dinamismo": 0.15}
COLUNAS_PCTL = {"pctl_populacao": "populacao", "pctl_pib_pc": "pib_per_capita",
                "pctl_cresc_pop": "crescimento_pop", "pctl_dinamismo": "dinamismo"}
COLUNAS_CONTRIB = {"contrib_populacao": "populacao", "contrib_pib_pc": "pib_per_capita",
                   "contrib_cresc_pop": "crescimento_pop", "contrib_dinamismo": "dinamismo"}


def fabricar_ranking(n: int, uf: str = "MG") -> pd.DataFrame:
    """``n`` municípios fictícios: notas decrescentes; score = soma das contribuições (como a gold)."""
    linhas = []
    for i in range(n):
        pctl = {col: round(100 - 7 * i - k * 3, 2) for k, col in enumerate(COLUNAS_PCTL)}
        contrib = {
            cc: round(PESOS[crit] * pctl[cp], 2)
            for (cp, _), (cc, crit) in zip(COLUNAS_PCTL.items(), COLUNAS_CONTRIB.items())
        }
        linhas.append(
            {
                "posicao": i + 1, "municipio_id": f"31{i:05d}", "nome": f"Cidade {i + 1}", "uf_sigla": uf,
                "regiao_sigla": "SE", "score": round(sum(contrib.values()), 2), **pctl, **contrib,
                "populacao": 400000 - i * 10000, "ano_populacao": 2026, "cagr_pop_pct": 1.5, "janela_pop": "Censo 2022 → 2026",
                "pib_per_capita": 45000.0, "ano_pib": 2023, "cresc_real_pib_pc_pct": 3.0, "janela_pib": "2020 → 2023",
                "fonte_populacao": "IBGE, tabela 6579, estimativa 2026", "fonte_pib": "IBGE, tabela 5938, PIB 2023",
            }
        )
    return pd.DataFrame(linhas)


SEM_DADOS = pd.DataFrame(
    [("5101837", "Cidade Sem Censo", "MT", "CO", 150000, 2026, "sem Censo 2022; sem PIB 2023")],
    columns=["municipio_id", "nome", "uf_sigla", "regiao_sigla", "populacao", "ano_populacao", "motivo_exclusao"],
)


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def banco_falso(monkeypatch):
    """Estado mutável: o teste troca ``ranking``, ``sem_dados`` e ``pesos`` e reexecuta a página."""
    ontem = datetime.now(UTC) - timedelta(days=1)
    estado = {
        "ranking": fabricar_ranking(12),
        "sem_dados": SEM_DADOS.copy(),
        "pesos": dict(PESOS),
        "chamadas": [],
    }

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([{"ultimo_sucesso_em": ontem, "ultima_status": "sucesso",
                                  "ultima_iniciado_em": ontem, "ultima_finalizado_em": ontem}])
        if sql == dados.SQL_PESOS:
            return pd.DataFrame({"criterio": list(estado["pesos"]), "peso": list(estado["pesos"].values())})
        if sql == dados.SQL_SEM_DADOS:
            return estado["sem_dados"].copy()
        if sql == dados.SQL_MALHA:  # o mapa tem testes próprios em test_pagina_ranking_mapa.py
            return pd.DataFrame(columns=["municipio_id", "nome", "uf_sigla", "regiao_sigla", "geometria"])
        if sql in (dados.SQL_RANKING, dados.SQL_FN_RANKING):
            estado["chamadas"].append((sql, dict(params)))
            return estado["ranking"].copy()
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))  # o que o "streamlit run" faz
    return estado


def rodar() -> AppTest:
    return AppTest.from_file(str(PAGINA), default_timeout=30).run()


def textos(app) -> str:
    return "\n".join(m.value for m in app.markdown)


def valores(eixo) -> list:
    """Valores de um eixo: lista comum ou array binário (``{"dtype", "bdata"}``) do plotly 6."""
    if isinstance(eixo, dict):
        return np.frombuffer(base64.b64decode(eixo["bdata"]), dtype=eixo["dtype"]).tolist()
    return list(eixo)


def figura(app) -> go.Figure:
    """Figura enviada ao navegador (o JSON usa arrays binários; ``from_json`` os decodifica)."""
    return pio.from_json(app.get("plotly_chart")[0].proto.spec)


# --- Tabela, destaque e gráfico -----------------------------------------------------------------


def test_tabela_top_10_com_notas_e_destaque_do_top_5(banco_falso):
    app = rodar()
    assert not app.exception
    tabela = app.dataframe[0].value
    assert len(tabela) == 10  # 12 elegíveis, só o top 10
    assert list(tabela.columns) == [
        "Posição", "Município", "UF", "Principal motivo",
        "Tamanho de mercado", "Poder de compra", "Crescimento populacional", "Dinamismo econômico", "Nota final",
    ]
    # O dado é número (o clique no cabeçalho ordena por ele: 10 depois de 9)...
    assert tabela["Posição"].tolist() == list(range(1, 11))
    for coluna in (*(k.nome for k in CRITERIOS.values()), "Nota final"):
        assert pd.api.types.is_float_dtype(tabela[coluna]), coluna
    # ...e a tela mostra pt-BR.
    tela = texto_exibido(app.dataframe[0])
    assert tela["Posição"].tolist()[:6] == ["★ 1º", "★ 2º", "★ 3º", "★ 4º", "★ 5º", "6º"]
    primeira = banco_falso["ranking"].iloc[0]
    assert tela["Nota final"][0] == c.formatar_numero(primeira["score"], 1)
    assert tela["Tamanho de mercado"][0] == c.formatar_numero(primeira["pctl_populacao"], 1)
    principal = identificar_criterio_principal(primeira)
    assert principal in {"populacao", "pib_per_capita"}
    assert tabela["Principal motivo"][0] == rotular_motivo(principal)  # ex.: "Poder de compra (PIB per capita)"


def test_soma_das_barras_e_a_nota_final(banco_falso):
    app = rodar()
    fig = figura(app)
    barras = [t for t in fig.data if t.type == "bar"]
    assert [t.name for t in barras] == [crit.nome for crit in CRITERIOS.values()]
    ranking = banco_falso["ranking"].head(10)
    for i, score in enumerate(ranking["score"]):
        soma = sum(valores(t.x)[i] for t in barras)
        assert soma == pytest.approx(score, abs=0.011)
    rotulos = next(t for t in fig.data if t.type == "scatter").text
    assert rotulos[0] == c.formatar_numero(ranking["score"].iloc[0], 1)
    assert fig.layout.separators == ",."


def test_fonte_e_ano_dos_indicadores_visiveis(banco_falso):
    legendas = "\n".join(x.value for x in rodar().caption)
    assert "Fonte: IBGE, tabela 6579, estimativa 2026 · ano 2026" in legendas
    assert "Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023" in legendas
    assert "Censo 2022 → 2026" in legendas and "2020 → 2023" in legendas


# --- Filtros ------------------------------------------------------------------------------------


def test_filtros_atualizam_tabela_grafico_e_excluidos(banco_falso):
    app = rodar()
    sql, params = banco_falso["chamadas"][-1]
    assert sql == dados.SQL_RANKING and params == {"recorte_tipo": "uf", "recorte": "MG"}

    banco_falso["ranking"] = fabricar_ranking(3, uf="RS")
    banco_falso["sem_dados"] = SEM_DADOS.assign(nome="Outra Cidade Sem Dados", uf_sigla="RS")
    next(s for s in app.sidebar.selectbox if s.label == "UF").set_value("RS").run()

    assert banco_falso["chamadas"][-1][1] == {"recorte_tipo": "uf", "recorte": "RS"}
    assert len(app.dataframe[0].value) == 3
    assert set(app.dataframe[0].value["UF"]) == {"RS"}
    assert len(valores(figura(app).data[0].y)) == 3
    assert app.dataframe[1].value["Município"].tolist() == ["Outra Cidade Sem Dados"]


def test_outra_faixa_chama_fn_ranking(banco_falso):
    app = rodar()
    next(n for n in app.sidebar.number_input if n.label.startswith("População mínima")).set_value(50).run()
    sql, params = banco_falso["chamadas"][-1]
    assert sql == dados.SQL_FN_RANKING
    assert params == {"uf": "MG", "regiao": None, "pop_min": 50000, "pop_max": 500000, "pesos": None}


def test_filtro_sem_resultado_sugere_ampliar_a_faixa(banco_falso):
    banco_falso["ranking"] = fabricar_ranking(0)
    app = rodar()
    assert not app.exception
    assert [i.value for i in app.info] == [c.MENSAGEM_FILTRO_VAZIO]
    assert "Nenhum município nesta faixa" in app.info[0].value and "Amplie a faixa" in app.info[0].value
    assert not app.get("plotly_chart")
    assert len(app.dataframe) == 1  # só a lista de excluídos
    assert "Como o ranking é calculado" in [s.value for s in app.subheader]  # o bloco continua


# --- Sem dados suficientes ----------------------------------------------------------------------


def test_lista_sem_dados_mostra_motivo_e_nunca_nota(banco_falso):
    app = rodar()
    excluidos = app.dataframe[1].value
    assert excluidos["Município"].tolist() == ["Cidade Sem Censo"]
    assert excluidos["Motivo"].tolist() == ["sem Censo 2022; sem PIB 2023"]
    assert not any("nota" in col.lower() for col in excluidos.columns)
    assert "Cidade Sem Censo" not in app.dataframe[0].value["Município"].tolist()


def test_populacao_e_motivo_ausentes_viram_traco(banco_falso):
    banco_falso["sem_dados"] = SEM_DADOS.assign(populacao=None, motivo_exclusao=None)
    elemento = rodar().dataframe[1]
    assert elemento.value["População"].isna().all()  # ausente no dado, nunca zero
    excluidos = texto_exibido(elemento)
    assert excluidos["População"].tolist() == ["—"] and excluidos["Motivo"].tolist() == ["—"]


def test_sem_excluidos(banco_falso):
    banco_falso["sem_dados"] = SEM_DADOS.iloc[0:0]
    app = rodar()
    assert len(app.dataframe) == 1
    assert any("Todos os municípios do filtro têm os quatro indicadores" in x.value for x in app.caption)


# --- "Como o ranking é calculado" ---------------------------------------------------------------


def test_explicacao_usa_os_pesos_da_gold(banco_falso):
    app = rodar()
    assert "Como o ranking é calculado" in [s.value for s in app.subheader]
    texto = textos(app)
    for item in ("**1. Quem entra.**", "**2. Os quatro critérios", "**3. Nota de 0 a 100", "**4. Nota final.**", "**5. Limitações.**"):
        assert item in texto
    assert "100 mil a 500 mil habitantes" in texto
    assert "Tamanho de mercado** (30%)" in texto and "Crescimento populacional** (25%)" in texto
    assert "30% × nota de tamanho de mercado + 30% × nota de poder de compra" in texto
    assert "concorrência" in texto and "2 anos de atraso" in texto and "não é renda" in texto


def test_mudar_peso_no_banco_muda_o_texto_sem_mexer_no_codigo(banco_falso):
    antes = textos(rodar())
    banco_falso["pesos"] = {"populacao": 0.40, "pib_per_capita": 0.20, "crescimento_pop": 0.25, "dinamismo": 0.15}
    st.cache_data.clear()
    depois = textos(rodar())
    assert "Tamanho de mercado** (30%)" in antes
    assert "Tamanho de mercado** (40%)" in depois and "Poder de compra** (20%)" in depois
    assert "40% × nota de tamanho de mercado" in depois


def test_sem_pesos_avisa_em_vez_de_inventar(banco_falso):
    banco_falso["pesos"] = {}
    app = rodar()
    assert not app.exception
    assert any("pesos do ranking não estão disponíveis" in w.value for w in app.warning)
    assert "**2. Os quatro critérios" not in textos(app)


def test_pagina_nao_tem_peso_nem_sql_fixos():
    fonte = PAGINA.read_text(encoding="utf-8")
    assert "0.30" not in fonte and "0.25" not in fonte and "0.15" not in fonte
    assert "SELECT " not in fonte and "psycopg" not in fonte  # SQL só em dados.py
    assert "bronze" not in fonte and "silver" not in fonte


def test_sem_banco_mostra_erro_amigavel(monkeypatch):
    def falhar(sql, params=None):
        raise dados.psycopg.OperationalError("connection failed")

    monkeypatch.setattr(dados, "executar_consulta", falhar)
    monkeypatch.syspath_prepend(str(PASTA_APP))
    app = rodar()
    assert not app.exception
    assert app.error[0].value == c.MENSAGEM_ERRO_BANCO
    assert not app.title


# --- Pesos ajustáveis (issue #36, PRD R11) -------------------------------------------------------


def slider(app, criterio: str):
    nome = CRITERIOS[criterio].nome
    return next(s for s in app.slider if s.label == nome)


def botao(app, rotulo: str):
    return next(b for b in app.button if b.label == rotulo)


def avisos(app) -> str:
    return " ".join(w.value for w in app.warning)


def test_sliders_comecam_no_padrao_do_banco_e_sem_aviso(banco_falso):
    app = rodar()
    assert not app.exception
    assert [slider(app, k).value for k in PESOS] == [30.0, 30.0, 25.0, 15.0]  # lidos de gold.pesos_ranking
    assert "Pesos personalizados" not in avisos(app)
    assert banco_falso["chamadas"][-1][0] == dados.SQL_RANKING  # padrão: tabela materializada


def test_padrao_vem_do_banco_e_nao_do_codigo(banco_falso):
    banco_falso["pesos"] = {"populacao": 0.4, "pib_per_capita": 0.3, "crescimento_pop": 0.2, "dinamismo": 0.1}
    app = rodar()
    assert [slider(app, k).value for k in banco_falso["pesos"]] == [40.0, 30.0, 20.0, 10.0]


def test_pesos_somando_100_recalculam_com_p_pesos_e_avisam(banco_falso):
    app = rodar()
    slider(app, "populacao").set_value(40.0).run()
    assert "somam 110%" in app.error[0].value  # 40+30+25+15: bloqueado
    slider(app, "dinamismo").set_value(5.0).run()  # 40+30+25+5 = 100

    sql, params = banco_falso["chamadas"][-1]
    assert sql == dados.SQL_FN_RANKING  # pesos personalizados: sempre a função, mesmo na faixa padrão
    assert json.loads(params["pesos"]) == {
        "populacao": 0.4, "pib_per_capita": 0.3, "crescimento_pop": 0.25, "dinamismo": 0.05,
    }
    assert "Pesos personalizados" in avisos(app)
    assert "40% × nota de tamanho de mercado" in textos(app)  # o bloco "Como é calculado" reflete os pesos em uso
    assert "5% × nota de dinamismo econômico" in textos(app)


def test_soma_diferente_de_100_bloqueia_e_mantem_o_ultimo_valido(banco_falso):
    app = rodar()
    antes = len(banco_falso["chamadas"])
    slider(app, "populacao").set_value(50.0).run()  # soma 120%

    assert "somam 120%" in app.error[0].value and "precisam somar 100%" in app.error[0].value
    assert all(sql == dados.SQL_RANKING for sql, _ in banco_falso["chamadas"][antes:])  # segue com o padrão
    assert "Pesos personalizados" not in avisos(app)


def test_voltar_ao_padrao_restaura_os_pesos_da_tabela(banco_falso):
    app = rodar()
    slider(app, "populacao").set_value(40.0).run()
    slider(app, "dinamismo").set_value(5.0).run()
    assert "Pesos personalizados" in avisos(app)

    botao(app, "Voltar ao padrão").click().run()

    assert [slider(app, k).value for k in PESOS] == [30.0, 30.0, 25.0, 15.0]
    assert "Pesos personalizados" not in avisos(app)
    assert not app.error
    assert "30% × nota de tamanho de mercado" in textos(app)


def test_pesos_personalizados_voltando_aos_valores_padrao_nao_avisam(banco_falso):
    app = rodar()
    slider(app, "populacao").set_value(40.0).run()
    slider(app, "dinamismo").set_value(5.0).run()
    slider(app, "populacao").set_value(30.0).run()
    slider(app, "dinamismo").set_value(15.0).run()
    assert "Pesos personalizados" not in avisos(app)
    assert "30% × nota de tamanho de mercado" in textos(app)


# --- Exportação em CSV (issue #37) ---------------------------------------------------------------


@pytest.fixture
def pagina(banco_falso):
    """A página como módulo, para chamar as funções puras (``montar_csv`` etc.) sem Streamlit."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("pagina_ranking", PAGINA)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def ler_csv(conteudo: bytes) -> pd.DataFrame:
    import io

    return pd.read_csv(io.StringIO(conteudo.decode("utf-8-sig")), sep=";", decimal=",", dtype=str, keep_default_na=False)


def test_csv_formato_excel_pt_br(pagina):
    ranking = fabricar_ranking(3).assign(nome=["São Luís do Quitunde", "Pará de Minas", "Açaí"])
    bruto = pagina.montar_csv(ranking)
    assert bruto.startswith(b"\xef\xbb\xbf")  # BOM UTF-8
    texto = bruto.decode("utf-8-sig")
    linhas = texto.split("\r\n")
    assert linhas[0].count(";") == linhas[1].count(";")
    assert "São Luís do Quitunde" in texto and "Pará de Minas" in texto and "Açaí" in texto
    tabela = ler_csv(bruto)
    primeira = ranking.iloc[0]
    assert tabela["Nota final"][0] == f"{primeira['score']:.1f}".replace(".", ",")  # decimal vírgula
    assert tabela["População"][0] == "400000"  # sem separador de milhar
    assert tabela["PIB per capita (R$)"][0] == "45000,0"
    assert tabela["Posição"].tolist() == ["1", "2", "3"]  # número puro, sem "º" nem "★"
    assert "★" not in texto


def test_csv_mesmas_colunas_da_tela_e_complemento_no_fim(pagina):
    ranking = fabricar_ranking(12)
    tela = list(pagina.montar_tabela_top(ranking).columns)
    csv = list(ler_csv(pagina.montar_csv(ranking)).columns)
    assert csv[: len(tela)] == tela
    assert csv[len(tela):] == [
        "População", "Ano da população", "Fonte da população", "PIB per capita (R$)", "Ano do PIB", "Fonte do PIB",
        "Crescimento populacional (% ao ano)", "Período do crescimento populacional",
        "Crescimento real do PIB per capita (% ao ano)", "Período do crescimento do PIB per capita", "Top 5",
    ]


def test_csv_leva_o_ranking_completo_na_ordem_da_tela(pagina):
    ranking = fabricar_ranking(12)
    embaralhado = ranking.sample(frac=1, random_state=1)
    tabela = ler_csv(pagina.montar_csv(embaralhado))
    assert len(tabela) == 12  # a tela mostra 10; o CSV leva todos
    assert tabela["Posição"].tolist() == [str(i) for i in range(1, 13)]
    assert tabela["Município"].tolist() == [f"Cidade {i}" for i in range(1, 13)]
    assert tabela["Top 5"].tolist() == ["Sim"] * 5 + ["Não"] * 7
    tela = texto_exibido(pagina.estilizar_top(pagina.montar_tabela_top(ranking)))
    assert tabela["Nota final"].tolist()[:10] == tela["Nota final"].tolist()
    assert tabela["Principal motivo"].tolist()[:10] == tela["Principal motivo"].tolist()


def test_csv_ausente_vira_vazio_nunca_zero(pagina):
    ranking = fabricar_ranking(2)
    ranking.loc[1, ["cagr_pop_pct", "janela_pop", "pib_per_capita", "ano_pib", "fonte_pib"]] = np.nan
    ranking.loc[1, "pctl_dinamismo"] = np.nan
    linha = ler_csv(pagina.montar_csv(ranking)).iloc[1]
    for coluna in ["Crescimento populacional (% ao ano)", "Período do crescimento populacional",
                   "PIB per capita (R$)", "Ano do PIB", "Fonte do PIB", "Dinamismo econômico"]:
        assert linha[coluna] == "", coluna
    assert linha["População"] != ""


def test_nome_do_arquivo_com_recorte_faixa_e_data(pagina):
    from datetime import date

    dia = date(2026, 12, 3)
    assert pagina.montar_nome_arquivo("MG", None, 100000, 500000, dia) == "ranking_MG_100-500mil_2026-12-03.csv"
    assert pagina.montar_nome_arquivo(None, "SE", 50000, 1000000, dia) == "ranking_SE_50-1000mil_2026-12-03.csv"
    assert pagina.montar_nome_arquivo(None, None, 100000, 500000, dia) == "ranking_BR_100-500mil_2026-12-03.csv"


def botao_csv(app):
    return [b for b in app.get("download_button")]


def test_botao_de_download_na_pagina(banco_falso):
    app = rodar()
    assert not app.exception
    botoes = botao_csv(app)
    assert len(botoes) == 1
    proto = botoes[0].proto
    assert "12 municípios" in proto.label



def test_sem_elegiveis_nao_mostra_botao(banco_falso):
    banco_falso["ranking"] = fabricar_ranking(0)
    app = rodar()
    assert not app.exception
    assert botao_csv(app) == []
