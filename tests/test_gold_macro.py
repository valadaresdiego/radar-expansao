"""Testes de gold.contexto_macro (issue #20, spec.md §3.4 e §5.7).

Rodam contra TEST_DB_URL (nunca produção), numa transação desfeita no fim. Dois cenários:
série sintética gravada direto na silver (regras do mês) e fixtures reais do BCB e do IBGE
passando por bronze -> ``10_silver`` -> ``20_gold``.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.transformacao import runner
from tests.apoio import DATA_REFERENCIA, gravar_bcb, gravar_ipca, nova_execucao

pytestmark = pytest.mark.integracao

PASTA_SILVER = "10_silver"
PASTA_GOLD = "20_gold"
PREFIXO = "03_"
COLUNAS = "mes, selic_meta, dolar_fim_mes, dolar_media, ipca_mensal, ipca_12m"


def rodar_gold(conn, execucao_id=None, data_referencia=DATA_REFERENCIA):
    params = {"data_referencia": data_referencia}
    if execucao_id:
        params["execucao_id"] = execucao_id
    return runner.executar_pasta(conn, PASTA_GOLD, params, prefixo=PREFIXO)


def mes_corrente() -> date:
    return DATA_REFERENCIA.replace(day=1)


def somar_meses(mes: date, n: int) -> date:
    indice = mes.year * 12 + mes.month - 1 + n
    return date(indice // 12, indice % 12 + 1, 1)


def linhas(conn) -> list[tuple]:
    return conn.execute(f"SELECT {COLUNAS} FROM gold.contexto_macro ORDER BY mes").fetchall()


def linha(conn, mes: date) -> tuple:
    achadas = conn.execute(
        f"SELECT {COLUNAS} FROM gold.contexto_macro WHERE mes = %s", (mes,)
    ).fetchall()
    assert len(achadas) == 1, f"esperava 1 linha para {mes}, achei {len(achadas)}"
    return achadas[0]


def gravar_fato(conn, indicador: str, pontos: dict[date, str | None]) -> None:
    for data, valor in pontos.items():
        conn.execute(
            "INSERT INTO silver.fato_indicador_macro (indicador, data, valor) VALUES (%s, %s, %s)",
            (indicador, data, None if valor is None else Decimal(valor)),
        )


def etapa_gold(conn, execucao_id) -> tuple | None:
    return conn.execute(
        "SELECT linhas_inseridas, nulos FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'gold' AND tabela = 'contexto_macro'"
        " AND status = 'sucesso'",
        (execucao_id,),
    ).fetchone()


MAIO = date(2026, 5, 1)  # 31/05/2026 é domingo; 29/05 é sexta


def montar_sintetico(conn):
    """Silver com calendário e uma série sintética que começa em maio de 2026."""
    runner.executar_pasta(conn, PASTA_SILVER, {"data_referencia": DATA_REFERENCIA})
    gravar_fato(
        conn,
        "selic_meta",
        {
            date(2026, 5, 5): "14.75",
            date(2026, 5, 20): "14.50",  # mudança no meio do mês
            date(2026, 5, 31): None,  # último dia sem valor: vale o último não nulo
            date(2026, 6, 10): "14.00",
        },
    )
    gravar_fato(
        conn,
        "dolar",
        {
            date(2026, 5, 4): "5.00",
            date(2026, 5, 15): "5.20",
            date(2026, 5, 28): "5.40",  # quinta: último dia útil com cotação
            date(2026, 5, 29): None,  # sexta sem cotação
            date(2026, 5, 30): "9.99",  # sábado: não conta como fim de mês
            date(2026, 6, 1): "5.50",
        },
    )
    gravar_fato(conn, "ipca_mensal", {MAIO: "0.50"})
    gravar_fato(conn, "ipca_12m", {MAIO: "4.80"})
    return conn


CENARIOS = {"sintetico": montar_sintetico}


@pytest.fixture
def conn_teste(pilha_de_cenarios, request):
    """Uma conexão para o módulo: os cenários que o teste pede, mais um savepoint só dele."""
    with pilha_de_cenarios.isolar(CENARIOS, request.fixturenames) as conn:
        yield conn


@pytest.fixture
def sintetico(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("sintetico")


def test_arquivo_do_contexto_macro_existe_na_pasta_gold():
    nomes = [a.name for a in runner.listar_arquivos(PASTA_GOLD, PREFIXO)]
    assert "03_contexto_macro.sql" in nomes


def test_uma_linha_por_mes_sem_buracos_ate_o_mes_corrente(sintetico):
    rodar_gold(sintetico)
    meses = [r[0] for r in linhas(sintetico)]
    esperado = []
    mes = MAIO
    while mes <= mes_corrente():
        esperado.append(mes)
        mes = somar_meses(mes, 1)
    assert meses == esperado
    assert meses[0] == MAIO
    assert meses[-1] == mes_corrente()


@pytest.mark.parametrize(
    "data_referencia, ultimo_mes",
    [
        (date(2026, 8, 15), date(2026, 8, 1)),
        (date(2027, 2, 10), date(2027, 2, 1)),
        (date(2026, 12, 31), date(2026, 12, 1)),
    ],
)
def test_fim_da_serie_segue_a_data_de_referencia(sintetico, data_referencia, ultimo_mes):
    rodar_gold(sintetico, data_referencia=data_referencia)
    meses = [r[0] for r in linhas(sintetico)]
    assert meses[0] == MAIO
    assert meses[-1] == ultimo_mes
    assert len(meses) == (ultimo_mes.year - MAIO.year) * 12 + ultimo_mes.month - MAIO.month + 1


def test_data_de_referencia_vazia_cai_no_relogio(sintetico):
    rodar_gold(sintetico, data_referencia=date(2026, 8, 15))
    assert linhas(sintetico)[-1][0] == date(2026, 8, 1)  # o parâmetro vale na transação inteira
    rodar_gold(sintetico, data_referencia="")
    hoje = sintetico.execute("SELECT date_trunc('month', current_date)::date").fetchone()[0]
    assert linhas(sintetico)[-1][0] == hoje


def test_selic_e_o_ultimo_valor_nao_nulo_do_mes(sintetico):
    rodar_gold(sintetico)
    assert linha(sintetico, MAIO)[1] == Decimal("14.50")
    assert linha(sintetico, date(2026, 6, 1))[1] == Decimal("14.00")


def test_dolar_fim_de_mes_e_o_ultimo_dia_util_com_cotacao(sintetico):
    rodar_gold(sintetico)
    assert linha(sintetico, MAIO)[2] == Decimal("5.40")
    assert linha(sintetico, date(2026, 6, 1))[2] == Decimal("5.50")


def test_dolar_media_ignora_nulos(sintetico):
    rodar_gold(sintetico)
    # (5.00 + 5.20 + 5.40 + 9.99) / 4; o nulo de 29/05 fica de fora da conta
    assert linha(sintetico, MAIO)[3] == Decimal("6.3975")


def test_ipca_e_o_valor_do_mes(sintetico):
    rodar_gold(sintetico)
    _, _, _, _, mensal, doze_meses = linha(sintetico, MAIO)
    assert (mensal, doze_meses) == (Decimal("0.50"), Decimal("4.80"))


def test_mes_sem_dados_fica_nulo_nunca_zero(sintetico):
    rodar_gold(sintetico)
    corrente = linha(sintetico, mes_corrente())
    if mes_corrente() > date(2026, 6, 1):
        assert corrente[1:] == (None, None, None, None, None)
    assert linha(sintetico, date(2026, 6, 1))[4:] == (None, None)  # IPCA ainda não divulgado
    assert sintetico.execute(
        "SELECT count(*) FROM gold.contexto_macro WHERE 0 IN"
        " (selic_meta, dolar_fim_mes, dolar_media, ipca_mensal, ipca_12m)"
    ).fetchone()[0] == 0


def test_ipca_do_mes_corrente_e_nulo(sintetico):
    rodar_gold(sintetico)
    assert linha(sintetico, mes_corrente())[4:] == (None, None)


def test_sem_fatos_macro_a_tabela_fica_vazia(conn_teste):
    runner.executar_pasta(conn_teste, PASTA_SILVER, {"data_referencia": DATA_REFERENCIA})
    rodar_gold(conn_teste)
    assert linhas(conn_teste) == []


def test_etapa_gravada_em_ops_com_execucao_id(sintetico):
    execucao_id = nova_execucao(sintetico)
    rodar_gold(sintetico, execucao_id)
    inseridas, nulos = etapa_gold(sintetico, execucao_id)
    total = len(linhas(sintetico))
    assert inseridas == total
    meses_depois_de_junho = total - 2  # maio e junho têm dados de Selic e dólar
    assert nulos == {
        "selic_meta": meses_depois_de_junho,
        "dolar_fim_mes": meses_depois_de_junho,
        "dolar_media": meses_depois_de_junho,
        "ipca_mensal": total - 1,
        "ipca_12m": total - 1,
    }


def test_sem_execucao_id_nao_grava_etapa(sintetico):
    antes = sintetico.execute(
        "SELECT count(*) FROM ops.execucao_etapa WHERE camada = 'gold'"
    ).fetchone()[0]
    rodar_gold(sintetico)
    depois = sintetico.execute(
        "SELECT count(*) FROM ops.execucao_etapa WHERE camada = 'gold'"
    ).fetchone()[0]
    assert depois == antes


def test_idempotente(sintetico):
    rodar_gold(sintetico)
    primeira = linhas(sintetico)
    rodar_gold(sintetico)
    assert linhas(sintetico) == primeira


def test_reconstrucao_descarta_o_que_saiu_da_silver(sintetico):
    rodar_gold(sintetico)
    sintetico.execute("DELETE FROM silver.fato_indicador_macro WHERE indicador = 'dolar'")
    rodar_gold(sintetico)
    assert linha(sintetico, MAIO)[2:4] == (None, None)


# --- fixtures reais: bronze -> silver -> gold -------------------------------------------------

def test_fixtures_reais_conferem_com_o_json(conn_teste, carregar_fixture):
    selic = carregar_fixture("bcb_432")
    dolar = carregar_fixture("bcb_10813")
    gravar_ipca(conn_teste, carregar_fixture("ibge_7060_br"), 63)
    gravar_ipca(conn_teste, carregar_fixture("ibge_7060_2265_br"), 2265)
    gravar_bcb(conn_teste, selic, 432)
    gravar_bcb(conn_teste, dolar, 10813)
    runner.executar_pasta(conn_teste, PASTA_SILVER, {"data_referencia": DATA_REFERENCIA})
    rodar_gold(conn_teste)

    def pontos(serie):
        return [
            (datetime.strptime(p["data"], "%d/%m/%Y").date(), Decimal(p["valor"])) for p in serie
        ]

    mes = date(2026, 10, 1)
    selic_mes = [(d, v) for d, v in pontos(selic) if d.replace(day=1) == mes]
    dolar_mes = [(d, v) for d, v in pontos(dolar) if d.replace(day=1) == mes]
    assert selic_mes and dolar_mes
    esperado_fim = max((d, v) for d, v in dolar_mes if d.weekday() < 5)[1]
    esperado_media = sum(v for _, v in dolar_mes) / len(dolar_mes)

    _, selic_gold, fim_gold, media_gold, _, _ = linha(conn_teste, mes)
    assert selic_gold == max(selic_mes)[1]
    assert fim_gold == esperado_fim
    assert media_gold == pytest.approx(esperado_media)

    # IPCA: valores já conferidos na silver (test_silver_fatos)
    assert linha(conn_teste, date(2026, 1, 1))[4] == Decimal("0.33")
    assert linha(conn_teste, date(2020, 12, 1))[5] == Decimal("4.52")
    # histórico de 2020 até hoje, sem buracos
    primeiro = linhas(conn_teste)[0][0]
    assert primeiro == date(2020, 1, 1)
    n = (mes_corrente().year - 2020) * 12 + mes_corrente().month
    assert len(linhas(conn_teste)) == n
    # última Selic do JSON = Selic do mês mais recente com dados
    ultimo_mes = max(d for d, _ in pontos(selic)).replace(day=1)
    assert linha(conn_teste, ultimo_mes)[1] == pontos(selic)[-1][1]
