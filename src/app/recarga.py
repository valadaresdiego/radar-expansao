"""Descarta os módulos antigos de ``src`` depois de um deploy (issue #158, spec.md §9.5).

O Streamlit relê o script da página a cada execução, mas só recarrega um módulo importado se houver
sessão aberta quando o arquivo muda. Sem sessão, a página nova roda com o módulo antigo, que segue em
``sys.modules``, e quebra com ``AttributeError`` (issue #108). O ``main.py`` roda em todas as páginas e
chama ``descartar_modulos_antigos()`` antes de importar o resto do app.

Cuidado ao mudar: quem roda logo depois do deploy é a versão antiga deste módulo, chamada pelo
``main.py`` novo. Mantenha o nome da função.
"""

import hashlib
import importlib
import logging
import sys
import threading
from pathlib import Path

import streamlit as st

log = logging.getLogger(__name__)

PASTA_SRC = Path(__file__).resolve().parents[1]
PACOTE = "src"


def calcular_impressao() -> str:
    """Impressão digital do código de ``src/`` no disco (caminho e conteúdo de cada ``.py``)."""
    digest = hashlib.sha256()
    for arquivo in sorted(PASTA_SRC.rglob("*.py")):
        digest.update(str(arquivo.relative_to(PASTA_SRC)).encode())
        digest.update(arquivo.read_bytes())
    return digest.hexdigest()


# Calculada na importação, antes de o main.py importar o resto: é a versão do código que está na memória.
IMPRESSAO_CARREGADA = calcular_impressao()
_TRAVA = threading.Lock()


def descartar_modulos_antigos() -> bool:
    """Se algum ``.py`` de ``src/`` mudou desde a importação, tira todos os módulos de ``src`` da memória.

    Todos, e não só o que mudou: um módulo novo ligado a um antigo é o próprio defeito. O cache de dados
    é limpo junto, porque guarda objetos das classes antigas. Uma sessão no meio da execução segue com os
    módulos que já importou. Devolve ``True`` se descartou.
    """
    with _TRAVA:
        atual = sys.modules.get(__name__)
        if atual is None or vars(atual) is not globals():
            return False  # outra sessão já descartou enquanto esta esperava a trava
        if calcular_impressao() == IMPRESSAO_CARREGADA:
            return False
        for nome in list(sys.modules):
            if nome == PACOTE or nome.startswith(f"{PACOTE}."):
                sys.modules.pop(nome, None)
        importlib.invalidate_caches()
        importlib.import_module(__name__)  # a impressão nova nasce antes dos outros módulos
        st.cache_data.clear()
    log.warning("O código de src/ mudou no disco: módulos antigos descartados")
    return True
