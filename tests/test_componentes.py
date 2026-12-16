"""Peças comuns do dashboard, src/app/componentes.py (issue #24, spec.md §8; PRD R7, R9).

Sem banco: formatadores pt-BR, legenda "Fonte · ano", mapa dos critérios, regras do banner de
frescor, estado dos filtros e a página principal renderizada com ``AppTest`` (dados falsos).
"""

import re
from datetime import date, datetime, timedelta, timezone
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
AGORA = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


# --- Formatadores ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("valor", "casas", "esperado"),
    [
        (1234.5, 1, "1.234,5"),
        (1234567, 0, "1.234.567"),
        (0.04, 1, "0,0"),
        (-0.04, 1, "0,0"),
        (-1234.56, 2, "-1.234,56"),
        (999.95, 1, "1.000,0"),
        (None, 1, "—"),
        (float("nan"), 1, "—"),
        (pd.NA, 0, "—"),
    ],
)
def test_formatar_numero(valor, casas, esperado):
    assert c.formatar_numero(valor, casas) == esperado


def test_formatar_numero_com_sinal():
    assert c.formatar_numero(2.5, 1, com_sinal=True) == "+2,5"
    assert c.formatar_numero(-2.5, 1, com_sinal=True) == "-2,5"
    assert c.formatar_numero(0, 1, com_sinal=True) == "0,0"


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [(12.345, "12,3%"), (0.75, "0,8%"), (-1.25, "-1,2%"), (100, "100,0%"), (None, "—")],
)
def test_formatar_percentual_uma_casa(valor, esperado):
    assert c.formatar_percentual(valor) == esperado


def test_ausente_nunca_vira_zero():
    for formatador in (c.formatar_numero, c.formatar_percentual, c.formatar_moeda, c.formatar_peso):
        assert formatador(None) == "—"
        assert "0" not in formatador(float("nan"))


@pytest.mark.parametrize(("peso", "esperado"), [(0.2, "20%"), (0.125, "12,5%"), (1, "100%"), (0.0001, "0,01%"), (0.1234, "12,34%")])
def test_formatar_peso(peso, esperado):
    assert c.formatar_peso(peso) == esperado


def test_formatar_moeda():
    assert c.formatar_moeda(45123.4) == "R$ 45.123"
    assert c.formatar_moeda(45123.4, 2) == "R$ 45.123,40"


def test_formatar_data_e_data_hora_em_brasilia():
    assert c.formatar_data(date(2026, 12, 3)) == "03/12/2026"
    # 02:30 UTC de 04/12 = 23:30 de 03/12 em Brasília (UTC−3)
    instante = datetime(2026, 12, 4, 2, 30, tzinfo=timezone.utc)
    assert c.formatar_data_hora(instante) == "03/12/2026 às 23:30"
    assert c.formatar_data(instante) == "03/12/2026"
    assert c.formatar_data_hora(pd.Timestamp(instante)) == "03/12/2026 às 23:30"
    assert c.formatar_data_hora(None) == "—"
    assert c.formatar_data(pd.NaT) == "—"


def test_formatar_faixa_populacao():
    assert c.formatar_faixa_populacao(100000, 500000) == "100 mil a 500 mil habitantes"
    assert c.formatar_faixa_populacao(50000, 2000000) == "50 mil a 2.000 mil habitantes"


@pytest.mark.parametrize(
    ("fonte", "ano", "esperado"),
    [
        ("IBGE, tabela 5938, PIB 2023", 2023, "Fonte: IBGE, tabela 5938, PIB 2023 · ano 2023"),
        ("IBGE, tabela 6579, estimativa 2026", 2026.0, "Fonte: IBGE, tabela 6579, estimativa 2026 · ano 2026"),
        ("IBGE, tabela 6579", None, "Fonte: IBGE, tabela 6579"),
        ("IBGE", "Censo 2022 → 2026", "Fonte: IBGE · ano Censo 2022 → 2026"),
        (None, 2023, "Fonte não informada · ano 2023"),
    ],
)
def test_legenda_fonte(fonte, ano, esperado):
    assert c.legenda_fonte(fonte, ano) == esperado


# --- Critérios do ranking -------------------------------------------------------------------


def test_criterios_sao_os_de_pesos_ranking():
    """Chaves = domínio do CHECK de gold.pesos_ranking.criterio (06_gold.sql)."""
    ddl = (RAIZ / "src/transformacao/sql/00_ddl/06_gold.sql").read_text(encoding="utf-8")
    dominio = re.search(r"criterio\s+text\s+NOT NULL CHECK \(criterio IN \(([^)]*)\)\)", ddl).group(1)
    assert list(c.CRITERIOS) == re.findall(r"'(\w+)'", dominio)


def test_criterios_apontam_para_colunas_do_ranking():
    for criterio in c.CRITERIOS.values():
        assert f"r.{criterio.coluna_nota}" in dados.SQL_RANKING
        assert f"r.{criterio.coluna_contribuicao}" in dados.SQL_RANKING
        assert criterio.nome and criterio.descricao and criterio.indicador and criterio.indicador_curto
        assert not re.search(r"\d+\s*%", criterio.descricao + criterio.indicador + criterio.indicador_curto)  # sem peso no texto


def test_criterio_principal():
    linha = {"contrib_populacao": 10.0, "contrib_pib_pc": 25.5, "contrib_cresc_pop": 20.0, "contrib_dinamismo": None}
    assert c.identificar_criterio_principal(linha) == "pib_per_capita"
    empate = {"contrib_populacao": 10.0, "contrib_pib_pc": 10.0}
    assert c.identificar_criterio_principal(empate) == "populacao"
    assert c.identificar_criterio_principal({"contrib_populacao": float("nan")}) is None


def test_motivo_diz_o_indicador_em_linguagem_simples():
    """Issue #83: o motivo diz qual indicador puxou a nota, com o texto do mapa único ``CRITERIOS``."""
    assert c.rotular_motivo("pib_per_capita") == "Poder de compra (PIB per capita)"
    assert c.rotular_motivo("populacao") == "Tamanho de mercado (número de habitantes)"
    assert c.rotular_motivo("crescimento_pop") == "Crescimento populacional (ritmo anual desde o último Censo)"
    assert c.rotular_motivo("dinamismo") == "Dinamismo econômico (crescimento real do PIB per capita)"
    for criterio in c.CRITERIOS.values():  # curto de verdade: cabe na coluna da tabela
        assert len(criterio.indicador_curto) <= 45, criterio.indicador_curto


def test_rotulos_cobrem_os_dominios_da_gold():
    ddl = (RAIZ / "src/transformacao/sql/00_ddl/06_gold.sql").read_text(encoding="utf-8")
    vereditos = re.findall(r"'([^']+)'", re.search(r"veredito\s+text\s+CHECK \(veredito IN \(([^)]*)\)", ddl).group(1))
    assert set(c.CORES_VEREDITO) == set(vereditos)
    sinais = re.findall(r"'(\w+)'", re.search(r"sinal\s+text\s+CHECK \(sinal IN \(([^)]*)\)", ddl).group(1))
    assert set(c.ROTULOS_SINAL) == {*sinais, None}
    indicadores = re.findall(r"'(\w+)'", re.search(r"indicador\s+text\s+PRIMARY KEY CHECK \(indicador IN \(([^)]*)\)", ddl).group(1))
    assert set(c.TITULOS_SINAL) == set(indicadores)


# --- Banner de frescor ---------------------------------------------------------------------


def frescor(sucesso=None, status=None, finalizado=None):
    return {
        "ultimo_sucesso_em": sucesso,
        "ultima_status": status,
        "ultima_iniciado_em": None if finalizado is None else finalizado - timedelta(minutes=5),
        "ultima_finalizado_em": finalizado,
    }


def test_frescor_em_dia():
    sucesso = AGORA - timedelta(days=1)
    avisos = c.avaliar_frescor(frescor(sucesso, "sucesso", sucesso), AGORA)
    assert [a.nivel for a in avisos] == ["ok"]
    assert "03/12/2026 às 09:00" in avisos[0].mensagem


def test_frescor_exatamente_7_dias_ainda_nao_alerta():
    sucesso = AGORA - timedelta(days=7)
    assert [a.nivel for a in c.avaliar_frescor(frescor(sucesso, "sucesso", sucesso), AGORA)] == ["ok"]


def test_frescor_mais_de_7_dias_alerta_amarelo():
    sucesso = AGORA - timedelta(days=7, minutes=1)
    avisos = c.avaliar_frescor(frescor(sucesso, "sucesso", sucesso), AGORA)
    assert [a.nivel for a in avisos] == ["alerta"]
    assert "27/11/2026" in avisos[0].mensagem and "há 7 dias" in avisos[0].mensagem


def test_ultima_execucao_falhou_avisa_com_a_data_dos_dados():
    sucesso = AGORA - timedelta(days=2)
    avisos = c.avaliar_frescor(frescor(sucesso, "falha", AGORA - timedelta(hours=3)), AGORA)
    assert [a.nivel for a in avisos] == ["falha"]
    assert "04/12/2026 às 06:00" in avisos[0].mensagem  # quando falhou
    assert "02/12/2026 às 09:00" in avisos[0].mensagem  # data dos dados exibidos


def test_falha_sem_hora_do_fim_usa_a_do_inicio():
    """Execução travada: o processo morreu antes de gravar o fim (issue #84)."""
    sucesso = AGORA - timedelta(days=2)
    travada = {**frescor(sucesso, "falha"), "ultima_iniciado_em": AGORA - timedelta(hours=3)}
    avisos = c.avaliar_frescor(travada, AGORA)
    assert [a.nivel for a in avisos] == ["falha"]
    assert "04/12/2026 às 06:00" in avisos[0].mensagem


def test_falha_e_dados_velhos_mostram_os_dois_avisos():
    sucesso = AGORA - timedelta(days=10)
    avisos = c.avaliar_frescor(frescor(sucesso, "falha", AGORA), AGORA)
    assert [a.nivel for a in avisos] == ["falha", "alerta"]


def test_sem_nenhum_sucesso():
    assert [a.nivel for a in c.avaliar_frescor(frescor(), AGORA)] == ["alerta"]
    assert [a.nivel for a in c.avaliar_frescor(frescor(None, "falha", AGORA), AGORA)] == ["falha", "alerta"]


def test_parcial_nao_e_falha():
    sucesso = AGORA - timedelta(days=1)
    assert [a.nivel for a in c.avaliar_frescor(frescor(sucesso, "parcial", AGORA), AGORA)] == ["ok"]


# --- Estado dos filtros --------------------------------------------------------------------

RECORTES = pd.DataFrame(
    [("N", "Norte", "AM"), ("N", "Norte", "PA"), ("NE", "Nordeste", "SE"), ("SE", "Sudeste", "MG"),
     ("SE", "Sudeste", "SP"), ("S", "Sul", "RS")],
    columns=["regiao_sigla", "regiao_nome", "uf_sigla"],
)
FAIXA = (100000, 500000)


def test_listas_de_regiao_e_uf():
    assert c.listar_regioes(RECORTES) == {"N": "Norte", "NE": "Nordeste", "SE": "Sudeste", "S": "Sul"}
    assert c.listar_ufs(RECORTES, "SE") == ["MG", "SP"]
    assert c.listar_ufs(RECORTES, "NE") == ["SE"]  # SE = Sergipe, região Nordeste
    assert c.listar_ufs(RECORTES, None) == ["AM", "MG", "PA", "RS", "SE", "SP"]


def test_estado_inicial_padrao():
    estado = {}
    c.inicializar_estado(estado, FAIXA)
    c.validar_estado(estado, RECORTES)
    filtros = c.montar_filtros(estado, FAIXA)
    assert filtros == c.Filtros(regiao=None, uf="MG", pop_min=100000, pop_max=500000, faixa_padrao=True)
    assert filtros.recorte == ("uf", "MG")


def test_inicializar_nao_sobrescreve_escolha_anterior():
    estado = {c.CHAVE_REGIAO: "S", c.CHAVE_UF: "RS", c.CHAVE_POP_MIN: 50000, c.CHAVE_POP_MAX: 900000}
    c.inicializar_estado(estado, FAIXA)
    filtros = c.montar_filtros(estado, FAIXA)
    assert (filtros.regiao, filtros.uf, filtros.faixa_padrao) == ("S", "RS", False)


def test_uf_fora_da_regiao_vira_todas():
    estado = {c.CHAVE_REGIAO: "N", c.CHAVE_UF: "MG", c.CHAVE_POP_MIN: 1, c.CHAVE_POP_MAX: 2}
    c.validar_estado(estado, RECORTES)
    assert estado[c.CHAVE_UF] is None
    assert c.montar_filtros(estado, FAIXA).recorte == ("regiao", "N")


def test_regiao_inexistente_e_faixa_invertida():
    estado = {c.CHAVE_REGIAO: "XX", c.CHAVE_UF: None, c.CHAVE_POP_MIN: 500000, c.CHAVE_POP_MAX: 100000}
    c.validar_estado(estado, RECORTES)
    assert estado[c.CHAVE_REGIAO] is None
    assert (estado[c.CHAVE_POP_MIN], estado[c.CHAVE_POP_MAX]) == (100000, 500000)
    assert c.montar_filtros(estado, FAIXA).recorte == ("brasil", "BR")


def test_restaurar_padrao():
    estado = {c.CHAVE_REGIAO: "S", c.CHAVE_UF: "RS", c.CHAVE_POP_MIN: 1, c.CHAVE_POP_MAX: 2, "outra": 1}
    c.restaurar_padrao(estado, FAIXA)
    assert estado == {c.CHAVE_REGIAO: None, c.CHAVE_UF: "MG", c.CHAVE_POP_MIN: 100000, c.CHAVE_POP_MAX: 500000, "outra": 1}


def test_conversao_widget_ida_e_volta():
    assert c.converter_para_widget(c.CHAVE_POP_MIN, 100000) == 100
    assert c.converter_do_widget(c.CHAVE_POP_MIN, 250) == 250000
    assert c.converter_para_widget(c.CHAVE_UF, None) == c.OPCAO_TODAS
    assert c.converter_do_widget(c.CHAVE_UF, c.OPCAO_TODAS) is None
    assert c.converter_do_widget(c.CHAVE_REGIAO, "SE") == "SE"


# --- Página principal renderizada (AppTest, dados falsos) -----------------------------------


@pytest.fixture
def app_falso(monkeypatch):
    """``dados.executar_consulta`` devolve dados fixos; ``main.py`` roda de verdade, sem banco."""
    ontem = datetime.now(timezone.utc) - timedelta(days=1)  # o banner compara com o relógio real
    estado = {"frescor": frescor(ontem, "sucesso", ontem)}

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_RECORTES:
            return RECORTES.copy()
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([estado["frescor"]])
        if sql in (dados.SQL_RANKING, dados.SQL_PESOS, dados.SQL_TERMOMETRO_SINAIS, dados.SQL_TERMOMETRO_VEREDITO):
            return pd.DataFrame()  # a página Início (main.py) lê isso; o conteúdo dela é testado em test_pagina_inicio.py
        raise AssertionError(f"consulta inesperada: {sql[:60]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))  # o que o "streamlit run" faz
    return estado


def rodar_main() -> AppTest:
    app = AppTest.from_file(str(PASTA_APP / "main.py"), default_timeout=30)
    return app.run()


def selectbox(app, rotulo):
    return next(s for s in app.sidebar.selectbox if s.label == rotulo)


def number_input(app, rotulo):
    return next(n for n in app.sidebar.number_input if n.label.startswith(rotulo))


def test_main_abre_com_filtros_padrao_e_banner(app_falso):
    app = rodar_main()
    assert not app.exception
    assert selectbox(app, "Região").value == c.OPCAO_TODAS
    assert selectbox(app, "UF").value == "MG"
    assert selectbox(app, "UF").options == ["Todas", "AM", "MG", "PA", "RS", "SE", "SP"]
    assert number_input(app, "População mínima").value == 100
    assert number_input(app, "População máxima").value == 500
    assert any(legenda.value.startswith(":material/schedule: Dados atualizados em") for legenda in app.caption)
    assert not app.warning


def test_trocar_regiao_restringe_ufs_e_mantem_estado(app_falso):
    app = rodar_main()
    selectbox(app, "Região").set_value("NE").run()
    assert selectbox(app, "UF").options == ["Todas", "SE"]
    assert selectbox(app, "UF").value == c.OPCAO_TODAS  # MG não é do Nordeste
    assert app.session_state[c.CHAVE_REGIAO] == "NE"
    assert app.session_state[c.CHAVE_UF] is None

    number_input(app, "População mínima").set_value(50).run()
    assert app.session_state[c.CHAVE_POP_MIN] == 50000

    app.run()  # nova execução do script (como ao trocar de página): a seleção continua
    assert selectbox(app, "Região").value == "NE"
    assert number_input(app, "População mínima").value == 50

    next(b for b in app.sidebar.button if b.label.startswith("Restaurar")).click().run()
    assert selectbox(app, "Região").value == c.OPCAO_TODAS
    assert selectbox(app, "UF").value == "MG"
    assert app.session_state[c.CHAVE_POP_MIN] == 100000


def test_banner_alerta_com_dados_velhos_e_falha(app_falso):
    agora = datetime.now(timezone.utc)
    app_falso["frescor"] = frescor(agora - timedelta(days=30), "falha", agora - timedelta(days=1))
    app = rodar_main()
    assert len(app.warning) == 2
    assert "falhou" in app.warning[0].value
    assert "Dados desatualizados" in app.warning[1].value


def test_sem_banco_mostra_erro_amigavel(monkeypatch):
    def falhar(sql, params=None):
        raise dados.psycopg.OperationalError("connection to server failed: senha123")

    monkeypatch.setattr(dados, "executar_consulta", falhar)
    monkeypatch.syspath_prepend(str(PASTA_APP))
    app = rodar_main()
    assert not app.exception
    assert app.error[0].value == c.MENSAGEM_ERRO_BANCO
    assert "senha123" not in str(app.error[0].value)
    assert not app.title  # a página parou antes do conteúdo


# --- Tabelas: número ordena como número, tela em pt-BR (issue #80) ---------------------------


def tabela_exemplo() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Município": ["Grande", "Pequena", "Sem dado"],
            "População": [1000.0, 200.0, None],
            "Ano": pd.array([2025, 2025, None], dtype="Int64"),
            "PIB per capita": [31418.4, 9000.0, float("nan")],
            "Crescimento": [1.5555, -0.2, None],
        }
    )


FORMATOS_EXEMPLO = {
    "População": c.formatar_numero,
    "Ano": c.formatar_ano,
    "PIB per capita": c.formatar_moeda,
    "Crescimento": lambda v: c.formatar_percentual(v, 2, com_sinal=True),
}


def test_estilizar_tabela_mantem_os_numeros_para_a_ordenacao():
    dados_tabela = c.estilizar_tabela(tabela_exemplo(), FORMATOS_EXEMPLO).data
    for coluna in FORMATOS_EXEMPLO:
        assert pd.api.types.is_float_dtype(dados_tabela[coluna]), coluna
    assert dados_tabela["População"].tolist()[:2] == [1000.0, 200.0]
    assert dados_tabela.sort_values("População")["Município"].tolist()[:2] == ["Pequena", "Grande"]
    assert dados_tabela["Município"].tolist() == ["Grande", "Pequena", "Sem dado"]  # texto fica texto


def test_estilizar_tabela_mostra_pt_br_e_ausente_como_traco():
    exibida = texto_exibido(c.estilizar_tabela(tabela_exemplo(), FORMATOS_EXEMPLO))
    assert exibida.loc[0].tolist() == ["Grande", "1.000", "2025", "R$ 31.418", "+1,56%"]
    assert exibida.loc[1].tolist() == ["Pequena", "200", "2025", "R$ 9.000", "-0,20%"]
    assert exibida.loc[2].tolist() == ["Sem dado", "—", "—", "—", "—"]  # nunca zero


def test_estilizar_tabela_nao_mexe_no_dataframe_original():
    tabela = tabela_exemplo().astype({"População": "object"})
    c.estilizar_tabela(tabela, FORMATOS_EXEMPLO)
    assert tabela["População"].dtype == object


def test_estilizar_tabela_recusa_texto_em_coluna_numerica():
    tabela = tabela_exemplo().assign(População=["1.000", "200", "—"])
    with pytest.raises((ValueError, TypeError)):
        c.estilizar_tabela(tabela, FORMATOS_EXEMPLO)


@pytest.mark.parametrize("valor, esperado", [(2025, "2025"), (2025.0, "2025"), (None, "—"), (float("nan"), "—")])
def test_formatar_ano_sem_separador_de_milhar(valor, esperado):
    assert c.formatar_ano(valor) == esperado


def test_renderizar_tabela_mostra_traco_no_ausente(monkeypatch):
    """A grade escreve "None" em célula vazia, mesmo com o texto do Styler; o ``placeholder`` corrige."""
    chamadas = []

    def dataframe_novo(data=None, *, hide_index=None, width=None, placeholder=None):
        chamadas.append((hide_index, placeholder))

    monkeypatch.setattr(st, "dataframe", dataframe_novo)
    c.renderizar_tabela(c.estilizar_tabela(tabela_exemplo(), FORMATOS_EXEMPLO))
    assert chamadas == [(True, "—")]


def test_renderizar_tabela_funciona_em_streamlit_sem_placeholder(monkeypatch):
    chamadas = []

    def dataframe_antigo(data=None, *, hide_index=None, width=None):
        chamadas.append(hide_index)

    monkeypatch.setattr(st, "dataframe", dataframe_antigo)
    c.renderizar_tabela(c.estilizar_tabela(tabela_exemplo(), FORMATOS_EXEMPLO), hide_index=False)
    assert chamadas == [False]
