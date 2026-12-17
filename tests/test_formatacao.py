"""Formatadores pt-BR e tabelas do dashboard, src/app/formatacao.py (spec.md §8, issue #80). Sem banco."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from src.app import formatacao as f
from tests.apoio import texto_exibido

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
    assert f.formatar_numero(valor, casas) == esperado


def test_formatar_numero_com_sinal():
    assert f.formatar_numero(2.5, 1, com_sinal=True) == "+2,5"
    assert f.formatar_numero(-2.5, 1, com_sinal=True) == "-2,5"
    assert f.formatar_numero(0, 1, com_sinal=True) == "0,0"


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [(12.345, "12,3%"), (0.75, "0,8%"), (-1.25, "-1,2%"), (100, "100,0%"), (None, "—")],
)
def test_formatar_percentual_uma_casa(valor, esperado):
    assert f.formatar_percentual(valor) == esperado


def test_ausente_nunca_vira_zero():
    for formatador in (f.formatar_numero, f.formatar_percentual, f.formatar_moeda, f.formatar_peso):
        assert formatador(None) == "—"
        assert "0" not in formatador(float("nan"))


@pytest.mark.parametrize(("peso", "esperado"), [(0.2, "20%"), (0.125, "12,5%"), (1, "100%"), (0.0001, "0,01%"), (0.1234, "12,34%")])
def test_formatar_peso(peso, esperado):
    assert f.formatar_peso(peso) == esperado


def test_formatar_moeda():
    assert f.formatar_moeda(45123.4) == "R$ 45.123"
    assert f.formatar_moeda(45123.4, 2) == "R$ 45.123,40"


def test_formatar_data_e_data_hora_em_brasilia():
    assert f.formatar_data(date(2026, 12, 3)) == "03/12/2026"
    # 02:30 UTC de 04/12 = 23:30 de 03/12 em Brasília (UTC−3)
    instante = datetime(2026, 12, 4, 2, 30, tzinfo=UTC)
    assert f.formatar_data_hora(instante) == "03/12/2026 às 23:30"
    assert f.formatar_data(instante) == "03/12/2026"
    assert f.formatar_data_hora(pd.Timestamp(instante)) == "03/12/2026 às 23:30"
    assert f.formatar_data_hora(None) == "—"
    assert f.formatar_data(pd.NaT) == "—"


def test_formatar_faixa_populacao():
    assert f.formatar_faixa_populacao(100000, 500000) == "100 mil a 500 mil habitantes"
    assert f.formatar_faixa_populacao(50000, 2000000) == "50 mil a 2.000 mil habitantes"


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
    assert f.legenda_fonte(fonte, ano) == esperado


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
    "População": f.formatar_numero,
    "Ano": f.formatar_ano,
    "PIB per capita": f.formatar_moeda,
    "Crescimento": lambda v: f.formatar_percentual(v, 2, com_sinal=True),
}


def test_estilizar_tabela_mantem_os_numeros_para_a_ordenacao():
    dados_tabela = f.estilizar_tabela(tabela_exemplo(), FORMATOS_EXEMPLO).data
    for coluna in FORMATOS_EXEMPLO:
        assert pd.api.types.is_float_dtype(dados_tabela[coluna]), coluna
    assert dados_tabela["População"].tolist()[:2] == [1000.0, 200.0]
    assert dados_tabela.sort_values("População")["Município"].tolist()[:2] == ["Pequena", "Grande"]
    assert dados_tabela["Município"].tolist() == ["Grande", "Pequena", "Sem dado"]  # texto fica texto


def test_estilizar_tabela_mostra_pt_br_e_ausente_como_traco():
    exibida = texto_exibido(f.estilizar_tabela(tabela_exemplo(), FORMATOS_EXEMPLO))
    assert exibida.loc[0].tolist() == ["Grande", "1.000", "2025", "R$ 31.418", "+1,56%"]
    assert exibida.loc[1].tolist() == ["Pequena", "200", "2025", "R$ 9.000", "-0,20%"]
    assert exibida.loc[2].tolist() == ["Sem dado", "—", "—", "—", "—"]  # nunca zero


def test_estilizar_tabela_nao_mexe_no_dataframe_original():
    tabela = tabela_exemplo().astype({"População": "object"})
    f.estilizar_tabela(tabela, FORMATOS_EXEMPLO)
    assert tabela["População"].dtype == object


def test_estilizar_tabela_recusa_texto_em_coluna_numerica():
    tabela = tabela_exemplo().assign(População=["1.000", "200", "—"])
    with pytest.raises((ValueError, TypeError)):
        f.estilizar_tabela(tabela, FORMATOS_EXEMPLO)


@pytest.mark.parametrize("valor, esperado", [(2025, "2025"), (2025.0, "2025"), (None, "—"), (float("nan"), "—")])
def test_formatar_ano_sem_separador_de_milhar(valor, esperado):
    assert f.formatar_ano(valor) == esperado
