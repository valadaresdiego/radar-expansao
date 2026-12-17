"""Resumo por IA (issue #40, PRD R15, spec.md §11.1): números, entrada, hash, cliente HTTP e pipeline.

Sem rede: ``responses`` + a fixture ``groq_chat_resumo.json``, uma resposta REAL do Groq
(``openai/gpt-oss-120b``, prompt v2, 2026-12-09, sem o ``id``) gerada a partir da entrada sintética
``groq_chat_resumo_entrada.json`` (cidades fictícias). Os testes com banco rodam em ``TEST_DB_URL``,
numa transação desfeita no fim.
"""

import json
from contextlib import contextmanager, nullcontext
from decimal import Decimal

import psycopg
import pytest
import requests
import responses

from src import config, pipeline, resumo_ia
from src.ingestao import http
from src.ingestao.http import ErroColeta
from src.resumo_ia import ErroResumo, Prompt
from src.transformacao import runner
from tests.apoio import conectar_teste, nova_execucao

URL = resumo_ia.API_URL
CHAVE = "chave-falsa-de-teste"
PROMPT = Prompt(versao="7", texto="Prompt de teste.")


def numeros(texto: str) -> list[Decimal | None]:
    return [n.valor for n in resumo_ia.extrair_numeros(texto)]


# --- Extração de números (pt-BR) ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("299.842 habitantes", [Decimal(299842)]),
        ("299842 habitantes", [Decimal(299842)]),
        ("1.234,5 pontos", [Decimal("1234.5")]),
        ("R$ 45.123,50 de PIB per capita", [Decimal("45123.50")]),
        ("crescimento de 12,3% ao ano", [Decimal("12.3")]),
        ("caiu 0,5 p.p. no período", [Decimal("0.5")]),
        ("variação de -0,75 p.p.", [Decimal("0.75")]),  # o sinal é ignorado
        ("o 1º colocado e a 2ª cidade", [Decimal(1), Decimal(2)]),
        ("dados de 2023 e 2026", [Decimal(2023), Decimal(2026)]),
        ("Censo 2022 → 2026", [Decimal(2022), Decimal(2026)]),
        ("de 100 a 500 mil habitantes", [Decimal(100), Decimal(500_000)]),
        ("entre 100 mil e 500 mil", [Decimal(100_000), Decimal(500_000)]),
        ("2,9 milhões de pessoas", [Decimal(2_900_000)]),
        ("em 03/12/2026", [Decimal(3), Decimal(12), Decimal(2026)]),
        ("nota 87,35.", [Decimal("87.35")]),  # o ponto final da frase não é decimal
        ("notas 87, 88 e 89", [Decimal(87), Decimal(88), Decimal(89)]),
        ("sem nenhum número aqui", []),
    ],
)
def test_extrai_numeros_no_formato_ptbr(texto, esperado):
    assert numeros(texto) == esperado


@pytest.mark.parametrize("texto", ["nota 87.5", "1.2345 habitantes", "valor 3.14"])
def test_decimal_com_ponto_e_formato_invalido(texto):
    assert numeros(texto) == [None]  # nunca é aceito, nem se o valor numérico existir nos dados


def test_numero_por_extenso_vale_o_que_representa():
    assert numeros("as cinco cidades e duas regiões") == [Decimal(5), Decimal(2)]
    assert numeros("cem cidades") == [Decimal(100)]
    assert numeros("12 por cento") == [Decimal(12)]  # "por cento" é o símbolo %, não o número 100


@pytest.mark.parametrize("texto", ["metade das cidades", "mil habitantes", "o dobro da média", "dezenas de cidades"])
def test_derivados_e_multiplicador_solto_nunca_sao_aceitos(texto):
    assert numeros(texto) == [None]


def test_um_e_uma_sao_artigos_nao_numeros():
    assert numeros("um parágrafo sobre uma cidade") == []


# --- Validação contra a entrada --------------------------------------------------------------

ENTRADA = {
    "recorte": {"tipo": "uf", "nome": "MG"},
    "municipios_elegiveis": 6,
    "faixa_populacao": {"minima": 100000, "maxima": 500000, "minima_mil": 100, "maxima_mil": 500},
    "pesos_pct": {"populacao": 30.0, "dinamismo": 15.0},
    "referencia": {"ano_populacao": 2026, "ano_pib": 2023, "janela_pop": "Censo 2022 → 2026", "janela_pib": "2020 → 2023"},
    "ranking": [
        {
            "posicao": 1,
            "nome": "Sete Lagoas",
            "nota_final": 87.346,
            "contribuicoes": {"populacao": 26.1},
            "indicadores": {"populacao": 299842, "pib_per_capita_reais": 45123.456, "cresc_real_pib_pc_pct": -0.75, "x": None},
        }
    ],
    "termometro": {"veredito": "Expandir agora", "favoraveis": 2, "desfavoraveis": 0, "total_sinais": 3, "sinais": []},
}


@pytest.mark.parametrize(
    "texto",
    [
        "Sete Lagoas é a 1ª com nota 87,3 e 299.842 habitantes.",
        "Nota final de 87 (arredondada) e de 87,35 (duas casas); exata 87,346.",
        "O PIB per capita é de R$ 45.123 (ou R$ 45.123,5 e R$ 45.123,46).",
        "O PIB per capita real caiu 0,75% e o peso é de 30% (15,0%).",
        "Dados de 2026 e de 2023, com o Censo de 2022 e a janela 2020 → 2023.",
        "Cidades de 100 a 500 mil habitantes, ou de 100 mil a 500 mil, ou 100.000 a 500.000.",
        "Há 6 cidades elegíveis, 2 sinais favoráveis e 0 desfavoráveis de 3.",
        "Duas cidades favoráveis e três sinais.",  # por extenso vale o número que representa (2 e 3 existem)
    ],
)
def test_texto_com_numeros_da_entrada_e_aprovado(texto):
    assert resumo_ia.validar_numeros(texto, ENTRADA) == []


@pytest.mark.parametrize(
    ("texto", "estranhos"),
    [
        ("Nota 87,4.", ["87,4"]),  # 87,346 arredonda a 87,3 e a 87,35, nunca a 87,4
        ("Cerca de 300 mil habitantes.", ["300 mil"]),  # arredondar a milhares não vale
        ("Nota 999 e nota 999.", ["999"]),  # sem repetição
        ("A soma de 87,3 e 26,1 dá 113,4.", ["113,4"]),  # nada de conta
        ("Nota 87.3.", ["87.3"]),  # ponto decimal
        ("Em 2027 a cidade cresce.", ["2027"]),
        ("Metade das cidades, mil habitantes.", ["Metade", "mil"]),
        ("Quatro cidades.", ["Quatro"]),  # 4 não existe na entrada
    ],
)
def test_texto_com_numero_fora_da_entrada_e_reprovado(texto, estranhos):
    assert resumo_ia.validar_numeros(texto, ENTRADA) == estranhos


def test_nome_com_numero_por_extenso_na_entrada_nao_reprova():
    assert resumo_ia.validar_numeros("Em sete lagoas, a nota é 87,3.", ENTRADA) == []  # "Sete Lagoas" (7)
    assert resumo_ia.validar_numeros("Sete cidades.", ENTRADA) == ["Sete"]  # fora do nome, 7 não existe


def test_numeros_de_texto_da_entrada_e_data_iso_valem():
    entrada = {"data": "2026-12-03", "rotulo": "Caiu 0,75 p.p. em 12 meses"}
    assert resumo_ia.validar_numeros("Em 03/12/2026 caiu 0,75 p.p. em 12 meses.", entrada) == []
    assert resumo_ia.validar_numeros("Em 04/12/2026.", entrada) == ["04/12/2026"]  # o dia 4 não existe


def test_booleano_e_nulo_na_entrada_nao_viram_numero_permitido():
    entrada = {"a": True, "b": False, "c": None}
    assert resumo_ia.validar_numeros("São 1 e 0 cidades.", entrada) == ["1", "0"]


# --- Hash e prompt --------------------------------------------------------------------------


def test_hash_e_estavel_e_ignora_a_ordem_das_chaves():
    embaralhada = dict(reversed(list(ENTRADA.items())))
    assert resumo_ia.calcular_entrada_hash(ENTRADA, "1", "m") == resumo_ia.calcular_entrada_hash(embaralhada, "1", "m")
    assert len(resumo_ia.calcular_entrada_hash(ENTRADA, "1", "m")) == 64


def test_hash_muda_com_entrada_versao_do_prompt_e_modelo():
    base = resumo_ia.calcular_entrada_hash(ENTRADA, "1", "m")
    outra = json.loads(json.dumps(ENTRADA))
    outra["ranking"][0]["nota_final"] = 87.35
    assert resumo_ia.calcular_entrada_hash(outra, "1", "m") != base
    assert resumo_ia.calcular_entrada_hash(ENTRADA, "2", "m") != base
    assert resumo_ia.calcular_entrada_hash(ENTRADA, "1", "outro-modelo") != base


def test_prompt_versionado_no_repositorio():
    prompt = resumo_ia.carregar_prompt()
    assert prompt.versao == "2"
    assert "UM parágrafo" in prompt.texto and not prompt.texto.startswith("---")
    assert resumo_ia.ARQUIVO_PROMPT.parent.name == "prompts"


def test_prompt_sem_cabecalho_de_versao_e_erro(tmp_path):
    arquivo = tmp_path / "p.md"
    arquivo.write_text("só texto, sem versão", encoding="utf-8")
    with pytest.raises(ErroResumo, match="versao"):
        resumo_ia.carregar_prompt(arquivo)


# --- Cliente HTTP --------------------------------------------------------------------------


@pytest.fixture
def sessao():
    return http.criar_sessao_api(backoff_fator=0, repetir_429=False)


def resposta_api(texto: str, **extra) -> dict:
    return {
        "object": "chat.completion", "model": "openai/gpt-oss-120b",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": texto}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    } | extra  # fmt: skip


def erro_groq(mensagem: str = "Rate limit reached") -> dict:
    return {"error": {"message": mensagem, "type": "tokens", "code": "rate_limit_exceeded"}}


LIMITE_POR_MINUTO = "Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000"
LIMITE_POR_DIA = "Rate limit reached for model `openai/gpt-oss-120b` on tokens per day (TPD): Limit 200000"


class Relogio:
    """Relógio e ``dormir`` falsos: ``dormir`` só avança o relógio (nenhum sleep real) e anota a espera."""

    def __init__(self, passo_por_chamada: float = 0.0):
        self.agora = 1000.0
        self.esperas: list[float] = []

    def __call__(self) -> float:
        return self.agora

    def dormir(self, segundos: float) -> None:
        self.esperas.append(segundos)
        self.agora += segundos


def test_corpo_da_requisicao_segue_a_api_do_groq():
    corpo = resumo_ia.montar_corpo(ENTRADA, PROMPT, "openai/gpt-oss-120b")
    assert corpo["model"] == "openai/gpt-oss-120b"
    assert corpo["max_completion_tokens"] == resumo_ia.MAX_COMPLETION_TOKENS
    assert corpo["reasoning_effort"] == "low" and corpo["include_reasoning"] is False
    assert "reasoning_format" not in corpo  # os gpt-oss não suportam (e é exclusivo de include_reasoning)
    assert not {"max_tokens", "system", "output_config", "temperature"} & set(corpo)
    assert [m["role"] for m in corpo["messages"]] == ["system", "user"]
    assert corpo["messages"][0]["content"] == "Prompt de teste."
    assert json.loads(corpo["messages"][1]["content"].split("\n", 1)[1]) == ENTRADA
    com_correcao = resumo_ia.montar_corpo(ENTRADA, PROMPT, "m", anterior=("texto ruim", ["999"]))
    assert [m["role"] for m in com_correcao["messages"]] == ["system", "user", "assistant", "user"]
    assert "999" in com_correcao["messages"][3]["content"]


@responses.activate
def test_solicitar_resumo_com_a_resposta_da_fixture(sessao, carregar_fixture):
    fixture = carregar_fixture("groq_chat_resumo")
    responses.add(responses.POST, URL, json=fixture)
    texto = resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "openai/gpt-oss-120b", CHAVE, sessao=sessao)
    assert texto == fixture["choices"][0]["message"]["content"]
    pedido = responses.calls[0].request
    assert pedido.headers["Authorization"] == f"Bearer {CHAVE}" and "x-api-key" not in pedido.headers
    assert json.loads(pedido.body)["model"] == "openai/gpt-oss-120b"
    # O texto real do modelo passa na validação contra a entrada que o gerou.
    entrada_real = carregar_fixture("groq_chat_resumo_entrada")
    assert resumo_ia.validar_numeros(texto, entrada_real) == []
    # E um número trocado no mesmo texto reprova.
    assert "299.843" in resumo_ia.validar_numeros(texto.replace("299.842", "299.843"), entrada_real)


def test_usa_so_o_paragrafo_final_quando_o_raciocinio_vem_no_conteudo():
    bruto = "<think>\nVou citar 999 cidades e 12,3% de nada.\n</think>\n\nParágrafo final com nota 91,2.\n"
    assert resumo_ia.extrair_texto(resposta_api(bruto)) == "Parágrafo final com nota 91,2."
    com_campo = resposta_api("Só o parágrafo.")
    com_campo["choices"][0]["message"]["reasoning"] = "raciocínio em campo próprio, ignorado"
    assert resumo_ia.extrair_texto(com_campo) == "Só o parágrafo."


@responses.activate
def test_429_por_minuto_espera_o_retry_after_e_repete(sessao):
    responses.add(
        responses.POST, URL, status=429, json=erro_groq(LIMITE_POR_MINUTO), headers={"Retry-After": "7"}
    )
    responses.add(responses.POST, URL, status=429, json=erro_groq(LIMITE_POR_MINUTO), headers={"Retry-After": "3"})
    responses.add(responses.POST, URL, json=resposta_api("ok"))
    relogio = Relogio()
    texto = resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao, dormir=relogio.dormir)
    assert texto == "ok" and len(responses.calls) == 3
    assert relogio.esperas == [7.0, 3.0]  # o Retry-After do Groq, não um backoff fixo


@responses.activate
def test_429_sem_retry_after_usa_a_espera_padrao_e_desiste_depois_das_tentativas(sessao):
    responses.add(responses.POST, URL, status=429, json=erro_groq(LIMITE_POR_MINUTO))
    relogio = Relogio()
    with pytest.raises(ErroColeta) as erro:
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao, dormir=relogio.dormir)
    assert erro.value.status == 429 and len(responses.calls) == resumo_ia.TENTATIVAS_429
    assert relogio.esperas == [resumo_ia.ESPERA_429_PADRAO] * (resumo_ia.TENTATIVAS_429 - 1)


@responses.activate
def test_retry_after_enorme_nao_e_limite_por_minuto_e_nao_dorme(sessao):
    responses.add(responses.POST, URL, status=429, json=erro_groq(LIMITE_POR_MINUTO), headers={"Retry-After": "3600"})
    relogio = Relogio()
    with pytest.raises(ErroColeta):
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao, dormir=relogio.dormir)
    assert relogio.esperas == [] and len(responses.calls) == 1


@responses.activate
def test_429_de_cota_diaria_levanta_sem_esperar(sessao):
    responses.add(responses.POST, URL, status=429, json=erro_groq(LIMITE_POR_DIA), headers={"Retry-After": "60"})
    relogio = Relogio()
    with pytest.raises(resumo_ia.ErroCotaDiaria):
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao, dormir=relogio.dormir)
    assert relogio.esperas == [] and len(responses.calls) == 1


@responses.activate
def test_espera_do_429_que_passa_do_prazo_levanta_tempo_esgotado(sessao):
    responses.add(responses.POST, URL, status=429, json=erro_groq(LIMITE_POR_MINUTO), headers={"Retry-After": "30"})
    relogio = Relogio()
    with pytest.raises(resumo_ia.ErroTempoEsgotado):
        resumo_ia.solicitar_resumo(
            ENTRADA, PROMPT, "m", CHAVE, sessao=sessao, dormir=relogio.dormir, relogio=relogio, prazo=relogio() + 10
        )
    assert relogio.esperas == []


@responses.activate
def test_5xx_e_529_sao_repetidos_ate_dar_certo(sessao):
    responses.add(responses.POST, URL, status=503, json=erro_groq("indisponível"))
    responses.add(responses.POST, URL, status=529, json=erro_groq("sobrecarga"))
    responses.add(responses.POST, URL, json=resposta_api("ok"))
    assert resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao) == "ok"
    assert len(responses.calls) == 3


@responses.activate
def test_5xx_persistente_vira_erro_sem_vazar_a_chave(sessao, caplog):
    responses.add(responses.POST, URL, status=500, json=erro_groq("falha interna"))
    with caplog.at_level("DEBUG"), pytest.raises(ErroColeta) as erro:
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao)
    assert erro.value.status == 500 and len(responses.calls) == 1 + http.TENTATIVAS
    assert CHAVE not in str(erro.value) and CHAVE not in erro.value.mensagem and CHAVE not in caplog.text


@responses.activate
def test_401_nao_e_repetido_e_nao_vaza_a_chave(sessao, caplog):
    responses.add(responses.POST, URL, status=401, json=erro_groq("Invalid API Key"))
    with caplog.at_level("DEBUG"), pytest.raises(ErroColeta) as erro:
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao)
    assert erro.value.status == 401 and len(responses.calls) == 1
    assert CHAVE not in str(erro.value) and CHAVE not in caplog.text


@responses.activate
def test_timeout_vira_erro_de_coleta(sessao):
    responses.add(responses.POST, URL, body=requests.Timeout("lento"))
    with pytest.raises(ErroColeta) as erro:
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao)
    assert erro.value.status is None and CHAVE not in str(erro.value)


@pytest.mark.parametrize(
    "resposta",
    [
        resposta_api(""),
        resposta_api("   \n"),
        resposta_api("<think>raciocínio sem fim"),
        resposta_api("<think>só raciocínio</think>"),
        resposta_api("x") | {"choices": []},
        resposta_api("x") | {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]},
    ],
)
@responses.activate
def test_resposta_sem_texto_utilizavel_e_erro(sessao, resposta):
    responses.add(responses.POST, URL, json=resposta)
    with pytest.raises(ErroResumo):
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao)


@pytest.mark.parametrize("parada", ["length", "content_filter", "tool_calls", None])
@responses.activate
def test_finish_reason_diferente_de_stop_e_erro(sessao, parada):
    resposta = resposta_api("texto até onde deu")
    resposta["choices"][0]["finish_reason"] = parada
    responses.add(responses.POST, URL, json=resposta)
    with pytest.raises(ErroResumo, match="finish_reason"):
        resumo_ia.solicitar_resumo(ENTRADA, PROMPT, "m", CHAVE, sessao=sessao)


def test_politica_de_retry_do_post():
    retry = http.criar_sessao_api().get_adapter(URL).max_retries
    assert retry.allowed_methods == frozenset({"POST"})
    assert set(retry.status_forcelist) == {429, 500, 502, 503, 504, 529}
    sem_429 = http.criar_sessao_api(repetir_429=False).get_adapter(URL).max_retries
    assert set(sem_429.status_forcelist) == {500, 502, 503, 504, 529}


def test_chave_e_opcional_e_vem_do_ambiente(monkeypatch):
    assert config.ler_groq_api_key() is None
    monkeypatch.setenv("GROQ_API_KEY", "   ")
    assert config.ler_groq_api_key() is None  # vazio conta como ausente
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    assert config.ler_groq_api_key() == CHAVE


# --- Com banco: gold sintética --------------------------------------------------------------

# (id, nome, uf, regiao_sigla, regiao_nome, pop, pib_pc, cagr, dinamismo, suficiente, motivo)
CIDADES = [
    ("3100001", "Sete Lagoas", "MG", "SE", "Sudeste", 300000, 30000, 1.0, 2.0, True, None),
    ("3100002", "Beta", "MG", "SE", "Sudeste", 200000, 20000, 2.0, 1.0, True, None),
    ("3100003", "Gama", "MG", "SE", "Sudeste", 150000, 10000, 0.5, 3.0, True, None),
    ("3100004", "Delta", "MG", "SE", "Sudeste", 140000, 12000, 0.7, 2.5, True, None),
    ("3100005", "Épsilon", "MG", "SE", "Sudeste", 130000, 11000, 0.9, 0.5, True, None),
    ("3100006", "Zeta", "MG", "SE", "Sudeste", 120000, 9000, 0.1, 0.2, True, None),
    ("3500001", "Paulista", "SP", "SE", "Sudeste", 400000, 50000, 1.5, 1.5, True, None),
    ("5300108", "Brasília", "DF", "CO", "Centro-Oeste", 2900000, 90000, 1.0, 1.0, True, None),
]
RECORTES_COM_RANKING = {"BR", "SE", "MG", "SP"}  # CO e DF só têm Brasília, acima da faixa 100–500 mil


@contextmanager
def como_radar_app(conn):
    with conn.transaction():
        conn.execute("SET LOCAL ROLE radar_app")
        yield
        conn.execute("RESET ROLE")


@pytest.fixture
def gold(conn_teste):
    for tabela in ("gold.indicadores_municipio", "gold.ranking_expansao", "gold.termometro_sinal",
                   "gold.termometro_veredito", "gold.resumo_ia", "ops.execucao"):  # fmt: skip
        if conn_teste.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0]:
            pytest.skip(f"{tabela} do banco de teste não está vazia")
    with conn_teste.cursor() as cur:
        cur.executemany(
            "INSERT INTO gold.indicadores_municipio (municipio_id, nome, uf_sigla, regiao_sigla, regiao_nome,"
            " populacao, ano_populacao, pib_per_capita, ano_pib, cagr_pop_pct, cresc_real_pib_pc_pct,"
            " dados_suficientes, motivo_exclusao, janela_pop, janela_pib)"
            " VALUES (%s, %s, %s, %s, %s, %s, 2026, %s, 2023, %s, %s, %s, %s,"
            " 'Censo 2022 → 2026', '2020 → 2023')",
            CIDADES,
        )
    conn_teste.execute(
        """
        INSERT INTO gold.ranking_expansao
        SELECT 'brasil', 'BR', f.* FROM gold.fn_ranking() AS f
        UNION ALL SELECT 'regiao', 'SE', f.* FROM gold.fn_ranking(p_regiao => 'SE') AS f
        UNION ALL SELECT 'uf', u, f.* FROM unnest(ARRAY['MG', 'SP']) AS u, gold.fn_ranking(p_uf => u) AS f
        """
    )
    conn_teste.execute(
        "INSERT INTO gold.termometro_sinal (indicador, data_referencia, valor_atual, variacao, unidade_variacao,"
        " sinal, regra) VALUES ('selic', '2026-12-01', 13.75, -0.75, 'p.p.', 'favoravel', 'r1'),"
        " ('ipca_12m', '2026-10-01', 4.5, 0.1, 'p.p.', 'neutro', 'r2'),"
        " ('dolar', '2026-12-01', 5.5, -2.5, '%', 'neutro', 'r3')"
    )
    conn_teste.execute(
        "INSERT INTO gold.termometro_veredito (data_referencia, favoraveis, desfavoraveis, veredito)"
        " VALUES ('2026-12-01', 1, 0, 'Expandir com cautela')"
    )
    return conn_teste


def inserir_resumo(conn, tipo: str, recorte: str, texto: str, hash_entrada: str = "h", entrada: str = "{}") -> None:
    conn.execute(
        "INSERT INTO gold.resumo_ia (recorte_tipo, recorte, texto, modelo, prompt_versao, entrada_hash, entrada)"
        " VALUES (%s, %s, %s, 'm', '1', %s, %s::jsonb)",
        (tipo, recorte, texto, hash_entrada, entrada),
    )


def pt(valor, casas=1) -> str:
    return f"{valor:,.{casas}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def texto_valido(entrada: dict, corpo: dict) -> str:
    topo = entrada["ranking"][0]
    termometro = entrada["termometro"]
    return (
        f"Em {entrada['recorte']['nome']}, {topo['nome']} lidera com nota final {pt(topo['nota_final'])} e "
        f"{pt(topo['populacao_habitantes'], 0)} habitantes, entre {entrada['municipios_elegiveis']} cidades. "
        f"O termômetro diz {termometro['veredito']}, com {termometro['favoraveis']} sinal favorável de "
        f"{termometro['total_sinais']}."
    )


def simular_api(mock_http, gerar=texto_valido, status=200):
    """Registra o POST da API; ``gerar(entrada, corpo)`` escreve o texto. Devolve a lista de corpos recebidos."""
    recebidos: list[dict] = []

    def callback(request):
        corpo = json.loads(request.body)
        entrada = json.loads(corpo["messages"][1]["content"].split("\n", 1)[1])
        recebidos.append(corpo)
        atual = status(len(recebidos)) if callable(status) else status
        if atual != 200:
            codigo, cabecalhos, mensagem = atual if isinstance(atual, tuple) else (atual, {}, "x")
            return (codigo, cabecalhos, json.dumps(erro_groq(mensagem)))
        return (200, {}, json.dumps(resposta_api(gerar(entrada, corpo))))

    mock_http.add_callback(responses.POST, URL, callback=callback, content_type="application/json")
    return recebidos


def resumos(conn) -> dict:
    return {
        r: (t, h)
        for r, t, h in conn.execute("SELECT recorte, texto, entrada_hash FROM gold.resumo_ia ORDER BY recorte")
    }


def test_entrada_do_recorte_vem_so_da_gold(gold):
    entrada = resumo_ia.montar_entrada(gold, "uf", "MG")
    assert entrada["recorte"] == {"tipo": "uf", "nome": "MG"}
    assert entrada["municipios_elegiveis"] == 6
    assert entrada["faixa_populacao"] == {"minima": 100000, "maxima": 500000, "minima_mil": 100, "maxima_mil": 500}
    assert entrada["referencia"] == {
        "ano_populacao": 2026, "ano_pib": 2023, "janela_pop": "Censo 2022 → 2026", "janela_pib": "2020 → 2023",
    }  # fmt: skip
    assert sum(entrada["pesos_pct"].values()) == 100  # de gold.pesos_ranking
    assert [c["posicao"] for c in entrada["ranking"]] == [1, 2, 3, 4, 5]  # top 5, não 6
    topo = entrada["ranking"][0]
    assert topo["nome"] == "Sete Lagoas"
    assert set(topo) == {
        "posicao", "nome", "uf", "nota_final", "destaque", "notas_por_criterio", "populacao_habitantes",
        "pib_per_capita_reais", "crescimento_populacional_pct_ao_ano", "crescimento_real_pib_per_capita_pct_ao_ano",
    }  # fmt: skip
    # Prompt v2 (issue #99): critérios pelo nome de tela, sem contribuições (o modelo as chamava de "%").
    nomes = set(resumo_ia.NOMES_CRITERIO.values())
    assert set(topo["notas_por_criterio"]) == set(entrada["pesos_pct"]) == nomes
    assert topo["destaque"] in nomes
    assert topo["populacao_habitantes"] == 300000
    # Números já como a tela mostra: nota e percentuais com 1 casa, reais sem centavos.
    for cidade in entrada["ranking"]:
        assert isinstance(cidade["pib_per_capita_reais"], int)
        for valor in [cidade["nota_final"], *cidade["notas_por_criterio"].values(),
                      cidade["crescimento_populacional_pct_ao_ano"], cidade["crescimento_real_pib_per_capita_pct_ao_ano"]]:
            assert valor is None or round(valor, 1) == valor
    termometro = entrada["termometro"]
    assert termometro["veredito"] == "Expandir com cautela" and termometro["total_sinais"] == 3
    assert termometro["sinais"] == [  # só a classificação: valor e variação mudam todo dia útil (dólar)
        {"indicador": "dolar", "sinal": "neutro"},
        {"indicador": "ipca_12m", "sinal": "neutro"},
        {"indicador": "selic", "sinal": "favoravel"},
    ]
    json.dumps(entrada)  # serializável


def test_nomes_dos_criterios_iguais_aos_da_tela():
    from src.app.componentes import CRITERIOS

    assert resumo_ia.NOMES_CRITERIO == {chave: c.nome for chave, c in CRITERIOS.items()}


def test_destaque_segue_a_regra_do_principal_motivo_do_app(gold):
    from src.app.componentes import identificar_criterio_principal

    linhas = gold.execute(
        "SELECT r.*, i.populacao, i.pib_per_capita, i.cagr_pop_pct, i.cresc_real_pib_pc_pct FROM gold.ranking_expansao AS r"
        " JOIN gold.indicadores_municipio AS i USING (municipio_id) WHERE recorte_tipo = 'uf' AND recorte = 'MG'"
        " ORDER BY posicao LIMIT 5"
    )
    colunas = [c.name for c in linhas.description]
    esperados = [resumo_ia.NOMES_CRITERIO[identificar_criterio_principal(dict(zip(colunas, l)))] for l in linhas]
    entrada = resumo_ia.montar_entrada(gold, "uf", "MG")
    assert [c["destaque"] for c in entrada["ranking"]] == esperados
    # Empate fica com o primeiro na ordem dos critérios, como no app.
    empate = {"contrib_populacao": 20, "contrib_pib_pc": 20, "contrib_cresc_pop": 1, "contrib_dinamismo": None}
    assert resumo_ia.identificar_destaque(empate) == "Tamanho de mercado"
    assert resumo_ia.identificar_destaque({}) is None


def test_entrada_com_valores_do_termometro_quando_ligado(gold, monkeypatch):
    monkeypatch.setattr(resumo_ia, "TERMOMETRO_COM_VALORES", True)
    sinais = resumo_ia.montar_entrada(gold, "brasil", "BR")["termometro"]["sinais"]
    selic = next(s for s in sinais if s["indicador"] == "selic")
    assert selic == {
        "indicador": "selic", "sinal": "favoravel", "valor_atual": 13.75, "variacao": -0.75, "unidade_variacao": "p.p.",
    }  # fmt: skip


def test_entrada_de_regiao_usa_o_nome_e_recorte_sem_elegiveis_e_none(gold):
    assert resumo_ia.montar_entrada(gold, "regiao", "SE")["recorte"] == {"tipo": "regiao", "nome": "Sudeste"}
    assert resumo_ia.montar_entrada(gold, "brasil", "BR")["recorte"]["nome"] == "Brasil"
    assert resumo_ia.montar_entrada(gold, "uf", "DF") is None


def test_lista_os_recortes_da_gold(gold):
    assert resumo_ia.listar_recortes(gold) == [
        ("brasil", "BR"), ("regiao", "CO"), ("regiao", "SE"), ("uf", "DF"), ("uf", "MG"), ("uf", "SP"),
    ]  # fmt: skip


def test_gera_grava_e_so_chama_a_ia_quando_o_hash_muda(gold, mock_http, sessao):
    recebidos = simular_api(mock_http)
    primeira = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m1", prompt=PROMPT, sessao=sessao)
    assert (primeira.gerados, primeira.inalterados, primeira.sem_elegiveis) == (4, 0, 2)
    assert not primeira.houve_falha and len(recebidos) == 4
    assert set(resumos(gold)) == RECORTES_COM_RANKING
    linha = gold.execute(
        "SELECT texto, modelo, prompt_versao, entrada FROM gold.resumo_ia WHERE recorte = 'MG'"
    ).fetchone()
    assert linha[0].startswith("Em MG, Sete Lagoas lidera") and linha[1] == "m1" and linha[2] == "7"
    assert linha[3] == resumo_ia.montar_entrada(gold, "uf", "MG")  # exatamente o que a IA recebeu

    segunda = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m1", prompt=PROMPT, sessao=sessao)
    assert (segunda.gerados, segunda.inalterados) == (0, 4) and len(recebidos) == 4  # mesma entrada: sem chamada

    modelo_novo = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m2", prompt=PROMPT, sessao=sessao)
    assert modelo_novo.gerados == 4 and len(recebidos) == 8  # modelo novo: regenera todos

    prompt_novo = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m2", prompt=Prompt("8", "outro"), sessao=sessao)
    assert prompt_novo.gerados == 4 and len(recebidos) == 12  # versão nova do prompt: idem


def test_entrada_nova_chama_a_ia_so_dos_recortes_afetados(gold, mock_http, sessao):
    recebidos = simular_api(mock_http)
    resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    gold.execute("UPDATE gold.ranking_expansao SET score = score - 1 WHERE recorte = 'SP'")
    resultado = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert (resultado.gerados, resultado.inalterados) == (1, 3) and len(recebidos) == 5
    assert '"nome":"SP"' in recebidos[-1]["messages"][1]["content"]


def test_numero_inventado_nao_publica_mantem_o_anterior_e_tenta_de_novo(gold, mock_http, sessao):
    inserir_resumo(gold, "uf", "MG", "Resumo antigo.", "hash-antigo", '{"ranking": []}')
    recebidos = simular_api(mock_http, gerar=lambda e, c: "A nota é 999,9 em " + e["recorte"]["nome"] + ".")
    resultado = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert resultado.gerados == 0 and resultado.houve_falha
    assert set(resultado.falhas_validacao) == {"brasil:BR", "regiao:SE", "uf:MG", "uf:SP"}
    assert resultado.falhas_validacao["uf:MG"] == ["999,9"]
    assert len(recebidos) == 8  # 2 tentativas por recorte
    assert [m["role"] for m in recebidos[1]["messages"]] == ["system", "user", "assistant", "user"]
    assert "999,9" in recebidos[1]["messages"][3]["content"]  # a 2ª tentativa recebe os números reprovados
    assert resumos(gold) == {"MG": ("Resumo antigo.", "hash-antigo")}  # nada publicado; o antigo fica


def test_segunda_tentativa_corrige_e_publica(gold, mock_http, sessao):
    def gerar(entrada, corpo):
        return "Nota 999." if len(corpo["messages"]) == 2 else texto_valido(entrada, corpo)

    recebidos = simular_api(mock_http, gerar=gerar)
    resultado = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert resultado.gerados == 4 and not resultado.houve_falha and len(recebidos) == 8


def test_recorte_sem_elegiveis_nao_tem_resumo_e_apaga_o_antigo(gold, mock_http, sessao):
    inserir_resumo(gold, "uf", "DF", "velho")
    simular_api(mock_http)
    resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert "DF" not in resumos(gold) and "CO" not in resumos(gold)


def test_falha_da_api_nao_levanta_e_para_depois_de_tres_seguidas(gold, mock_http, sessao):
    recebidos = simular_api(mock_http, status=500)
    resultado = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert resultado.gerados == 0 and len(resultado.falhas_api) == 3
    assert "3 falhas seguidas" in resultado.interrompido
    assert len(recebidos) == 3 * (1 + http.TENTATIVAS)  # cada chamada com os retries do http.py
    assert resumos(gold) == {}


def test_chave_recusada_interrompe_logo(gold, mock_http, sessao):
    recebidos = simular_api(mock_http, status=401)
    resultado = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert len(recebidos) == 1 and "chave recusada" in resultado.interrompido
    assert CHAVE not in json.dumps(resultado.falhas_api)


def test_pausa_entre_chamadas_so_conta_chamadas_a_api(gold, mock_http, sessao):
    recebidos = simular_api(mock_http)
    relogio = Relogio()
    kw = {"modelo": "m", "prompt": PROMPT, "sessao": sessao, "dormir": relogio.dormir, "relogio": relogio}
    resumo_ia.gerar_resumos(gold, CHAVE, pausa_segundos=20, **kw)
    assert len(recebidos) == 4 and relogio.esperas == [20, 20, 20]  # 4 chamadas, 3 pausas (nenhuma antes da 1ª)
    relogio.esperas.clear()
    resumo_ia.gerar_resumos(gold, CHAVE, pausa_segundos=20, **kw)
    assert len(recebidos) == 4 and relogio.esperas == []  # hash igual: sem chamada, sem pausa


def test_pausa_tambem_separa_a_segunda_tentativa(gold, mock_http, sessao):
    simular_api(mock_http, gerar=lambda e, c: "Nota 999." if len(c["messages"]) == 2 else texto_valido(e, c))
    relogio = Relogio()
    resumo_ia.gerar_resumos(
        gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao, pausa_segundos=5, dormir=relogio.dormir, relogio=relogio
    )
    assert relogio.esperas == [5] * 7  # 8 chamadas (2 por recorte), 7 pausas


def test_pausa_padrao_vem_da_config(gold, mock_http, sessao, monkeypatch):
    monkeypatch.setattr(config, "GROQ_PAUSA_SEGUNDOS", 9.0)
    simular_api(mock_http)
    relogio = Relogio()
    resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao, dormir=relogio.dormir, relogio=relogio)
    assert relogio.esperas == [9.0, 9.0, 9.0]


def test_teto_de_tempo_para_e_deixa_os_restantes_para_a_proxima_execucao(gold, mock_http, sessao):
    recebidos = simular_api(mock_http)
    relogio = Relogio()
    kw = {"modelo": "m", "prompt": PROMPT, "sessao": sessao, "dormir": relogio.dormir, "relogio": relogio}
    # pausa de 20 s e teto de 50 s: 1ª chamada em t=0, 2ª em t=20, 3ª em t=40; a 4ª (t=60) passa do teto
    primeira = resumo_ia.gerar_resumos(gold, CHAVE, pausa_segundos=20, teto_segundos=50, **kw)
    assert primeira.gerados == 3 and primeira.adiados == 1 and primeira.teto_atingido
    assert not primeira.houve_falha and primeira.interrompido is None  # adiar não é falha
    assert len(recebidos) == 3 and len(resumos(gold)) == 3
    # a próxima execução só chama o que faltou (os 3 gravados têm hash igual)
    segunda = resumo_ia.gerar_resumos(gold, CHAVE, pausa_segundos=20, teto_segundos=50, **kw)
    assert (segunda.gerados, segunda.inalterados, segunda.adiados) == (1, 3, 0) and len(recebidos) == 4
    assert set(resumos(gold)) == RECORTES_COM_RANKING


def test_teto_ja_estourado_nao_chama_ninguem_mas_ainda_conta_os_inalterados(gold, mock_http, sessao):
    relogio = Relogio()  # mock_http sem rota: qualquer chamada quebraria
    resultado = resumo_ia.gerar_resumos(
        gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao, dormir=relogio.dormir, relogio=relogio, teto_segundos=0
    )
    assert (resultado.gerados, resultado.adiados, resultado.sem_elegiveis) == (0, 4, 2)


def test_429_por_minuto_espera_e_o_recorte_e_gerado(gold, mock_http, sessao):
    def status(n):  # n = nº da chamada (1ª = 1): a 2ª bate no limite; a repetição passa
        return (429, {"Retry-After": "12"}, LIMITE_POR_MINUTO) if n == 2 else 200

    recebidos = simular_api(mock_http, status=status)
    relogio = Relogio()
    resultado = resumo_ia.gerar_resumos(
        gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao, pausa_segundos=0, dormir=relogio.dormir, relogio=relogio
    )
    assert resultado.gerados == 4 and not resultado.houve_falha and len(recebidos) == 5
    assert relogio.esperas == [12.0]


def test_429_de_cota_diaria_interrompe_o_restante(gold, mock_http, sessao):
    def status(n):
        return (429, {"Retry-After": "3000"}, LIMITE_POR_DIA) if n >= 2 else 200

    recebidos = simular_api(mock_http, status=status)
    relogio = Relogio()
    resultado = resumo_ia.gerar_resumos(
        gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao, dormir=relogio.dormir, relogio=relogio
    )
    assert resultado.gerados == 1 and len(recebidos) == 2  # a 2ª bateu na cota; as outras nem foram tentadas
    assert "cota diária" in resultado.interrompido and resultado.houve_falha
    assert relogio.esperas == []
    assert len(resumos(gold)) == 1


def test_429_que_nao_passa_conta_como_falha_da_api(gold, mock_http, sessao):
    recebidos = simular_api(mock_http, status=lambda n: (429, {"Retry-After": "1"}, LIMITE_POR_MINUTO))
    relogio = Relogio()
    resultado = resumo_ia.gerar_resumos(
        gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao, dormir=relogio.dormir, relogio=relogio
    )
    assert resultado.gerados == 0 and len(resultado.falhas_api) == 3 and "3 falhas seguidas" in resultado.interrompido
    assert len(recebidos) == 3 * resumo_ia.TENTATIVAS_429


def test_chave_nao_vaza_para_o_resultado_nem_para_o_log(gold, mock_http, sessao, caplog):
    simular_api(mock_http, status=401)
    with caplog.at_level("DEBUG"):
        resultado = resumo_ia.gerar_resumos(gold, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert CHAVE not in caplog.text and CHAVE not in json.dumps(resultado.falhas_api) and CHAVE not in str(resultado)


def checagens(conn, execucao_id) -> list:
    return conn.execute(
        "SELECT camada, checagem, bloqueante, passou, detalhe FROM ops.checagem_qualidade WHERE execucao_id = %s",
        (execucao_id,),
    ).fetchall()


def etapas_resumo(conn, execucao_id) -> list:
    return conn.execute(
        "SELECT camada, status, linhas_inseridas, detalhe FROM ops.execucao_etapa"
        " WHERE execucao_id = %s AND tabela = 'resumo_ia'",
        (execucao_id,),
    ).fetchall()


def test_sem_chave_pula_sem_chamar_a_api_nem_registrar(gold, mock_http):
    execucao_id = nova_execucao(gold)
    assert resumo_ia.executar(gold, execucao_id) is None  # mock_http sem rota: qualquer chamada quebraria
    assert resumos(gold) == {} and etapas_resumo(gold, execucao_id) == [] and checagens(gold, execucao_id) == []


def test_executar_registra_etapa_e_checagem_aprovada(gold, mock_http, sessao, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    simular_api(mock_http)
    execucao_id = nova_execucao(gold)
    resumo_ia.executar(gold, execucao_id, sessao=sessao)
    [(camada, status, inseridas, detalhe)] = etapas_resumo(gold, execucao_id)
    assert (camada, status, inseridas) == ("gold", "sucesso", 4)
    assert "4 gerado(s)" in detalhe and "2 sem elegíveis" in detalhe and "prompt v2" in detalhe
    assert checagens(gold, execucao_id) == [("gold", "resumo_ia_numeros", False, True, None)]
    # gerado_em é o instante de cada resumo (clock_timestamp), não o início da transação (#99).
    instantes = [r[0] for r in gold.execute("SELECT gerado_em FROM gold.resumo_ia")]
    assert len(set(instantes)) == len(instantes) == 4
    inicio = gold.execute("SELECT now()").fetchone()[0]
    assert all(i > inicio for i in instantes)
    # 2ª execução, nada mudou: etapa de sucesso sem chamada e sem nova checagem
    segunda = nova_execucao(gold)
    resumo_ia.executar(gold, segunda, sessao=sessao)
    assert etapas_resumo(gold, segunda)[0][2] == 0 and checagens(gold, segunda) == []


def test_executar_registra_o_teto_de_tempo_no_detalhe(gold, mock_http, sessao, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    monkeypatch.setattr(config, "GROQ_TETO_SEGUNDOS", 0)  # mock_http sem rota: nenhuma chamada
    execucao_id = nova_execucao(gold)
    resumo_ia.executar(gold, execucao_id, sessao=sessao)
    [(_, status, inseridas, detalhe)] = etapas_resumo(gold, execucao_id)
    assert (status, inseridas) == ("sucesso", 0)
    assert "teto de tempo atingido: 4 recorte(s) ficam para a próxima execução" in detalhe


def test_numero_reprovado_grava_checagem_nao_bloqueante(gold, mock_http, sessao, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    simular_api(mock_http, gerar=lambda e, c: "Nota 999.")
    execucao_id = nova_execucao(gold)
    resumo_ia.executar(gold, execucao_id, sessao=sessao)
    [(camada, checagem, bloqueante, passou, detalhe)] = checagens(gold, execucao_id)
    assert (camada, checagem, bloqueante, passou) == ("gold", "resumo_ia_numeros", False, False)
    assert "uf:MG: 999" in detalhe
    assert etapas_resumo(gold, execucao_id)[0][1] == "falha"
    assert resumos(gold) == {}


def test_erro_inesperado_nao_derruba_o_passo(gold, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    monkeypatch.setattr(resumo_ia, "gerar_resumos", lambda *a, **k: 1 / 0)
    execucao_id = nova_execucao(gold)
    assert resumo_ia.executar(gold, execucao_id) is None
    [(_, status, _, detalhe)] = etapas_resumo(gold, execucao_id)
    assert status == "falha" and "ZeroDivisionError" in detalhe


def test_erro_de_sql_no_resumo_nao_envenena_a_transacao_de_quem_chama(gold, monkeypatch):
    """Um erro de SQL antes do primeiro recorte é desfeito no savepoint: a falha é registrada e a conexão segue usável."""
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    monkeypatch.setattr(resumo_ia, "listar_recortes", lambda conn: conn.execute("SELECT * FROM tabela_que_nao_existe"))
    execucao_id = nova_execucao(gold)
    assert resumo_ia.executar(gold, execucao_id) is None
    [(_, status, _, detalhe)] = etapas_resumo(gold, execucao_id)
    assert status == "falha" and "UndefinedTable" in detalhe
    assert gold.execute("SELECT 1").fetchone() == (1,)


@pytest.mark.parametrize("onde", ["_gravar", "montar_entrada"])
def test_erro_de_sql_num_recorte_nao_perde_os_outros(gold, mock_http, sessao, monkeypatch, onde):
    """Issue #141: o segundo recorte quebra no banco; o primeiro já está gravado e os outros seguem."""
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    simular_api(mock_http)
    original = getattr(resumo_ia, onde)

    def quebrar_no_segundo(conn, tipo, recorte, *args):
        if recorte == "SE":
            conn.execute("SELECT * FROM tabela_que_nao_existe")
        return original(conn, tipo, recorte, *args)

    monkeypatch.setattr(resumo_ia, onde, quebrar_no_segundo)
    execucao_id = nova_execucao(gold)
    resultado = resumo_ia.executar(gold, execucao_id, sessao=sessao)
    assert resultado.gerados == 3 and list(resultado.falhas_banco) == ["regiao:SE"]
    assert set(resumos(gold)) == RECORTES_COM_RANKING - {"SE"}
    [(_, status, inseridas, detalhe)] = etapas_resumo(gold, execucao_id)
    assert (status, inseridas) == ("falha", 3)
    assert "erro no banco: regiao:SE (UndefinedTable" in detalhe


def test_sem_transacao_aberta_durante_a_chamada_a_api(banco_teste, mock_http, sessao, monkeypatch):
    """Issue #141: a conexão do pipeline (autocommit) está ociosa enquanto o Groq responde; só a gravação
    abre transação. Nada é gravado de verdade: a entrada, a gravação e o registro em ops são falsos."""
    entrada = {"recorte": {"tipo": "uf", "nome": "MG"}, "ranking": []}
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    monkeypatch.setattr(resumo_ia, "listar_recortes", lambda conn: [("brasil", "BR"), ("uf", "MG")])
    monkeypatch.setattr(resumo_ia, "montar_entrada", lambda conn, tipo, recorte: entrada)
    monkeypatch.setattr(resumo_ia, "registrar_resultado", lambda *a: None)
    na_chamada, na_gravacao = [], []
    with conectar_teste(banco_teste) as conn:
        conn.autocommit = True  # como o pipeline abre

        def responder(entrada, corpo):
            na_chamada.append(conn.info.transaction_status.name)
            return "Sem números."

        simular_api(mock_http, gerar=responder)
        monkeypatch.setattr(resumo_ia, "_gravar", lambda conn, *a: na_gravacao.append(conn.info.transaction_status.name))
        resultado = resumo_ia.executar(conn, None, sessao=sessao)
    assert resultado.gerados == 2
    assert na_chamada == ["IDLE", "IDLE"] and na_gravacao == ["INTRANS", "INTRANS"]


def test_conexao_que_cai_interrompe_sem_gastar_chamadas(mock_http, sessao, monkeypatch):
    class ConexaoCaida:
        closed = False

        def transaction(self):
            return nullcontext()

    conn = ConexaoCaida()

    def cair(*args):
        conn.closed = True
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(resumo_ia, "listar_recortes", lambda conn: [("brasil", "BR"), ("uf", "MG"), ("uf", "SP")])
    monkeypatch.setattr(resumo_ia, "montar_entrada", cair)
    resultado = resumo_ia.gerar_resumos(conn, CHAVE, modelo="m", prompt=PROMPT, sessao=sessao)
    assert list(resultado.falhas_banco) == ["brasil:BR"] and "conexão" in resultado.interrompido


def test_pipeline_com_api_fora_nao_muda_o_status_da_execucao(gold, mock_http, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    monkeypatch.setattr(pipeline, "coletar_bcb", lambda *a, **k: 0)
    monkeypatch.setattr(pipeline, "executar_transformacao", lambda *a, **k: False)
    simular_api(mock_http, status=401)
    resultado = pipeline.executar(gold, "bcb", gatilho="manual", pausa=0)
    status = gold.execute("SELECT status FROM ops.execucao WHERE execucao_id = %s", (resultado.execucao_id,)).fetchone()
    assert resultado.status == "sucesso" and status[0] == "sucesso"
    assert etapas_resumo(gold, resultado.execucao_id)[0][1] == "falha"


def test_pipeline_nao_gera_resumo_se_a_gold_nao_foi_reconstruida(gold, mock_http, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", CHAVE)
    monkeypatch.setattr(pipeline, "coletar_bcb", lambda *a, **k: 0)
    monkeypatch.setattr(pipeline, "executar_transformacao", lambda *a, **k: True)  # checagem bloqueante falhou
    resultado = pipeline.executar(gold, "bcb", gatilho="manual", pausa=0)  # sem rota no mock: chamar quebraria
    assert resultado.status == "parcial" and etapas_resumo(gold, resultado.execucao_id) == []


def test_gold_rebuild_nao_trunca_o_resumo(gold):
    inserir_resumo(gold, "uf", "MG", "texto")
    runner.executar_pasta(gold, "20_gold", {"execucao_id": nova_execucao(gold)})
    assert resumos(gold) == {"MG": ("texto", "h")}


def test_radar_app_le_o_resumo_e_nao_escreve(gold):
    inserir_resumo(gold, "uf", "MG", "texto", entrada='{"a": 1}')
    with como_radar_app(gold):
        assert gold.execute("SELECT texto, entrada FROM gold.resumo_ia").fetchone() == ("texto", {"a": 1})
    for comando in (
        "UPDATE gold.resumo_ia SET texto = 'x'",
        "DELETE FROM gold.resumo_ia",
        "INSERT INTO gold.resumo_ia VALUES ('uf', 'SP', 't', 'm', '1', 'h', '{}'::jsonb)",
    ):
        with pytest.raises(psycopg.Error), como_radar_app(gold):
            gold.execute(comando)


def test_ddl_do_resumo_e_idempotente_e_valida_o_tipo_do_recorte(conn_teste):
    arquivo = runner.PASTA_SQL / runner.PASTA_DDL / "14_resumo_ia.sql"
    conn_teste.execute(arquivo.read_text(encoding="utf-8"))
    conn_teste.execute(arquivo.read_text(encoding="utf-8"))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn_teste.execute("INSERT INTO gold.resumo_ia VALUES ('cidade', 'X', 't', 'm', '1', 'h', '{}'::jsonb)")
