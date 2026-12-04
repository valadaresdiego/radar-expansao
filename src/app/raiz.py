"""Põe a raiz do repositório no ``sys.path`` do Streamlit.

``streamlit run src/app/main.py`` só inclui ``src/app/`` no ``sys.path`` (a pasta do script
principal), e o app importa ``src.config``, ``src.db`` e ``src.app.*``. Por isso ``main.py`` e
cada página começam com::

    import raiz  # noqa: F401  (põe a raiz do repositório no sys.path)
    from src.app import componentes, dados

``src/app/`` está no ``sys.path`` de todas as páginas, porque é a pasta do script principal.
Os testes não precisam deste módulo: o ``pytest.ini`` já põe a raiz no caminho.
"""

import sys
from pathlib import Path

RAIZ_REPOSITORIO = str(Path(__file__).resolve().parents[2])

if RAIZ_REPOSITORIO not in sys.path:
    sys.path.insert(0, RAIZ_REPOSITORIO)
