"""Módulos antigos de ``src`` depois de um deploy (issue #158), src/app/recarga.py.

Cada caso roda num processo próprio, sobre uma cópia mínima do app: o módulo mexe em ``sys.modules``, e o
``AppTest`` executa o script sem o observador de arquivos do Streamlit, que é a situação da #108 (arquivo
trocado sem sessão aberta).
"""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

COMP_V1 = "def velho(): return 'v1'\n"
COMP_V2 = COMP_V1 + "def novo(): return 'v2'\n"
SEM_DESCARTE = "import streamlit as st\nfrom src.app import comp\nst.write(comp.{funcao}())\n"
COM_DESCARTE = (
    "import streamlit as st\n"
    "from src.app import recarga\n"
    "recarga.descartar_modulos_antigos()\n"
    "from src.app import comp\n"
    "st.write(comp.{funcao}())\n"
)


def montar_app(pasta: Path, script: str) -> None:
    (pasta / "src" / "app").mkdir(parents=True)
    (pasta / "src" / "__init__.py").touch()
    (pasta / "src" / "app" / "__init__.py").touch()
    shutil.copy(RAIZ / "src" / "app" / "recarga.py", pasta / "src" / "app" / "recarga.py")
    (pasta / "src" / "app" / "comp.py").write_text(COMP_V1, encoding="utf-8")
    (pasta / "app.py").write_text(script.format(funcao="velho"), encoding="utf-8")


def rodar(pasta: Path, corpo: str) -> str:
    preambulo = f"""
        import sys
        from pathlib import Path
        from streamlit.testing.v1 import AppTest
        COMP_V2 = {COMP_V2!r}
        def abrir():
            at = AppTest.from_file("app.py", default_timeout=30).run()
            return at.exception[0].message if at.exception else at.markdown[0].value
        def publicar(script):
            Path("src/app/comp.py").write_text(COMP_V2, encoding="utf-8")
            Path("app.py").write_text(script.format(funcao="novo"), encoding="utf-8")
    """
    codigo = textwrap.dedent(preambulo) + textwrap.dedent(corpo)
    processo = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", codigo], cwd=pasta, capture_output=True, encoding="utf-8", timeout=120,
        check=False,
    )  # fmt: skip
    assert processo.returncode == 0, processo.stderr
    return processo.stdout


@pytest.mark.parametrize(
    ("script", "depois"),
    [(SEM_DESCARTE, "module 'src.app.comp' has no attribute 'novo'"), (COM_DESCARTE, "v2")],
    ids=["sem_descarte_quebra", "com_descarte_abre"],
)
def test_modulo_trocado_sem_sessao_aberta(tmp_path, script, depois):
    montar_app(tmp_path, script)
    saida = rodar(tmp_path, f"print(abrir())\npublicar({script!r})\nprint(abrir())")
    assert saida.splitlines() == ["v1", depois]


def test_sem_mudanca_nao_descarta_nem_limpa_o_cache(tmp_path):
    montar_app(tmp_path, COM_DESCARTE)
    saida = rodar(
        tmp_path,
        """
        abrir()
        antes = sys.modules["src.app.comp"]
        from src.app import recarga
        recarga.st.cache_data.clear = lambda: print("limpou")
        print(recarga.descartar_modulos_antigos(), sys.modules["src.app.comp"] is antes)
        """,
    )
    assert saida.split() == ["False", "True"]


def test_so_uma_sessao_descarta(tmp_path):
    """A segunda sessão, que esperava a trava com o módulo antigo na mão, não descarta o que a primeira carregou."""
    montar_app(tmp_path, COM_DESCARTE)
    saida = rodar(
        tmp_path,
        f"""
        from src.app import recarga as antigo
        publicar({COM_DESCARTE!r})
        print(antigo.descartar_modulos_antigos())
        from src.app import comp
        print(antigo.descartar_modulos_antigos(), sys.modules["src.app.comp"] is comp, comp.novo())
        """,
    )
    assert saida.split() == ["True", "False", "True", "v2"]


def test_main_descarta_antes_de_importar_o_app():
    """No main.py de verdade, a chamada vem antes do primeiro módulo que pode estar antigo."""
    texto = (RAIZ / "src" / "app" / "main.py").read_text(encoding="utf-8")
    assert texto.index("recarga.descartar_modulos_antigos()") < texto.index("from src.app import componentes, dados")
