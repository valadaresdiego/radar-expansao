"""Testes do termômetro de expansão (issue #21): gold.termometro_sinal e gold.termometro_veredito.

Rodam contra TEST_DB_URL (nunca produção), numa transação desfeita no fim. As séries são
sintéticas, gravadas direto em silver.fato_indicador_macro; só ``20_gold/04_termometro.sql`` roda.
"""

from datetime import date
from decimal import Decimal

import pytest

from src.transformacao import runner
from tests.apoio import DATA_REFERENCIA

pytestmark = pytest.mark.integracao

D = Decimal
# Datas atuais fixas; as bases caem 12 (Selic, dólar) e 3 (IPCA) meses antes.
SELIC_ATUAL, SELIC_BASE = date(2026, 6, 15), date(2025, 6, 15)
IPCA_ATUAL, IPCA_BASE = date(2026, 5, 1), date(2026, 2, 1)
DOLAR_ATUAL, DOLAR_BASE = date(2026, 6, 15), date(2025, 6, 15)  # base: domingo
NOMES = {"selic": "selic_meta", "ipca_12m": "ipca_12m", "dolar": "dolar"}


def preparar(conn) -> None:
    conn.execute("DELETE FROM silver.fato_indicador_macro")
    conn.execute(
        """
        INSERT INTO silver.dim_calendario
            (data, ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util)
        SELECT d::date, extract(year FROM d), extract(quarter FROM d), extract(month FROM d),
               to_char(d, 'TMMonth'), date_trunc('month', d)::date, extract(isodow FROM d),
               extract(isodow FROM d) < 6
        FROM generate_series(date '2024-01-01', date '2027-12-31', interval '1 day') AS d
        ON CONFLICT (data) DO NOTHING
        """
    )


def gravar(conn, indicador: str, pontos: list[tuple[date, Decimal | None]]) -> None:
    for data, valor in pontos:
        conn.execute(
            "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES (%s, %s, %s)",
            (NOMES[indicador], data, valor),
        )


def montar(conn, selic=None, ipca=None, dolar=None) -> None:
    """Cada argumento é (base, atual) ou None (indicador sem dados)."""
    preparar(conn)
    for indicador, par, d_base, d_atual in (
        ("selic", selic, SELIC_BASE, SELIC_ATUAL),
        ("ipca_12m", ipca, IPCA_BASE, IPCA_ATUAL),
        ("dolar", dolar, DOLAR_BASE, DOLAR_ATUAL),
    ):
        if par is not None:
            gravar(conn, indicador, [(d_base, par[0]), (d_atual, par[1])])


def rodar(conn, params=None):
    return runner.executar_pasta(conn, "20_gold", params or {}, prefixo="04_")


def sinais(conn) -> dict:
    linhas = conn.execute(
        "SELECT indicador, sinal, variacao, unidade_variacao, regra, valor_atual, data_base, "
        "valor_base, data_referencia FROM gold.termometro_sinal"
    ).fetchall()
    return {l[0]: l[1:] for l in linhas}


def veredito(conn):
    return conn.execute(
        "SELECT veredito, favoraveis, desfavoraveis, data_referencia FROM gold.termometro_veredito"
    ).fetchall()


# --- limites de cada sinal -------------------------------------------------------------------

@pytest.mark.parametrize(
    ("base", "atual", "esperado"),
    [
        (D("10.50"), D("10.00"), "favoravel"),    # -0,50 inclusivo
        (D("10.50"), D("10.50"), "neutro"),
        (D("10.50"), D("11.00"), "desfavoravel"),  # +0,50 inclusivo
        (D("10.50"), D("10.01"), "neutro"),       # -0,49
        (D("10.50"), D("10.99"), "neutro"),       # +0,49
        (D("10.50"), D("9.75"), "favoravel"),
    ],
)
def test_selic_limites(conn_teste, base, atual, esperado):
    montar(conn_teste, selic=(base, atual))
    rodar(conn_teste)
    assert sinais(conn_teste)["selic"][0] == esperado


@pytest.mark.parametrize(
    ("base", "atual", "esperado"),
    [
        (D("4.50"), D("4.25"), "favoravel"),       # -0,25 exato
        (D("4.50"), D("4.50"), "neutro"),
        (D("4.50"), D("4.75"), "desfavoravel"),    # +0,25 exato
        (D("4.50"), D("4.26"), "neutro"),          # -0,24
        (D("4.50"), D("4.74"), "neutro"),          # +0,24
        (D("4.50"), D("4.60"), "neutro"),          # +0,10: era o limite antes da calibração (#23)
        (D("4.50"), D("3.00"), "favoravel"),
    ],
)
def test_ipca_limites(conn_teste, base, atual, esperado):
    montar(conn_teste, ipca=(base, atual))
    rodar(conn_teste)
    assert sinais(conn_teste)["ipca_12m"][0] == esperado


@pytest.mark.parametrize(
    ("base", "atual", "esperado"),
    [
        (D("10.67"), D("10.38"), "neutro"),        # 2022-01, o caso da issue #61: caiu 0,29 com IPCA de 10,38%
        (D("4.82"), D("4.51"), "neutro"),          # 2024-01: 0,01 acima do teto
        (D("4.82"), D("4.50"), "favoravel"),       # no teto: inclusivo
        (D("4.82"), D("4.49"), "favoravel"),
        (D("10.00"), D("10.25"), "desfavoravel"),  # o teto só trava o favorável
        (D("10.00"), D("10.00"), "neutro"),        # acima do teto, sem variação: não vira desfavorável
    ],
)
def test_ipca_acima_do_teto_nunca_e_favoravel(conn_teste, base, atual, esperado):
    montar(conn_teste, ipca=(base, atual))
    rodar(conn_teste)
    assert sinais(conn_teste)["ipca_12m"][0] == esperado


def test_teto_do_ipca_tira_o_expandir_agora(conn_teste):
    # 2024-01, o único mês do histórico em que o teto muda o veredito (spec.md §5.6)
    montar(conn_teste, selic=FAV["selic"], ipca=(D("4.82"), D("4.51")), dolar=NEU["dolar"])
    rodar(conn_teste)
    assert veredito(conn_teste) == [("Expandir com cautela", 1, 0, SELIC_ATUAL)]


def test_teto_vale_so_para_o_ipca(conn_teste):
    # Selic de 10% e dólar de R$ 4,75 passam de 4,5 e seguem favoráveis
    montar(conn_teste, selic=FAV["selic"], dolar=FAV["dolar"])
    rodar(conn_teste)
    s = sinais(conn_teste)
    assert (s["selic"][0], s["dolar"][0]) == ("favoravel", "favoravel")


@pytest.mark.parametrize(
    ("base", "atual", "esperado"),
    [
        (D("5.0000"), D("4.7500"), "favoravel"),    # -5% exato
        (D("5.0000"), D("5.5000"), "desfavoravel"),  # +10% exato
        (D("5.0000"), D("4.7600"), "neutro"),       # -4,8%
        (D("5.0000"), D("5.4900"), "neutro"),       # +9,8%
        (D("5.0000"), D("5.0000"), "neutro"),
        (D("5.0000"), D("4.0000"), "favoravel"),
        (D("5.0000"), D("4.9999"), "neutro"),
    ],
)
def test_dolar_limites(conn_teste, base, atual, esperado):
    montar(conn_teste, dolar=(base, atual))
    rodar(conn_teste)
    assert sinais(conn_teste)["dolar"][0] == esperado


def test_dolar_proximo_do_limite_nao_arredonda_para_favoravel(conn_teste):
    # -4,996%: arredondar a 2 casas daria -5,00% e viraria favorável; o sinal usa o valor exato.
    montar(conn_teste, dolar=(D("5.0000"), D("4.7502")))
    rodar(conn_teste)
    sinal, variacao, _, regra, *_ = sinais(conn_teste)["dolar"]
    assert sinal == "neutro"
    assert variacao == D("-4.996")
    assert "Caiu 4,99%" in regra


def test_variacao_unidade_e_valores(conn_teste):
    montar(conn_teste, selic=(D("10.50"), D("9.75")), ipca=(D("4.50"), D("4.75")),
           dolar=(D("5.0000"), D("5.5000")))
    rodar(conn_teste)
    s = sinais(conn_teste)
    assert s["selic"][1:3] == (D("-0.75"), "p.p.")
    assert s["ipca_12m"][1:3] == (D("0.25"), "p.p.")
    assert s["dolar"][1:3] == (D("10"), "%")
    assert s["selic"][4] == D("9.75")
    assert s["selic"][5:7] == (SELIC_BASE, D("10.50"))
    assert s["selic"][7] == SELIC_ATUAL


def test_base_em_dia_sem_cotacao_pega_ultimo_valor_anterior(conn_teste):
    montar(conn_teste, dolar=(D("5.0000"), D("5.0000")))
    # 15/06/2025 é domingo: sexta 13/06 (cotação) e sábado 14/06 (sem cotação); pega a sexta
    conn_teste.execute(
        "UPDATE silver.fato_indicador_macro SET data = %s WHERE indicador = 'dolar' AND data = %s",
        (date(2025, 6, 13), DOLAR_BASE),
    )
    conn_teste.execute(
        "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES ('dolar', %s, 9)",
        (date(2025, 6, 16),),  # segunda, depois da data base: não pode ser usada
    )
    rodar(conn_teste)
    s = sinais(conn_teste)["dolar"]
    assert s[5] == date(2025, 6, 13)
    assert s[6] == D("5.0000")


def test_valor_nulo_mais_recente_e_ignorado(conn_teste):
    montar(conn_teste, selic=(D("10.50"), D("10.00")))
    gravar(conn_teste, "selic", [(date(2026, 6, 20), None)])
    rodar(conn_teste)
    s = sinais(conn_teste)["selic"]
    assert s[7] == SELIC_ATUAL
    assert s[0] == "favoravel"


# --- vereditos ---------------------------------------------------------------------------------
FAV = {"selic": (D("10.50"), D("10.00")), "ipca": (D("4.50"), D("4.25")), "dolar": (D("5"), D("4.75"))}
NEU = {"selic": (D("10.50"), D("10.50")), "ipca": (D("4.50"), D("4.50")), "dolar": (D("5"), D("5"))}
DES = {"selic": (D("10.50"), D("11.00")), "ipca": (D("4.50"), D("4.75")), "dolar": (D("5"), D("5.5"))}


@pytest.mark.parametrize(
    ("selic", "ipca", "dolar", "esperado", "fav", "desf"),
    [
        (FAV, FAV, FAV, "Expandir agora", 3, 0),
        (FAV, FAV, NEU, "Expandir agora", 2, 0),
        (FAV, FAV, DES, "Expandir com cautela", 2, 1),
        (FAV, NEU, NEU, "Expandir com cautela", 1, 0),
        (NEU, NEU, NEU, "Expandir com cautela", 0, 0),
        (DES, DES, NEU, "Esperar", 0, 2),
        (DES, DES, FAV, "Esperar", 1, 2),
        (DES, DES, DES, "Esperar", 0, 3),
        (DES, NEU, NEU, "Expandir com cautela", 0, 1),
        (FAV, DES, NEU, "Expandir com cautela", 1, 1),
    ],
)
def test_vereditos(conn_teste, selic, ipca, dolar, esperado, fav, desf):
    montar(conn_teste, selic=selic["selic"], ipca=ipca["ipca"], dolar=dolar["dolar"])
    rodar(conn_teste)
    assert veredito(conn_teste) == [(esperado, fav, desf, SELIC_ATUAL)]


# --- cardinalidade, dados faltando e idempotência ----------------------------------------------

def contar(conn):
    return (
        conn.execute("SELECT count(*) FROM gold.termometro_sinal").fetchone()[0],
        conn.execute("SELECT count(*) FROM gold.termometro_veredito").fetchone()[0],
    )


def test_duas_execucoes_mantem_3_sinais_e_1_veredito(conn_teste):
    montar(conn_teste, selic=FAV["selic"], ipca=FAV["ipca"], dolar=FAV["dolar"])
    rodar(conn_teste)
    assert contar(conn_teste) == (3, 1)
    rodar(conn_teste)
    assert contar(conn_teste) == (3, 1)


def test_indicador_sem_dado_vira_sinal_nulo_e_nao_conta(conn_teste):
    montar(conn_teste, selic=FAV["selic"], ipca=FAV["ipca"], dolar=None)
    rodar(conn_teste)
    assert contar(conn_teste) == (3, 1)
    dolar = sinais(conn_teste)["dolar"]
    assert dolar[0] is None and dolar[1] is None and dolar[2] is None
    assert dolar[3].startswith("Sem dado")
    assert veredito(conn_teste) == [("Expandir agora", 2, 0, SELIC_ATUAL)]


def test_indicador_sem_base_vira_sinal_nulo(conn_teste):
    montar(conn_teste, selic=FAV["selic"], ipca=FAV["ipca"])
    gravar(conn_teste, "dolar", [(DOLAR_ATUAL, D("5"))])  # nada com 12 meses de antecedência
    rodar(conn_teste)
    dolar = sinais(conn_teste)["dolar"]
    assert dolar[0] is None
    assert dolar[4] == D("5")  # valor_atual preenchido
    assert "Sem dado" in dolar[3] and "12 meses" in dolar[3]
    assert contar(conn_teste) == (3, 1)


def test_silver_vazia_gera_3_sinais_nulos_e_veredito_cautela(conn_teste):
    montar(conn_teste)
    rodar(conn_teste, {"data_referencia": DATA_REFERENCIA})
    assert contar(conn_teste) == (3, 1)
    assert all(s[0] is None for s in sinais(conn_teste).values())
    (v, fav, desf, data), = veredito(conn_teste)
    assert (v, fav, desf) == ("Expandir com cautela", 0, 0)
    assert data == DATA_REFERENCIA

    rodar(conn_teste, {"data_referencia": ""})  # parâmetro vazio: o fallback é o relógio do banco
    assert veredito(conn_teste)[0][3] == conn_teste.execute("SELECT current_date").fetchone()[0]


def test_rodar_de_novo_substitui_resultado_anterior(conn_teste):
    montar(conn_teste, selic=FAV["selic"], ipca=FAV["ipca"], dolar=FAV["dolar"])
    rodar(conn_teste)
    conn_teste.execute("DELETE FROM silver.fato_indicador_macro")
    rodar(conn_teste)
    assert all(s[0] is None for s in sinais(conn_teste).values())
    assert veredito(conn_teste)[0][0] == "Expandir com cautela"


# --- texto da regra ----------------------------------------------------------------------------

def test_regra_com_virgula_decimal(conn_teste):
    montar(conn_teste, selic=(D("10.50"), D("9.75")), ipca=(D("4.50"), D("4.75")),
           dolar=(D("5.0000"), D("5.5000")))
    rodar(conn_teste)
    s = sinais(conn_teste)
    assert s["selic"][3] == (
        "Caiu 0,75 p.p. em 12 meses (favorável se cair ≥ 0,5 p.p.; desfavorável se subir ≥ 0,5 p.p.)"
    )
    assert s["ipca_12m"][3] == (
        "Subiu 0,25 p.p. em 3 meses (favorável se cair ≥ 0,25 p.p. e estiver em até 4,5%; "
        "desfavorável se subir ≥ 0,25 p.p.)"
    )
    assert s["dolar"][3] == (
        "Subiu 10,00% em 12 meses (favorável se cair ≥ 5%; desfavorável se subir ≥ 10%)"
    )
    assert "." not in s["selic"][3].replace("p.p.", "")


def test_regra_sem_variacao(conn_teste):
    montar(conn_teste, selic=(D("10.50"), D("10.50")))
    rodar(conn_teste)
    assert sinais(conn_teste)["selic"][3].startswith("Ficou estável (0,00 p.p.) em 12 meses")


# --- ops ---------------------------------------------------------------------------------------

def test_grava_etapas_so_com_execucao_id(conn_teste):
    montar(conn_teste, selic=FAV["selic"], ipca=FAV["ipca"], dolar=None)
    sql = "SELECT count(*) FROM ops.execucao_etapa WHERE camada = 'gold' AND tabela LIKE 'termometro%'"
    antes = conn_teste.execute(sql).fetchone()[0]
    rodar(conn_teste)
    assert conn_teste.execute(sql).fetchone()[0] == antes

    execucao_id = conn_teste.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'todas', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]
    rodar(conn_teste, {"execucao_id": execucao_id})
    etapas = conn_teste.execute(
        "SELECT tabela, linhas_inseridas, nulos FROM ops.execucao_etapa"
        " WHERE execucao_id = %s ORDER BY tabela",
        (execucao_id,),
    ).fetchall()
    assert etapas == [("termometro_sinal", 3, {"sinal": 1}), ("termometro_veredito", 1, None)]
