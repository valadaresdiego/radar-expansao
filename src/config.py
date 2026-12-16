"""Configuração do projeto: único ponto de leitura de variáveis (spec.md §10).

Ordem de leitura de cada variável:
1. variável de ambiente (o ``.env`` é carregado nela, sem sobrescrever o que já existe);
2. ``st.secrets``, só quando o Streamlit já está carregado (o app no Streamlit
   Community Cloud, spec.md §9.5) e o segredo existe;
3. valor padrão.

Valor vazio conta como ausente (``SUPABASE_DB_URL_APP=`` no ``.env``).

As variáveis opcionais viram constantes na importação. As obrigatórias
(``SUPABASE_DB_URL``, ``SUPABASE_DB_URL_APP``, ``TEST_DB_URL``) são lidas só
quando acessadas, porque cada ambiente tem só as suas: o app publicado não tem
``SUPABASE_DB_URL`` e o GitHub Actions não tem ``TEST_DB_URL``. Ausente, o
acesso gera ``ErroConfiguracao`` com o nome da variável, nunca com valores.

``GROQ_API_KEY`` (resumo por IA, spec.md §11.1) é opcional e só existe no pipeline (GitHub
Actions ou máquina do engenheiro), nunca no app público. ``ler_groq_api_key()`` lê a cada
chamada e devolve ``None`` sem chave; o valor nunca é logado.
"""

import logging
import os
import sys
from pathlib import Path

import dotenv

RAIZ_PROJETO = Path(__file__).resolve().parent.parent

NIVEIS_LOG = ("DEBUG", "INFO", "WARNING", "ERROR")


class ErroConfiguracao(RuntimeError):
    """Variável ausente ou inválida. A mensagem nunca traz o valor lido."""


def ler_streamlit_secret(nome: str) -> str | None:
    """Lê ``st.secrets[nome]`` se o Streamlit estiver carregado e o segredo existir."""
    st = sys.modules.get("streamlit")
    if st is None:
        return None
    try:
        valor = st.secrets.get(nome)
    except Exception:  # noqa: BLE001  sem secrets.toml o Streamlit levanta FileNotFoundError ou similar
        return None
    return None if valor is None else str(valor)


def ler_variavel(nome: str) -> str | None:
    """Valor bruto da variável: ambiente → ``st.secrets`` → ``None``. Vazio vira ``None``."""
    valor = os.environ.get(nome)
    if valor is None or not valor.strip():
        valor = ler_streamlit_secret(nome)
    if valor is None or not valor.strip():
        return None
    return valor.strip()


def ler_obrigatoria(nome: str) -> str:
    valor = ler_variavel(nome)
    if valor is None:
        raise ErroConfiguracao(
            f"Variável obrigatória {nome} não definida. "
            "Preencha no .env (modelo em .env.example) ou nos secrets do ambiente (spec.md §10)."
        )
    return valor


def ler_int(nome: str, padrao: int) -> int:
    valor = ler_variavel(nome)
    if valor is None:
        return padrao
    try:
        return int(valor)
    except ValueError:
        raise ErroConfiguracao(f"Variável {nome} deve ser um número inteiro.") from None


def ler_float(nome: str, padrao: float) -> float:
    valor = ler_variavel(nome)
    if valor is None:
        return padrao
    try:
        return float(valor)
    except ValueError:
        raise ErroConfiguracao(f"Variável {nome} deve ser um número (use ponto decimal).") from None


def ler_nivel_log(nome: str, padrao: str) -> str:
    valor = (ler_variavel(nome) or padrao).upper()
    if valor not in NIVEIS_LOG:
        raise ErroConfiguracao(f"Variável {nome} deve ser uma de: {', '.join(NIVEIS_LOG)}.")
    return valor


def ler_db_url_app() -> str:
    """``SUPABASE_DB_URL_APP``; vazia, cai em ``SUPABASE_DB_URL`` (só existe localmente)."""
    valor = ler_variavel("SUPABASE_DB_URL_APP") or ler_variavel("SUPABASE_DB_URL")
    if valor is None:
        raise ErroConfiguracao(
            "Variável obrigatória SUPABASE_DB_URL_APP não definida (e não há SUPABASE_DB_URL "
            "para usar localmente). No Streamlit Community Cloud ela vai em App settings > Secrets "
            "(spec.md §9.5)."
        )
    return valor


def ler_groq_api_key() -> str | None:
    """``GROQ_API_KEY`` ou ``None``: sem chave, o resumo por IA é pulado (spec.md §11.1)."""
    return ler_variavel("GROQ_API_KEY")


def configurar_logging(nivel: str) -> None:
    """Aplica o nível ao logger raiz. Só cria handler se ninguém criou antes."""
    logging.basicConfig(
        level=nivel,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger().setLevel(nivel)


dotenv.load_dotenv(RAIZ_PROJETO / ".env", override=False)

IBGE_LIMITE_VALORES = ler_int("IBGE_LIMITE_VALORES", 20000)
IBGE_PAUSA_SEGUNDOS = ler_float("IBGE_PAUSA_SEGUNDOS", 0.5)
HTTP_TIMEOUT = ler_int("HTTP_TIMEOUT", 120)
LOG_LEVEL = ler_nivel_log("LOG_LEVEL", "INFO")
GROQ_MODELO = ler_variavel("GROQ_MODELO") or "openai/gpt-oss-120b"
GROQ_PAUSA_SEGUNDOS = ler_float("GROQ_PAUSA_SEGUNDOS", 20.0)  # entre chamadas; conta em spec.md §11.1
GROQ_TETO_SEGUNDOS = ler_int("GROQ_TETO_SEGUNDOS", 600)  # tempo total do passo; o resto fica p/ a próxima execução

configurar_logging(LOG_LEVEL)

_LEITORES_SOB_DEMANDA = {
    "SUPABASE_DB_URL": lambda: ler_obrigatoria("SUPABASE_DB_URL"),
    "SUPABASE_DB_URL_APP": ler_db_url_app,
    "TEST_DB_URL": lambda: ler_obrigatoria("TEST_DB_URL"),
}


def __getattr__(nome: str) -> str:
    """Lê as variáveis obrigatórias só quando acessadas (``config.SUPABASE_DB_URL``)."""
    leitor = _LEITORES_SOB_DEMANDA.get(nome)
    if leitor is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nome!r}")
    return leitor()
