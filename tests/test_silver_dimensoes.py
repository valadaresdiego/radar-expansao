"""Testes da carga das dimensões da silver: calendário, região, UF e município (issue #13).

Rodam contra TEST_DB_URL (nunca produção), dentro de uma transação desfeita no fim.
A fixture ``ibge_localidades_br`` é um recorte real da API (54 municípios de AC, RR, AP e DF,
regiões Norte e Centro-Oeste); 5 regiões, 27 UFs e 5.571 municípios só existem na carga real.
"""

import copy
import datetime as dt
import json

import pytest
from psycopg.types.json import Jsonb

from src.ingestao import ibge
from src.ingestao.http import calcular_hash
from src.transformacao import runner
from tests.apoio import DATA_REFERENCIA, ler_fixture

pytestmark = pytest.mark.integracao

PASTA = "10_silver"
DIMENSOES_GEOGRAFICAS = ("dim_regiao", "dim_uf", "dim_municipio")
TABELAS = ("dim_calendario", *DIMENSOES_GEOGRAFICAS)


def nova_execucao(conn):
    return conn.execute(
        "INSERT INTO ops.execucao (gatilho, escopo, modo) VALUES ('manual', 'ibge', 'full')"
        " RETURNING execucao_id"
    ).fetchone()[0]


def gravar_localidades(conn, payload) -> None:
    """Grava ``payload`` como uma resposta do IBGE Localidades na bronze."""
    execucao_id = nova_execucao(conn)
    texto = json.dumps(payload, ensure_ascii=False)
    conn.execute(
        "INSERT INTO bronze.ibge_localidades"
        " (execucao_id, fonte, endpoint, parametros, url, http_status, payload, payload_hash)"
        " VALUES (%s, 'IBGE', %s, %s, %s, 200, %s, %s)",
        (
            execucao_id,
            ibge.ENDPOINT_LOCALIDADES,
            Jsonb(ibge.PARAMETROS_LOCALIDADES),
            ibge.IBGE_URL_BASE + ibge.ENDPOINT_LOCALIDADES + "?view=nivelado",
            Jsonb(payload),
            calcular_hash(texto.encode()),
        ),
    )


def executar(conn, execucao_id=None):
    params = {"data_referencia": DATA_REFERENCIA}  # sem ela o calendário segue o relógio (issue #114)
    if execucao_id:
        params["execucao_id"] = execucao_id
    return runner.executar_pasta(conn, PASTA, params)


def etapas(conn, execucao_id) -> dict[str, tuple[int, int]]:
    """Etapas das dimensões nesta execução (os fatos da mesma pasta têm testes próprios)."""
    linhas = conn.execute(
        "SELECT tabela, linhas_inseridas, linhas_atualizadas FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND camada = 'silver' AND status = 'sucesso'"
        " AND tabela = ANY(%s)",
        (execucao_id, list(TABELAS)),
    ).fetchall()
    return {tabela: (inseridas, atualizadas) for tabela, inseridas, atualizadas in linhas}


def contar(conn, tabela: str) -> int:
    return conn.execute(f"SELECT count(*) FROM silver.{tabela}").fetchone()[0]


@pytest.fixture
def localidades(carregar_fixture):
    return carregar_fixture("ibge_localidades_br")


def montar_carregado(conn):
    """Fixture na bronze e 10_silver/ executada uma vez; devolve o ``execucao_id``."""
    gravar_localidades(conn, ler_fixture("ibge_localidades_br"))
    execucao_id = nova_execucao(conn)
    executar(conn, execucao_id)
    return execucao_id


CENARIOS = {"carregado": montar_carregado}


@pytest.fixture
def conn_teste(pilha_de_cenarios, request):
    """Uma conexão para o módulo: os cenários que o teste pede, mais um savepoint só dele."""
    with pilha_de_cenarios.isolar(CENARIOS, request.fixturenames) as conn:
        yield conn


@pytest.fixture
def carregado(conn_teste, pilha_de_cenarios):
    return pilha_de_cenarios.valor("carregado")


def test_arquivos_da_pasta_em_ordem():
    nomes = [p.name for p in runner.listar_arquivos(PASTA)]
    assert nomes[:4] == [
        "01_dim_calendario.sql",
        "02_dim_regiao.sql",
        "03_dim_uf.sql",
        "04_dim_municipio.sql",
    ]


def test_contagens_iguais_aos_distintos_da_resposta(conn_teste, localidades, carregado):
    assert contar(conn_teste, "dim_municipio") == len(localidades) == 54
    assert contar(conn_teste, "dim_uf") == len({m["UF-id"] for m in localidades}) == 4
    assert contar(conn_teste, "dim_regiao") == len({m["regiao-id"] for m in localidades}) == 2


def test_valores_copiados_da_resposta(conn_teste, carregado):
    assert conn_teste.execute(
        "SELECT nome, uf_id, mesorregiao_id FROM silver.dim_municipio WHERE municipio_id = '1200013'"
    ).fetchone() == ("Acrelândia", 12, 1202)
    assert conn_teste.execute(
        "SELECT sigla, nome, regiao_id FROM silver.dim_uf WHERE uf_id = 53"
    ).fetchone() == ("DF", "Distrito Federal", 5)
    assert conn_teste.execute("SELECT * FROM silver.dim_regiao ORDER BY regiao_id").fetchall() == [
        (1, "N", "Norte"),
        (5, "CO", "Centro-Oeste"),
    ]


def test_codigos_coerentes(conn_teste, carregado):
    incoerentes = conn_teste.execute(
        "SELECT count(*) FROM silver.dim_municipio mu JOIN silver.dim_uf u USING (uf_id)"
        " WHERE length(mu.municipio_id) <> 7"
        "    OR left(mu.municipio_id, 2)::smallint <> mu.uf_id"
        "    OR left(mu.municipio_id, 1)::smallint <> u.regiao_id"
    ).fetchone()[0]
    assert incoerentes == 0


def test_primeira_execucao_registra_etapas(conn_teste, carregado):
    registradas = etapas(conn_teste, carregado)
    assert set(registradas) == set(TABELAS)
    assert registradas["dim_regiao"] == (2, 0)
    assert registradas["dim_uf"] == (4, 0)
    assert registradas["dim_municipio"] == (54, 0)
    assert registradas["dim_calendario"] == (contar(conn_teste, "dim_calendario"), 0)


def test_segunda_execucao_nao_altera_nada(conn_teste, carregado):
    def versoes():
        return {
            tabela: conn_teste.execute(f"SELECT array_agg(ctid::text ORDER BY ctid) FROM silver.{tabela}").fetchone()[0]
            for tabela in TABELAS
        }

    antes = versoes()
    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert etapas(conn_teste, segunda) == {tabela: (0, 0) for tabela in TABELAS}
    assert versoes() == antes  # nenhuma linha foi reescrita


def test_usa_so_a_resposta_mais_recente(conn_teste, localidades, carregado):
    revisada = copy.deepcopy(localidades)
    revisada[0]["municipio-nome"] = "Acrelândia (revisado)"
    gravar_localidades(conn_teste, revisada)  # mesmo coletado_em na transação: desempata pelo id

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)

    assert etapas(conn_teste, segunda)["dim_municipio"] == (0, 1)
    assert etapas(conn_teste, segunda)["dim_uf"] == (0, 0)
    assert conn_teste.execute(
        "SELECT nome FROM silver.dim_municipio WHERE municipio_id = '1200013'"
    ).fetchone()[0] == "Acrelândia (revisado)"


def test_municipio_que_some_da_api_nao_e_apagado(conn_teste, localidades, carregado):
    gravar_localidades(conn_teste, localidades[1:])
    executar(conn_teste, nova_execucao(conn_teste))
    assert contar(conn_teste, "dim_municipio") == 54


def test_codigo_curto_vira_sete_digitos_com_zeros(conn_teste, localidades):
    municipio = dict(localidades[0], **{"municipio-id": 12345})
    gravar_localidades(conn_teste, [municipio])
    executar(conn_teste)
    assert conn_teste.execute("SELECT municipio_id FROM silver.dim_municipio").fetchone()[0] == "0012345"


def test_calendario_cobre_2001_ate_fim_do_ano_seguinte(conn_teste, carregado):
    inicio, fim, dias = conn_teste.execute(
        "SELECT min(data), max(data), count(*) FROM silver.dim_calendario"
    ).fetchone()
    assert inicio == dt.date(2001, 1, 1)
    assert fim == dt.date(DATA_REFERENCIA.year + 1, 12, 31)
    assert dias == (fim - inicio).days + 1  # sem buracos


@pytest.mark.parametrize(
    "data, esperado",
    [
        # (ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util); 1/1/2001 é feriado
        (dt.date(2024, 2, 29), (2024, 1, 2, "fevereiro", dt.date(2024, 2, 1), 4, True)),
        (dt.date(2026, 3, 7), (2026, 1, 3, "março", dt.date(2026, 3, 1), 6, False)),
        (dt.date(2026, 12, 6), (2026, 4, 12, "dezembro", dt.date(2026, 12, 1), 7, False)),
        (dt.date(2001, 1, 1), (2001, 1, 1, "janeiro", dt.date(2001, 1, 1), 1, False)),
    ],
)
def test_colunas_do_calendario(conn_teste, carregado, data, esperado):
    linha = conn_teste.execute(
        "SELECT ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util"
        " FROM silver.dim_calendario WHERE data = %s",
        (data,),
    ).fetchone()
    assert linha == esperado


# Feriados nacionais de 2026 (Páscoa em 5/4) e de 2024 (Páscoa em 31/3); (data, nome do feriado).
FERIADOS_2026 = [
    (dt.date(2026, 1, 1), "Confraternização Universal"),
    (dt.date(2026, 2, 16), "Carnaval (segunda-feira)"),
    (dt.date(2026, 2, 17), "Carnaval (terça-feira)"),
    (dt.date(2026, 4, 3), "Sexta-feira Santa"),
    (dt.date(2026, 4, 21), "Tiradentes"),
    (dt.date(2026, 5, 1), "Dia do Trabalho"),
    (dt.date(2026, 6, 4), "Corpus Christi"),
    (dt.date(2026, 9, 7), "Independência do Brasil"),
    (dt.date(2026, 10, 12), "Nossa Senhora Aparecida"),
    (dt.date(2026, 11, 2), "Finados"),
    (dt.date(2026, 11, 15), "Proclamação da República"),  # domingo: registrado mesmo assim
    (dt.date(2026, 11, 20), "Consciência Negra"),
    (dt.date(2026, 12, 25), "Natal"),
]


def test_feriados_nacionais_de_2026(conn_teste, carregado):
    linhas = conn_teste.execute(
        "SELECT data, feriado FROM silver.dim_calendario"
        " WHERE ano = 2026 AND feriado IS NOT NULL ORDER BY data"
    ).fetchall()
    assert linhas == FERIADOS_2026
    nao_uteis = conn_teste.execute(
        "SELECT count(*) FROM silver.dim_calendario WHERE data = ANY(%s) AND dia_util",
        ([d for d, _ in FERIADOS_2026],),
    ).fetchone()[0]
    assert nao_uteis == 0


@pytest.mark.parametrize(
    "data, dia_util",
    [
        (dt.date(2026, 12, 25), False),  # Natal
        (dt.date(2027, 1, 1), False),  # 1º de janeiro
        (dt.date(2024, 2, 12), False),  # Carnaval 2024 (Páscoa em 31/3)
        (dt.date(2024, 2, 13), False),
        (dt.date(2024, 3, 29), False),  # Sexta-feira Santa 2024
        (dt.date(2024, 5, 30), False),  # Corpus Christi 2024
        (dt.date(2023, 11, 20), True),  # Consciência Negra: ainda não era feriado nacional
        (dt.date(2024, 11, 20), False),  # ... a partir de 2024 é
        (dt.date(2026, 2, 18), True),  # quarta-feira de cinzas: dia útil
        (dt.date(2026, 12, 24), True),  # véspera de Natal não é feriado
    ],
)
def test_dia_util_respeita_feriados(conn_teste, carregado, data, dia_util):
    assert conn_teste.execute(
        "SELECT dia_util FROM silver.dim_calendario WHERE data = %s", (data,)
    ).fetchone()[0] is dia_util


def test_pascoa_calculada_para_anos_conhecidos(conn_teste, carregado):
    # Sexta-feira Santa = Páscoa - 2: Páscoas de 2001 (15/4), 2008 (23/3), 2019 (21/4), 2025 (20/4).
    sextas = [
        d for (d,) in conn_teste.execute(
            "SELECT data FROM silver.dim_calendario"
            " WHERE feriado = 'Sexta-feira Santa' AND ano IN (2001, 2008, 2019, 2025) ORDER BY data"
        )
    ]
    assert sextas == [dt.date(2001, 4, 13), dt.date(2008, 3, 21), dt.date(2019, 4, 19), dt.date(2025, 4, 18)]


def test_calendario_antigo_sem_feriados_e_atualizado_sem_ruido(conn_teste, carregado):
    # Simula o calendário de produção anterior à regra: dia_util só por dia da semana, sem feriado.
    conn_teste.execute(
        "UPDATE silver.dim_calendario SET feriado = NULL, dia_util = dia_semana < 6"
    )
    esperadas = conn_teste.execute(
        "SELECT count(*) FROM silver.dim_calendario WHERE data = ANY(%s)",
        ([d for d, _ in FERIADOS_2026],),
    ).fetchone()[0]
    assert esperadas == len(FERIADOS_2026)

    segunda = nova_execucao(conn_teste)
    executar(conn_teste, segunda)
    inseridas, atualizadas = etapas(conn_teste, segunda)["dim_calendario"]
    total_feriados = conn_teste.execute(
        "SELECT count(*) FROM silver.dim_calendario WHERE feriado IS NOT NULL"
    ).fetchone()[0]
    assert (inseridas, atualizadas) == (0, total_feriados)
    assert conn_teste.execute(
        "SELECT dia_util FROM silver.dim_calendario WHERE data = DATE '2026-12-25'"
    ).fetchone()[0] is False

    terceira = nova_execucao(conn_teste)
    executar(conn_teste, terceira)
    assert etapas(conn_teste, terceira)["dim_calendario"] == (0, 0)


def test_bronze_vazia_nao_quebra(conn_teste):
    if conn_teste.execute("SELECT count(*) FROM bronze.ibge_localidades").fetchone()[0]:
        pytest.skip("bronze.ibge_localidades do banco de teste não está vazia")
    execucao_id = nova_execucao(conn_teste)
    executar(conn_teste, execucao_id)
    for tabela in DIMENSOES_GEOGRAFICAS:
        assert contar(conn_teste, tabela) == 0
    assert etapas(conn_teste, execucao_id)["dim_municipio"] == (0, 0)
    assert contar(conn_teste, "dim_calendario") > 0


def test_sem_execucao_id_nao_grava_etapa(conn_teste, localidades):
    gravar_localidades(conn_teste, localidades)
    total = "SELECT count(*) FROM ops.execucao_etapa WHERE camada = 'silver'"
    antes = conn_teste.execute(total).fetchone()[0]
    executar(conn_teste)
    assert conn_teste.execute(total).fetchone()[0] == antes
    assert contar(conn_teste, "dim_municipio") == 54
