"""Verificador do app publicado (issue #138): diagnóstico e contratos com o app e os workflows, sem navegador."""

import re
from pathlib import Path

import pytest

from src import conferir_app

RAIZ = Path(__file__).resolve().parents[1]
WORKFLOWS = RAIZ / ".github" / "workflows"


def tela(**campos) -> dict:
    return {"pronto": True, "titulos": ["Municípios"], "excecoes": [], "texto": "Municípios", **campos}


def test_pagina_certa_nao_tem_problema():
    assert conferir_app.diagnosticar("Municípios", tela()) is None


@pytest.mark.parametrize(
    ("lida", "trecho"),
    [
        (None, "não carregou"),
        (tela(titulos=[], texto=""), "(vazia)"),
        (tela(titulos=["Radar Expansão"], texto="Radar Expansão"), "sem o título 'Municípios'"),
        (tela(excecoes=["AttributeError: module 'src.app.componentes'"]), "AttributeError"),
        (tela(pronto=False), "ainda carregando"),
    ],
)
def test_pagina_com_problema(lida, trecho):
    assert trecho in conferir_app.diagnosticar("Municípios", lida)


def test_paginas_sao_as_do_menu_com_o_titulo_de_cada_uma():
    """Página nova, URL ou título trocado no app têm de chegar ao verificador."""
    app = RAIZ / "src" / "app"
    principal = (app / "main.py").read_text(encoding="utf-8")
    arquivos = {"": principal}
    for arquivo, url in re.findall(r'Pagina\("([^"]+)", "([^"]+)"', principal):
        arquivos[url] = (app / "paginas" / arquivo).read_text(encoding="utf-8")
    titulos = {url: re.search(r'st\.title\("([^"]+)"\)', texto)[1] for url, texto in arquivos.items()}
    assert len(titulos) == 7
    assert conferir_app.PAGINAS == titulos


def test_avisos_observa_o_workflow_do_app():
    """O avisos.yml acha o workflow pelo nome: renomear de um lado só cala o aviso."""
    texto = (WORKFLOWS / "conferir_app.yml").read_text(encoding="utf-8")
    nome = re.match(r"name: (.+)\n", texto)[1]
    observados = re.search(r"workflows: \[(.+)\]", (WORKFLOWS / "avisos.yml").read_text(encoding="utf-8"))[1]
    assert nome in observados.split(", ")


def test_workflow_do_app_nao_usa_secret_e_confere_a_url_publica():
    texto = (WORKFLOWS / "conferir_app.yml").read_text(encoding="utf-8")
    assert "secrets." not in texto
    assert texto.count(conferir_app.URL_APP) == 2  # padrão do input e das execuções sem input
