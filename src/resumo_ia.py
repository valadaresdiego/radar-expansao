"""Resumo em linguagem natural do ranking, gerado por IA no pipeline (PRD R15; spec.md §11.1).

Roda DEPOIS do COMMIT da gold (``pipeline.executar``), fora da transação dela: uma falha da IA nunca
desfaz a gold. Lê só ``gold`` e grava em ``gold.resumo_ia`` (uma linha por recorte, que a gold não
trunca). A chave da API só existe no pipeline; o app público só lê a tabela.

Fluxo por recorte (Brasil, 5 regiões, 27 UFs, faixa padrão):

1. ``montar_entrada`` junta, da gold, o top 5, o termômetro, os pesos e os anos de referência.
2. ``calcular_entrada_hash`` = sha256(entrada canônica + versão do prompt + modelo). Hash igual ao
   gravado → nenhuma chamada (o cron do BCB roda todo dia útil e quase nunca muda o ranking).
3. ``solicitar_resumo`` chama a API do Groq (compatível com OpenAI) via ``src/ingestao/http.py``.
4. ``validar_numeros``: todo número do texto tem de existir na entrada (regras abaixo). Reprovado,
   uma segunda tentativa avisa o modelo; reprovado de novo, o resumo anterior (se houver) fica.
5. Aprovado → upsert em ``gold.resumo_ia``, numa transação só dele (issue #141).

Validação de números (a regra de verdade; a tela usa o mesmo formato pt-BR):

- Extração: ``1.234,5`` (milhar com ponto, decimal com vírgula), ``12,3%``, ``0,5 p.p.``, anos,
  ordinais (``1º``), datas ``dd/mm/aaaa`` (3 números), e ``N mil``/``N milhões``/``N bilhões``
  multiplicam. Números por extenso até ``cem`` valem o valor que representam; ``mil``/``milhão``
  sozinhos, ``metade``, ``dobro`` e ``triplo`` nunca são aceitos; nomes da entrada que contêm
  essas palavras (Sete Lagoas, Três Rios) são ignorados. Decimal com ponto (``12.5``) é
  formato inválido e sempre reprova. O sinal é ignorado (``-0,75`` e ``0,75`` são o mesmo número).
- Permitidos: todo número da entrada (folhas numéricas), mais cada um arredondado a 0, 1 e 2 casas
  (meio para cima e meio para o par, as casas que a tela usa), mais os números que aparecem dentro
  de textos da entrada (``Censo 2022 → 2026``, datas ISO). Nada além disso: nem soma, nem razão.

Ausente é ``NULL`` e nunca vira zero (AGENTS.md): o JSON leva ``null`` e o prompt manda não citar.
"""

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from pathlib import Path

import psycopg
import requests
from psycopg.rows import dict_row

from src import config, db
from src.ingestao import http
from src.ingestao.http import ErroColeta
from src.transformacao import runner

log = logging.getLogger(__name__)

PASTA_PROMPTS = config.RAIZ_PROJETO / "prompts"
ARQUIVO_PROMPT = PASTA_PROMPTS / "resumo_ranking.md"

API_URL = "https://api.groq.com/openai/v1/chat/completions"
# O raciocínio dos gpt-oss conta em max_completion_tokens; o texto em si tem ~150 tokens.
MAX_COMPLETION_TOKENS = 2048
ESFORCO = "low"  # reasoning_effort (gpt-oss: low/medium/high): parágrafo curto sobre dados já prontos
TOP_N = 5
VERTICAL = "academia"
TENTATIVAS_GERACAO = 2  # a 2ª leva a lista de números reprovados
MAX_FALHAS_API_SEGUIDAS = 3  # chave inválida, API fora do ar: para de insistir nos outros recortes
STATUS_CHAVE_INVALIDA = (401, 403)
# 429 do Groq: limite por minuto (TPM/RPM) passa com espera; cota diária (TPD/RPD) só amanhã.
TENTATIVAS_429 = 4  # tentativas por chamada; cada espera segue o Retry-After
ESPERA_429_PADRAO = 20.0  # s, se o 429 vier sem Retry-After
ESPERA_429_MAXIMA = 120.0  # s: Retry-After maior que isso não é limite por minuto; desiste
MARCAS_COTA_DIARIA = ("per day", "(tpd)", "(rpd)")
# Termômetro com valor e variação muda todo dia útil (o dólar), o que refaria os 33 resumos por dia.
# Só os sinais (favorável/neutro/desfavorável) e o veredito mudam raramente. spec.md §11.1.
TERMOMETRO_COM_VALORES = False

CHECAGEM_NUMEROS = "resumo_ia_numeros"
TABELA_ETAPA = "resumo_ia"


class ErroResumo(Exception):
    """Resposta da API sem um texto utilizável (``finish_reason`` inesperado, conteúdo vazio)."""


class ErroCotaDiaria(ErroResumo):
    """429 por cota diária (tokens ou requisições por dia) esgotada: insistir hoje não adianta."""


class ErroTempoEsgotado(ErroResumo):
    """A espera de um 429 passaria do teto de tempo do passo: o recorte fica para a próxima execução."""


@dataclass(frozen=True)
class Prompt:
    versao: str
    texto: str


@dataclass
class ResultadoResumos:
    gerados: int = 0
    inalterados: int = 0
    sem_elegiveis: int = 0
    adiados: int = 0  # recortes que pedem chamada, mas ficaram para a próxima execução (teto de tempo)
    teto_atingido: bool = False
    falhas_api: dict[str, str] = field(default_factory=dict)  # recorte → mensagem
    falhas_validacao: dict[str, list[str]] = field(default_factory=dict)  # recorte → números reprovados
    falhas_banco: dict[str, str] = field(default_factory=dict)  # recorte → erro de SQL
    validados: int = 0  # recortes que passaram pela validação (aprovados + reprovados)
    interrompido: str | None = None

    @property
    def houve_falha(self) -> bool:
        return bool(self.falhas_api or self.falhas_validacao or self.falhas_banco or self.interrompido)


# --- Prompt -----------------------------------------------------------------------------------

_PADRAO_PROMPT = re.compile(r"\A---\s*\nversao:\s*(\S+)\s*\n---\s*\n(.*)\Z", re.DOTALL)


def carregar_prompt(caminho: Path = ARQUIVO_PROMPT) -> Prompt:
    """Lê ``prompts/resumo_ranking.md``: cabeçalho ``versao: N`` e o texto do prompt de sistema."""
    conteudo = caminho.read_text(encoding="utf-8")
    achado = _PADRAO_PROMPT.match(conteudo)
    if achado is None:
        raise ErroResumo(f"{caminho.name}: faltou o cabeçalho '---\\nversao: N\\n---'")
    return Prompt(versao=achado.group(1), texto=achado.group(2).strip())


# --- Entrada (só gold) ------------------------------------------------------------------------

SQL_RECORTES = """
SELECT DISTINCT regiao_sigla, uf_sigla
FROM gold.indicadores_municipio
WHERE regiao_sigla IS NOT NULL AND uf_sigla IS NOT NULL
"""

SQL_TOP = """
SELECT r.posicao, r.nome, r.uf_sigla, r.score,
       r.pctl_populacao, r.pctl_pib_pc, r.pctl_cresc_pop, r.pctl_dinamismo,
       r.contrib_populacao, r.contrib_pib_pc, r.contrib_cresc_pop, r.contrib_dinamismo,
       i.populacao, i.pib_per_capita, i.cagr_pop_pct, i.cresc_real_pib_pc_pct
FROM gold.ranking_expansao AS r
JOIN gold.indicadores_municipio AS i USING (municipio_id)
WHERE r.recorte_tipo = %(tipo)s AND r.recorte = %(recorte)s
ORDER BY r.posicao
LIMIT %(limite)s
"""

SQL_ELEGIVEIS = "SELECT count(*) AS n FROM gold.ranking_expansao WHERE recorte_tipo = %(tipo)s AND recorte = %(recorte)s"

SQL_REFERENCIA = """
SELECT max(ano_populacao) AS ano_populacao, max(ano_pib) AS ano_pib,
       max(janela_pop) AS janela_pop, max(janela_pib) AS janela_pib
FROM gold.indicadores_municipio
"""

# Mesma leitura da faixa padrão que o app faz (src/app/dados.py): os DEFAULTs de gold.fn_ranking.
SQL_FAIXA_PADRAO = """
SELECT split_part(d, ', ', 3)::int AS pop_min,
       split_part(d, ', ', 4)::int AS pop_max
FROM (SELECT pg_get_expr(proargdefaults, 0) AS d
      FROM pg_proc
      WHERE oid = 'gold.fn_ranking(text, text, int, int, text, jsonb)'::regprocedure) AS f
"""

SQL_PESOS = "SELECT criterio, peso FROM gold.pesos_ranking WHERE vertical = %(vertical)s ORDER BY criterio"
SQL_NOME_REGIAO = "SELECT max(regiao_nome) AS nome FROM gold.indicadores_municipio WHERE regiao_sigla = %(sigla)s"
SQL_SINAIS = "SELECT indicador, sinal, valor_atual, variacao, unidade_variacao FROM gold.termometro_sinal ORDER BY indicador"
SQL_VEREDITO = """
SELECT veredito, favoraveis, desfavoraveis
FROM gold.termometro_veredito
ORDER BY data_referencia DESC
LIMIT 1
"""

# critério em gold.pesos_ranking → colunas de gold.ranking_expansao
COLUNAS_CRITERIO = {
    "populacao": "populacao",
    "pib_per_capita": "pib_pc",
    "crescimento_pop": "cresc_pop",
    "dinamismo": "dinamismo",
}
# Nome de tela de cada critério (o mesmo de src/app/componentes.py::CRITERIOS, conferido em teste). Fica
# aqui, e não importado do app, para o pipeline não depender do Streamlit (issue #81).
NOMES_CRITERIO = {
    "populacao": "Tamanho de mercado",
    "pib_per_capita": "Poder de compra",
    "crescimento_pop": "Crescimento populacional",
    "dinamismo": "Dinamismo econômico",
}
# Casas decimais da tela (spec §8): nota e percentuais com 1 casa, reais sem centavos. A IA recebe os
# números já como a tela mostra; assim ela não copia "19,7499 %" e a validação compara o que se vê.
CASAS_NOTA = 1
CASAS_PERCENTUAL = 1
CASAS_REAIS = 0


def _consultar(conn: psycopg.Connection, sql: str, params: dict | None = None) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _numero(valor, casas: int | None = None):
    """``numeric`` do banco → ``int``/``float`` do JSON (ausente continua ``None``, nunca zero)."""
    if valor is None:
        return None
    if isinstance(valor, int):
        return valor
    decimal = Decimal(valor)
    if casas is not None:
        decimal = decimal.quantize(Decimal(1).scaleb(-casas), rounding=ROUND_HALF_UP)
    return float(decimal)


def _inteiro(valor):
    """``45123.0`` → ``45123`` (reais sem centavos, como a tela); ausente continua ``None``."""
    return None if valor is None else int(valor)


def identificar_destaque(linha: dict) -> str | None:
    """Nome de tela do critério de maior contribuição: a mesma regra do "principal motivo" do app
    (``componentes.identificar_criterio_principal``: empate fica com o primeiro na ordem dos critérios)."""
    melhor, maior = None, None
    for chave, coluna in COLUNAS_CRITERIO.items():
        valor = linha.get(f"contrib_{coluna}")
        if valor is None:
            continue
        if maior is None or valor > maior:
            melhor, maior = chave, valor
    return NOMES_CRITERIO[melhor] if melhor else None


def listar_recortes(conn: psycopg.Connection) -> list[tuple[str, str]]:
    """Brasil, regiões e UFs (``recorte_tipo``, ``recorte``), lidos de ``gold.indicadores_municipio``."""
    linhas = _consultar(conn, SQL_RECORTES)
    regioes = sorted({linha["regiao_sigla"] for linha in linhas})
    ufs = sorted({linha["uf_sigla"] for linha in linhas})
    return [("brasil", "BR"), *[("regiao", r) for r in regioes], *[("uf", u) for u in ufs]]


def _montar_termometro(conn: psycopg.Connection) -> dict | None:
    veredito = _consultar(conn, SQL_VEREDITO)
    if not veredito:
        return None
    sinais = []
    for linha in _consultar(conn, SQL_SINAIS):
        sinal = {"indicador": linha["indicador"], "sinal": linha["sinal"]}
        if TERMOMETRO_COM_VALORES:
            sinal |= {
                "valor_atual": _numero(linha["valor_atual"], 2),
                "variacao": _numero(linha["variacao"], 2),
                "unidade_variacao": linha["unidade_variacao"],
            }
        sinais.append(sinal)
    return {
        "veredito": veredito[0]["veredito"],
        "favoraveis": veredito[0]["favoraveis"],
        "desfavoraveis": veredito[0]["desfavoraveis"],
        "total_sinais": len(sinais),
        "sinais": sinais,
    }


def montar_entrada(conn: psycopg.Connection, recorte_tipo: str, recorte: str) -> dict | None:
    """O JSON que a IA recebe, só com dados da gold. ``None`` se o recorte não tem elegíveis."""
    parametros = {"tipo": recorte_tipo, "recorte": recorte}
    top = _consultar(conn, SQL_TOP, {**parametros, "limite": TOP_N})
    if not top:
        return None
    elegiveis = _consultar(conn, SQL_ELEGIVEIS, parametros)[0]["n"]
    referencia = _consultar(conn, SQL_REFERENCIA)[0]
    faixa = _consultar(conn, SQL_FAIXA_PADRAO)[0]
    if recorte_tipo == "brasil":
        nome = "Brasil"
    elif recorte_tipo == "regiao":
        nome = _consultar(conn, SQL_NOME_REGIAO, {"sigla": recorte})[0]["nome"]
    else:
        nome = recorte  # sigla da UF: a gold não guarda o nome da UF
    pesos = {
        NOMES_CRITERIO[linha["criterio"]]: _numero(Decimal(linha["peso"]) * 100, 2)
        for linha in _consultar(conn, SQL_PESOS, {"vertical": VERTICAL})
        if linha["criterio"] in NOMES_CRITERIO
    }
    ranking = []
    for linha in top:
        ranking.append(
            {
                "posicao": linha["posicao"],
                "nome": linha["nome"],
                "uf": linha["uf_sigla"],
                "nota_final": _numero(linha["score"], CASAS_NOTA),
                "destaque": identificar_destaque(linha),
                "notas_por_criterio": {
                    NOMES_CRITERIO[c]: _numero(linha[f"pctl_{col}"], CASAS_NOTA) for c, col in COLUNAS_CRITERIO.items()
                },
                "populacao_habitantes": linha["populacao"],
                "pib_per_capita_reais": _inteiro(_numero(linha["pib_per_capita"], CASAS_REAIS)),
                "crescimento_populacional_pct_ao_ano": _numero(linha["cagr_pop_pct"], CASAS_PERCENTUAL),
                "crescimento_real_pib_per_capita_pct_ao_ano": _numero(linha["cresc_real_pib_pc_pct"], CASAS_PERCENTUAL),
            }
        )
    return {
        "recorte": {"tipo": recorte_tipo, "nome": nome},
        "municipios_elegiveis": elegiveis,
        "faixa_populacao": {
            "minima": faixa["pop_min"],
            "maxima": faixa["pop_max"],
            "minima_mil": _numero(Decimal(faixa["pop_min"]) / 1000),  # "de 100 a 500 mil habitantes"
            "maxima_mil": _numero(Decimal(faixa["pop_max"]) / 1000),
        },
        "pesos_pct": pesos,
        "referencia": dict(referencia),
        "ranking": ranking,
        "termometro": _montar_termometro(conn),
    }


def serializar_entrada(entrada: dict) -> str:
    """JSON canônico (chaves ordenadas, sem espaços): base do hash e do que vai para ``entrada``."""
    return json.dumps(entrada, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def calcular_entrada_hash(entrada: dict, prompt_versao: str, modelo: str) -> str:
    """sha256(entrada canônica + versão do prompt + modelo). Mudar o texto do prompt exige subir a versão."""
    base = f"{serializar_entrada(entrada)}\n{prompt_versao}\n{modelo}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


# --- Validação de números ---------------------------------------------------------------------

_MULTIPLICADORES = {
    "mil": Decimal(1_000),
    "milhão": Decimal(1_000_000),
    "milhao": Decimal(1_000_000),
    "milhões": Decimal(1_000_000),
    "milhoes": Decimal(1_000_000),
    "bilhão": Decimal(1_000_000_000),
    "bilhao": Decimal(1_000_000_000),
    "bilhões": Decimal(1_000_000_000),
    "bilhoes": Decimal(1_000_000_000),
}

_POR_EXTENSO = {
    "dois": Decimal(2), "duas": Decimal(2), "três": Decimal(3), "tres": Decimal(3), "quatro": Decimal(4),
    "cinco": Decimal(5), "seis": Decimal(6), "sete": Decimal(7), "oito": Decimal(8), "nove": Decimal(9),
    "dez": Decimal(10), "onze": Decimal(11), "doze": Decimal(12), "treze": Decimal(13),
    "quatorze": Decimal(14), "catorze": Decimal(14), "quinze": Decimal(15), "dezesseis": Decimal(16),
    "dezessete": Decimal(17), "dezoito": Decimal(18), "dezenove": Decimal(19), "vinte": Decimal(20),
    "trinta": Decimal(30), "quarenta": Decimal(40), "cinquenta": Decimal(50), "sessenta": Decimal(60),
    "setenta": Decimal(70), "oitenta": Decimal(80), "noventa": Decimal(90), "cem": Decimal(100),
}  # fmt: skip
# Derivados ou multiplicadores soltos: nunca existem como número na entrada.
_NUNCA_ACEITOS = ("metade", "dobro", "triplo", "quádruplo", "milhar", "dezena", "dezenas", "centena", "centenas")

_NUMERO = re.compile(
    r"(?P<data>(?<![\d.,/])\d{1,2}/\d{1,2}/\d{4}(?![\d/]))"
    r"|(?P<milhar>(?<![\d.,])\d{1,3}(?:\.\d{3})+(?:,\d+)?(?!\d))"
    r"|(?P<ponto>(?<![\d.,])\d+\.\d+(?:\.\d+)*)"
    r"|(?P<comum>(?<![\d.,])\d+(?:,\d+)?)"
)
_MULTIPLICADOR_APOS = re.compile(r"\s*(" + "|".join(_MULTIPLICADORES) + r")\b", re.IGNORECASE)
_PALAVRA = re.compile(
    r"\b(" + "|".join([*_POR_EXTENSO, *_MULTIPLICADORES, *_NUNCA_ACEITOS]) + r")\b", re.IGNORECASE
)


@dataclass(frozen=True)
class NumeroNoTexto:
    """Um número achado no texto. ``valor`` é ``None`` quando o formato é inválido ou o número é derivado."""

    trecho: str
    valor: Decimal | None


def _decimal_ptbr(trecho: str) -> Decimal:
    return Decimal(trecho.replace(".", "").replace(",", "."))


def extrair_numeros(texto: str, incluir_palavras: bool = True) -> list[NumeroNoTexto]:
    """Todos os números do texto, em ordem. Regras no docstring do módulo.

    ``incluir_palavras=False`` ignora números por extenso (nomes como "Sete Lagoas" não são dado).
    """
    achados: list[NumeroNoTexto] = []
    consumido: list[tuple[int, int]] = []
    for m in _NUMERO.finditer(texto):
        inicio, fim = m.start(), m.end()
        if m.lastgroup == "data":
            for parte in m.group().split("/"):
                achados.append(NumeroNoTexto(m.group(), Decimal(int(parte))))
        elif m.lastgroup == "ponto":
            achados.append(NumeroNoTexto(m.group(), None))
        else:
            valor = _decimal_ptbr(m.group())
            trecho = m.group()
            mult = _MULTIPLICADOR_APOS.match(texto, fim)
            if mult:
                valor *= _MULTIPLICADORES[mult.group(1).lower()]
                trecho = texto[inicio : mult.end()].strip()
                fim = mult.end()
            achados.append(NumeroNoTexto(trecho, valor))
        consumido.append((inicio, fim))
    for m in _PALAVRA.finditer(texto if incluir_palavras else ""):
        if any(a <= m.start() < b for a, b in consumido):
            continue  # "100 mil": o "mil" já virou multiplicador
        palavra = m.group().lower()
        achados.append(NumeroNoTexto(m.group(), _POR_EXTENSO.get(palavra)))
    return achados


def _variantes(valor: Decimal) -> set[Decimal]:
    absoluto = abs(valor)
    variantes = {absoluto}
    for casas in (0, 1, 2):
        casa = Decimal(1).scaleb(-casas)
        for modo in (ROUND_HALF_UP, ROUND_HALF_EVEN):
            variantes.add(absoluto.quantize(casa, rounding=modo))
    return variantes


def reunir_numeros_permitidos(entrada) -> set[Decimal]:
    """Todo número que o texto pode citar: o da entrada, seus arredondamentos e os de textos da entrada."""
    permitidos: set[Decimal] = set()

    def visitar(no) -> None:
        if isinstance(no, dict):
            for valor in no.values():
                visitar(valor)
        elif isinstance(no, list):
            for valor in no:
                visitar(valor)
        elif isinstance(no, bool) or no is None:
            return
        elif isinstance(no, (int, float, Decimal)):
            permitidos.update(_variantes(Decimal(str(no))))
        elif isinstance(no, str):
            for numero in extrair_numeros(_normalizar_data_iso(no), incluir_palavras=False):
                if numero.valor is not None:
                    permitidos.add(abs(numero.valor))

    visitar(entrada)
    return permitidos


def _normalizar_data_iso(texto: str) -> str:
    """``2026-12-03`` → ``03/12/2026``, para o extrator tratar como data (3 números), sem sinal de menos."""
    return re.sub(r"(\d{4})-(\d{2})-(\d{2})", r"\3/\2/\1", texto)


def _mascarar_nomes(texto: str, entrada) -> str:
    """Tira do texto os nomes da entrada que contêm número por extenso (Sete Lagoas, Três Rios...)."""
    nomes: set[str] = set()

    def visitar(no) -> None:
        if isinstance(no, dict):
            for valor in no.values():
                visitar(valor)
        elif isinstance(no, list):
            for valor in no:
                visitar(valor)
        elif isinstance(no, str) and _PALAVRA.search(no):
            nomes.add(no)

    visitar(entrada)
    for nome in sorted(nomes, key=len, reverse=True):
        texto = re.sub(re.escape(nome), " ", texto, flags=re.IGNORECASE)
    return texto


def validar_numeros(texto: str, entrada: dict) -> list[str]:
    """Números do ``texto`` que NÃO existem na ``entrada`` (vazio = texto aprovado), sem repetição."""
    permitidos = reunir_numeros_permitidos(entrada)
    texto = _mascarar_nomes(texto, entrada)
    estranhos: list[str] = []
    for numero in extrair_numeros(texto):
        if (numero.valor is None or numero.valor not in permitidos) and numero.trecho not in estranhos:
            estranhos.append(numero.trecho)
    return estranhos


# --- Cliente da API do Groq (compatível com OpenAI) ---------------------------------------------


def montar_corpo(entrada: dict, prompt: Prompt, modelo: str, anterior: tuple[str, list[str]] | None = None) -> dict:
    """Corpo do ``POST /openai/v1/chat/completions``. ``anterior`` = (texto reprovado, números estranhos).

    ``reasoning_effort: low`` e ``include_reasoning: false`` (os ``openai/gpt-oss-*`` não aceitam
    ``reasoning_format``; docs: console.groq.com/docs/reasoning): o raciocínio não vem na resposta, só o
    parágrafo. Sem ``temperature``: o padrão do modelo basta e a validação de números pega o resto.
    """
    mensagens = [
        {"role": "system", "content": prompt.texto},
        {"role": "user", "content": "Dados do recorte (JSON):\n" + serializar_entrada(entrada)},
    ]
    if anterior is not None:
        texto, estranhos = anterior
        mensagens += [
            {"role": "assistant", "content": texto},
            {
                "role": "user",
                "content": (
                    "O texto foi descartado porque estes números não existem no JSON (ou estão em formato "
                    f"inválido): {', '.join(estranhos)}. Reescreva o parágrafo usando só números do JSON, "
                    "com algarismos e formato brasileiro, sem calcular nada."
                ),
            },
        ]
    return {
        "model": modelo,
        "messages": mensagens,
        "max_completion_tokens": MAX_COMPLETION_TOKENS,
        "reasoning_effort": ESFORCO,
        "include_reasoning": False,
    }


_RACIOCINIO = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def extrair_texto(resposta: dict) -> str:
    """Texto de ``choices[0].message.content``; ``ErroResumo`` se foi cortado, filtrado ou veio vazio.

    Blocos ``<think>...</think>`` (modelos que devolvem o raciocínio no conteúdo) são descartados: só o
    parágrafo final é usado. ``<think>`` sem fechamento = resposta cortada no meio do raciocínio.
    """
    escolhas = resposta.get("choices") or []
    if not escolhas:
        raise ErroResumo("resposta sem choices")
    escolha = escolhas[0]
    parada = escolha.get("finish_reason")
    if parada != "stop":
        raise ErroResumo(f"finish_reason={parada!r} (esperado 'stop')")
    conteudo = (escolha.get("message") or {}).get("content") or ""
    texto = _RACIOCINIO.sub("", conteudo)
    if "<think>" in texto.lower():
        raise ErroResumo("raciocínio sem fechamento no conteúdo")
    texto = texto.strip()
    if not texto:
        raise ErroResumo("resposta sem texto")
    return texto


def _eh_cota_diaria(mensagem: str) -> bool:
    minuscula = mensagem.lower()
    return any(marca in minuscula for marca in MARCAS_COTA_DIARIA)


def solicitar_resumo(
    entrada: dict,
    prompt: Prompt,
    modelo: str,
    chave: str,
    *,
    sessao: requests.Session | None = None,
    anterior: tuple[str, list[str]] | None = None,
    dormir: Callable[[float], None] | None = None,
    relogio: Callable[[], float] = time.monotonic,
    prazo: float | None = None,
) -> str:
    """Uma chamada ao Groq. 5xx/529: retry do ``http.py``. 429: espera o ``Retry-After`` e repete.

    O 429 é tratado aqui (sessão com ``repetir_429=False``): o limite por minuto (TPM/RPM) passa com a
    espera; a cota diária levanta ``ErroCotaDiaria``; uma espera que passaria do ``prazo`` (instante de
    ``relogio``) levanta ``ErroTempoEsgotado``. Falha → ``ErroColeta``/``ErroResumo``.
    """
    dormir = dormir or time.sleep
    sessao = sessao or http.criar_sessao_api(repetir_429=False)
    corpo = montar_corpo(entrada, prompt, modelo, anterior)
    for tentativa in range(1, TENTATIVAS_429 + 1):
        try:
            resposta = http.postar_json(
                API_URL, corpo, headers={"Authorization": f"Bearer {chave}"}, sessao=sessao
            )
            break
        except ErroColeta as erro:
            if erro.status != 429:
                raise
            if _eh_cota_diaria(erro.mensagem):
                raise ErroCotaDiaria(f"cota diária do Groq esgotada: {erro.mensagem}"[:300]) from erro
            espera = ESPERA_429_PADRAO if erro.retry_after is None else erro.retry_after
            if tentativa == TENTATIVAS_429 or espera > ESPERA_429_MAXIMA:
                raise
            if prazo is not None and relogio() + espera >= prazo:
                raise ErroTempoEsgotado(f"espera de {espera:.0f} s do 429 passa do teto de tempo") from erro
            log.warning("Resumo IA: 429 do Groq, esperando %.0f s (tentativa %s/%s)", espera, tentativa, TENTATIVAS_429)
            dormir(espera)
    uso = resposta.json.get("usage") or {}
    log.info(
        "Resumo IA: %s tokens de entrada, %s de saída em %.1f s",
        uso.get("prompt_tokens"), uso.get("completion_tokens"), resposta.duracao_segundos,
    )  # fmt: skip
    return extrair_texto(resposta.json)


# --- Persistência ----------------------------------------------------------------------------

SQL_HASH_ATUAL = "SELECT entrada_hash FROM gold.resumo_ia WHERE recorte_tipo = %s AND recorte = %s"
SQL_GRAVAR = """
INSERT INTO gold.resumo_ia (recorte_tipo, recorte, texto, modelo, prompt_versao, entrada_hash, entrada, gerado_em)
VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, clock_timestamp())
ON CONFLICT (recorte_tipo, recorte) DO UPDATE SET
    texto = EXCLUDED.texto, modelo = EXCLUDED.modelo, prompt_versao = EXCLUDED.prompt_versao,
    entrada_hash = EXCLUDED.entrada_hash, entrada = EXCLUDED.entrada, gerado_em = EXCLUDED.gerado_em
"""
SQL_REMOVER = "DELETE FROM gold.resumo_ia WHERE recorte_tipo = %s AND recorte = %s"


def _preparar(conn, tipo: str, recorte: str, prompt: Prompt, modelo: str) -> tuple[dict | None, str, bool]:
    """``(entrada, hash, inalterado)`` do recorte. Sem elegíveis (``entrada`` None), apaga o resumo antigo,
    que ficaria desatualizado."""
    entrada = montar_entrada(conn, tipo, recorte)
    if entrada is None:
        conn.execute(SQL_REMOVER, (tipo, recorte))
        return None, "", False
    hash_entrada = calcular_entrada_hash(entrada, prompt.versao, modelo)
    atual = conn.execute(SQL_HASH_ATUAL, (tipo, recorte)).fetchone()
    return entrada, hash_entrada, atual is not None and atual[0] == hash_entrada


def _gravar(conn, tipo, recorte, texto, modelo, prompt, hash_entrada, entrada) -> None:
    conn.execute(SQL_GRAVAR, (tipo, recorte, texto, modelo, prompt.versao, hash_entrada, serializar_entrada(entrada)))


# --- Orquestração ----------------------------------------------------------------------------


def gerar_resumos(
    conn: psycopg.Connection,
    chave: str,
    *,
    modelo: str | None = None,
    prompt: Prompt | None = None,
    sessao: requests.Session | None = None,
    pausa_segundos: float | None = None,
    teto_segundos: float | None = None,
    dormir: Callable[[float], None] | None = None,
    relogio: Callable[[], float] = time.monotonic,
) -> ResultadoResumos:
    """Gera (ou mantém) o resumo dos 33 recortes. Falhas ficam no resultado; nada é levantado por recorte.

    Ritmo (plano gratuito do Groq, spec.md §11.1): ``pausa_segundos`` entre chamadas à API (não conta
    recorte de hash igual) e ``teto_segundos`` de tempo total; ao atingir o teto, os recortes que ainda
    pediriam chamada ficam em ``adiados`` (a próxima execução os gera: o hash não foi gravado).

    Transações (issue #141): uma curta para ler o recorte e outra para gravar o resumo; nenhuma fica
    aberta durante a chamada à API. Com ``conn`` em autocommit, cada resumo aprovado é confirmado na hora.
    Erro de SQL num recorte vira falha só dele.
    """
    modelo = modelo or config.GROQ_MODELO
    prompt = prompt or carregar_prompt()
    sessao = sessao or http.criar_sessao_api(repetir_429=False)
    pausa = config.GROQ_PAUSA_SEGUNDOS if pausa_segundos is None else pausa_segundos
    teto = config.GROQ_TETO_SEGUNDOS if teto_segundos is None else teto_segundos
    dormir = dormir or time.sleep
    inicio = relogio()
    prazo = inicio + teto
    chamadas = 0
    resultado = ResultadoResumos()
    falhas_seguidas = 0
    with conn.transaction():
        recortes = listar_recortes(conn)
    for tipo, recorte in recortes:
        rotulo = f"{tipo}:{recorte}"
        if conn.closed:
            resultado.interrompido = "a conexão com o banco caiu; restante pulado"
            break
        try:
            with conn.transaction():
                entrada, hash_entrada, inalterado = _preparar(conn, tipo, recorte, prompt, modelo)
        except psycopg.Error as erro:
            _registrar_falha_de_banco(resultado, rotulo, erro)
            continue
        if entrada is None:  # sem elegíveis (ex.: DF): não há o que resumir
            resultado.sem_elegiveis += 1
            continue
        if inalterado:
            resultado.inalterados += 1
            continue

        if resultado.teto_atingido or relogio() >= prazo:
            resultado.teto_atingido = True
            resultado.adiados += 1
            continue
        anterior = None
        estranhos: list[str] = []
        texto = None
        try:
            for _ in range(TENTATIVAS_GERACAO):
                if chamadas and pausa > 0:
                    if relogio() + pausa >= prazo:
                        raise ErroTempoEsgotado("a pausa entre chamadas passa do teto de tempo")
                    dormir(pausa)
                chamadas += 1
                texto = solicitar_resumo(
                    entrada, prompt, modelo, chave,
                    sessao=sessao, anterior=anterior, dormir=dormir, relogio=relogio, prazo=prazo,
                )  # fmt: skip
                estranhos = validar_numeros(texto, entrada)
                if not estranhos:
                    break
                log.warning("Resumo IA %s reprovado na validação de números: %s", rotulo, estranhos)
                anterior = (texto, estranhos)
        except ErroTempoEsgotado as erro:
            log.warning("Resumo IA %s adiado: %s", rotulo, erro)
            resultado.teto_atingido = True
            resultado.adiados += 1
            continue
        except ErroCotaDiaria as erro:
            log.warning("Resumo IA %s: %s", rotulo, erro)
            resultado.falhas_api[rotulo] = str(erro)[:200]
            resultado.interrompido = "cota diária do Groq esgotada; restante pulado"
            break
        except (ErroColeta, ErroResumo) as erro:
            status = getattr(erro, "status", None)
            mensagem = erro.mensagem if isinstance(erro, ErroColeta) else str(erro)
            log.warning("Resumo IA %s: a chamada falhou (status=%s): %s", rotulo, status, mensagem)
            resultado.falhas_api[rotulo] = f"status={status}: {mensagem}"[:200]
            falhas_seguidas += 1
            if status in STATUS_CHAVE_INVALIDA:
                resultado.interrompido = f"chave recusada pela API (HTTP {status}); restante pulado"
                break
            if falhas_seguidas >= MAX_FALHAS_API_SEGUIDAS:
                resultado.interrompido = f"{falhas_seguidas} falhas seguidas da API; restante pulado"
                break
            continue
        falhas_seguidas = 0
        resultado.validados += 1
        if estranhos:
            resultado.falhas_validacao[rotulo] = estranhos
            continue  # mantém o resumo anterior (ou nenhum)
        try:
            with conn.transaction():
                _gravar(conn, tipo, recorte, texto, modelo, prompt, hash_entrada, entrada)
        except psycopg.Error as erro:
            _registrar_falha_de_banco(resultado, rotulo, erro)
            continue
        resultado.gerados += 1
    return resultado


def _registrar_falha_de_banco(resultado: ResultadoResumos, rotulo: str, erro: psycopg.Error) -> None:
    log.warning("Resumo IA %s: erro no banco: %s: %s", rotulo, type(erro).__name__, erro)
    resultado.falhas_banco[rotulo] = f"{type(erro).__name__}: {erro}"[:200]


def registrar_resultado(
    conn: psycopg.Connection, execucao_id, resultado: ResultadoResumos, modelo: str, prompt_versao: str, duracao_ms: int
) -> None:
    """Etapa ``gold / resumo_ia`` e checagem não bloqueante ``resumo_ia_numeros`` em ``ops`` (spec.md §11.1)."""
    partes = [
        (
            f"{resultado.gerados} gerado(s), {resultado.inalterados} inalterado(s) (hash igual), "
            f"{resultado.sem_elegiveis} sem elegíveis; modelo {modelo}, prompt v{prompt_versao}"
        )
    ]
    if resultado.falhas_api:
        partes.append("falha da API: " + "; ".join(f"{r} ({m})" for r, m in resultado.falhas_api.items()))
    if resultado.falhas_validacao:
        partes.append("números reprovados: " + "; ".join(resultado.falhas_validacao))
    if resultado.falhas_banco:
        partes.append("erro no banco: " + "; ".join(f"{r} ({m})" for r, m in resultado.falhas_banco.items()))
    if resultado.interrompido:
        partes.append(resultado.interrompido)
    if resultado.teto_atingido:
        partes.append(
            f"teto de tempo atingido: {resultado.adiados} recorte(s) ficam para a próxima execução "
            f"(o hash não foi gravado, então serão gerados lá)"
        )
    db.registrar_etapa(
        conn,
        execucao_id,
        "gold",
        TABELA_ETAPA,
        "falha" if resultado.houve_falha else "sucesso",
        linhas_inseridas=resultado.gerados,
        duracao_ms=duracao_ms,
        detalhe=" | ".join(partes),
    )
    if resultado.validados:
        detalhe = None
        if resultado.falhas_validacao:
            detalhe = "; ".join(f"{r}: {', '.join(n)}" for r, n in resultado.falhas_validacao.items())
        db.registrar_checagens(
            conn,
            execucao_id,
            "gold",
            [
                runner.ResultadoChecagem(
                    checagem=CHECAGEM_NUMEROS,
                    bloqueante=False,
                    passou=not resultado.falhas_validacao,
                    detalhe=detalhe,
                    arquivo=TABELA_ETAPA,
                )
            ],
        )


def executar(conn: psycopg.Connection, execucao_id, *, sessao: requests.Session | None = None) -> ResultadoResumos | None:
    """Passo do pipeline: nunca levanta. Sem ``GROQ_API_KEY`` é pulado (log, sem registro em ops).

    Falha da API ou da validação vira etapa ``falha`` e checagem em ``ops`` e NÃO muda o status da
    execução (a gold já foi publicada; o resumo é um complemento).
    """
    chave = config.ler_groq_api_key()
    if chave is None:
        log.info("Resumo por IA pulado: GROQ_API_KEY não definida")
        return None
    inicio = time.perf_counter()
    modelo = config.GROQ_MODELO
    try:
        prompt = carregar_prompt()
        resultado = gerar_resumos(conn, chave, modelo=modelo, prompt=prompt, sessao=sessao)
    except Exception as erro:  # noqa: BLE001  a IA é complemento: nada aqui derruba o pipeline
        log.error("Resumo por IA falhou: %s: %s", type(erro).__name__, erro)
        try:
            db.registrar_etapa(
                conn, execucao_id, "gold", TABELA_ETAPA, "falha",
                detalhe=f"{type(erro).__name__}: {erro}"[:500],
            )  # fmt: skip
        except psycopg.Error as erro_registro:
            log.error("Não deu para registrar a falha do resumo por IA em ops: %s", erro_registro)
        return None
    try:
        registrar_resultado(
            conn, execucao_id, resultado, modelo, prompt.versao, round((time.perf_counter() - inicio) * 1000)
        )
    except psycopg.Error as erro:
        log.error("Não deu para registrar o resumo por IA em ops: %s", erro)
    log.info(
        "Resumo por IA: %s gerado(s), %s inalterado(s), %s sem elegíveis, %s falha(s)",
        resultado.gerados, resultado.inalterados, resultado.sem_elegiveis,
        len(resultado.falhas_api) + len(resultado.falhas_validacao) + len(resultado.falhas_banco),
    )  # fmt: skip
    return resultado
