"""Versões fixas das dependências (issue #139, spec.md §9.1). Sem rede."""

import re
import tomllib
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
ARQUIVOS = ("requirements-pipeline", "requirements")


def ler_linhas(nome: str) -> list[str]:
    texto = (RAIZ / nome).read_text(encoding="utf-8")
    linhas = (linha.split("#")[0].strip() for linha in texto.splitlines())
    return [linha for linha in linhas if linha]


def ler_versoes(nome: str) -> dict[str, str]:
    """``{pacote: versão}`` de um ``.txt`` compilado. Falha na linha que não fixa a versão."""
    versoes = {}
    for linha in ler_linhas(nome):
        achado = re.fullmatch(r"([a-z0-9][a-z0-9-]*)==([^\s;]+)(\s*;.*)?", linha)
        assert achado, f"{nome}: sem versão fixa: {linha!r}"
        versoes[achado.group(1)] = achado.group(2)
    return versoes


@pytest.mark.parametrize("arquivo", ARQUIVOS)
def test_dependencia_direta_tem_versao_fixa(arquivo):
    diretas = {re.match(r"[a-z0-9-]+", linha).group() for linha in ler_linhas(f"{arquivo}.in") if linha[0] != "-"}
    assert diretas
    assert diretas <= ler_versoes(f"{arquivo}.txt").keys()


def test_pipeline_e_app_usam_as_mesmas_versoes():
    pipeline, app = (ler_versoes(f"{arquivo}.txt") for arquivo in ARQUIVOS)
    assert pipeline.items() <= app.items()


def test_pipeline_nao_instala_o_app():
    assert not {"streamlit", "pandas", "plotly"} & ler_versoes("requirements-pipeline.txt").keys()


def test_ruff_na_versao_do_ruff_toml():
    exigida = tomllib.loads((RAIZ / "ruff.toml").read_text(encoding="utf-8"))["required-version"]
    assert exigida == "==" + ler_versoes("requirements.txt")["ruff"]
