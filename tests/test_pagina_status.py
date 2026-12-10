"""Página Status do pipeline, src/app/paginas/6_Status.py (issue #31, spec.md §8, §11; PRD R9).

``AppTest`` com dados falsos (monkeypatch de ``dados.executar_consulta``), sem rede nem banco.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src.app import dados
from tests.apoio import texto_exibido

RAIZ = Path(__file__).resolve().parents[1]
PASTA_APP = RAIZ / "src" / "app"
PAGINA = PASTA_APP / "paginas" / "6_Status.py"

ID_PARCIAL = "00000000-0000-0000-0000-000000000002"
ID_SUCESSO = "00000000-0000-0000-0000-000000000001"
ID_FALHA = "00000000-0000-0000-0000-000000000003"
ID_VAZIA = "00000000-0000-0000-0000-000000000004"
MB = 1024 * 1024
SEM_FIM = ("rodando", "travada")  # "travada" não existe em ops: dados.SQL_EXECUCOES a deriva de "rodando"


@pytest.fixture(autouse=True)
def limpar_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def execucao(id_, dias, status, escopo="todas", erro=None):
    inicio = datetime.now(timezone.utc) - timedelta(days=dias)
    return {
        "execucao_id": id_,
        "iniciado_em": inicio,
        "finalizado_em": None if status in SEM_FIM else inicio + timedelta(seconds=125),
        "duracao_s": None if status in SEM_FIM else 125.0,
        "gatilho": "agenda",
        "escopo": escopo,
        "modo": "incremental",
        "status": status,
        "erro": erro,
    }


def etapa(camada, tabela, status="sucesso", inseridas=0, nulos=None, detalhe=None):
    return {
        "id": 1, "camada": camada, "tabela": tabela, "status": status,
        "linhas_inseridas": inseridas, "linhas_atualizadas": 0, "linhas_descartadas": 0,
        "nulos": nulos, "duracao_ms": 1500, "detalhe": detalhe, "registrado_em": None,
    }


def checagem(nome, passou, bloqueante, camada="silver", detalhe=None):
    return {
        "id": 1, "camada": camada, "checagem": nome, "bloqueante": bloqueante,
        "passou": passou, "detalhe": detalhe, "registrado_em": None,
    }


EXECUCOES = [
    execucao(ID_PARCIAL, 1, "parcial"),
    execucao(ID_SUCESSO, 2, "sucesso", escopo="bcb"),
    execucao(ID_FALHA, 3, "falha", erro="RuntimeError: banco caiu"),
]

ETAPAS = {
    ID_PARCIAL: [
        etapa("bronze", "bcb_sgs", inseridas=10),
        etapa("bronze", "ibge_agregados", "falha", detalhe="pib: https://ex/api (status=500): erro do IBGE"),
        etapa("silver", "fato_populacao", inseridas=5, nulos=json.dumps({"populacao_estimada": 1234})),
    ],
    ID_SUCESSO: [etapa("gold", "ranking_expansao", inseridas=40)],
    ID_FALHA: [],
}

CHECAGENS = {
    ID_PARCIAL: [
        checagem("silver_pk_duplicada", False, True, detalhe="3 duplicadas"),
        checagem("gold_alerta_novo_qualquer", False, False, camada="gold"),
        checagem("silver_cobertura", True, False),
    ],
    ID_SUCESSO: [checagem("silver_ok", True, True)],
    ID_FALHA: [],
}


@pytest.fixture
def estado(monkeypatch):
    est = {"execucoes": list(EXECUCOES), "banco_bytes": 120 * MB, "frescor_status": "parcial"}
    agora = datetime.now(timezone.utc)

    def executar(sql, params=None):
        if sql == dados.SQL_FAIXA_PADRAO:
            return pd.DataFrame({"pop_min": [100000], "pop_max": [500000]})
        if sql == dados.SQL_FRESCOR:
            return pd.DataFrame([{
                "ultimo_sucesso_em": agora - timedelta(days=2),
                "ultima_status": est["frescor_status"],
                "ultima_iniciado_em": agora - timedelta(days=1),
                "ultima_finalizado_em": agora - timedelta(days=1),
            }])
        if sql == dados.SQL_EXECUCOES:
            return pd.DataFrame(est["execucoes"], columns=list(EXECUCOES[0]))
        if sql == dados.SQL_ETAPAS:
            return pd.DataFrame(ETAPAS.get(params["execucao_id"], []), columns=list(etapa("a", "b")))
        if sql == dados.SQL_CHECAGENS:
            return pd.DataFrame(CHECAGENS.get(params["execucao_id"], []), columns=list(checagem("a", True, True)))
        if sql == dados.SQL_TAMANHO_BANCO:
            return pd.DataFrame({"bytes": [est["banco_bytes"]]})
        raise AssertionError(f"consulta inesperada (a página só pode ler gold/ops): {sql[:70]}")

    monkeypatch.setattr(dados, "executar_consulta", executar)
    monkeypatch.syspath_prepend(str(PASTA_APP))  # o que o "streamlit run" faz
    return est


def rodar() -> AppTest:
    return AppTest.from_file(str(PAGINA), default_timeout=30).run()


def textos(elementos) -> list[str]:
    return [e.value for e in elementos]


def test_execucao_parcial_mostra_o_que_falhou(estado):
    app = rodar()
    assert not app.exception
    assert any("Execução parcial" in t for t in textos(app.warning))
    erros = textos(app.error)
    assert any("ibge_agregados" in t and "erro do IBGE" in t for t in erros)
    assert any("Checagem bloqueante reprovada: silver_pk_duplicada" in t and "3 duplicadas" in t for t in erros)
    # checagem não bloqueante reprovada (nome novo, sem lista fixa) aparece como aviso
    assert any("gold_alerta_novo_qualquer" in t for t in textos(app.warning))


def test_tabela_de_checagens_traz_reprovadas_primeiro_e_qualquer_nome(estado):
    app = rodar()
    tabelas = [d.value for d in app.dataframe]
    checagens = next(t for t in tabelas if "Checagem" in t.columns)
    assert list(checagens["Checagem"]) == ["silver_pk_duplicada", "gold_alerta_novo_qualquer", "silver_cobertura"]
    assert list(checagens["Resultado"]) == ["Reprovou", "Reprovou", "Passou"]


def test_etapas_mostram_linhas_nulos_e_falha(estado):
    app = rodar()
    elemento = next(d for d in app.dataframe if "Tabela" in d.value.columns)
    assert elemento.value.loc[0, "Inseridas"] == 10  # dado numérico: ordena como número
    etapas = texto_exibido(elemento)
    assert list(etapas["Status"]) == ["Sucesso", "Falha", "Sucesso"]
    assert etapas.loc[2, "Nulos"] == "populacao_estimada: 1.234"
    assert etapas.loc[0, "Nulos"] == "—"
    assert etapas.loc[0, "Inseridas"] == "10"


def test_lista_de_execucoes_com_status_e_duracao(estado):
    app = rodar()
    execs = next(d.value for d in app.dataframe if "Gatilho" in d.value.columns)
    assert list(execs["Status"]) == ["Parcial", "Sucesso", "Falha"]
    assert execs.loc[0, "Duração"] == 125
    tela = texto_exibido(next(d for d in app.dataframe if "Gatilho" in d.value.columns))
    assert tela.loc[0, "Duração"] == "2 min 05 s"
    assert list(execs.columns) == ["Início", "Duração", "Gatilho", "Escopo", "Modo", "Status"]


def test_selecionar_outra_execucao_troca_etapas_e_checagens(estado):
    app = rodar()
    app.selectbox(key="status_execucao").select(ID_FALHA).run()
    assert not app.exception
    assert any("RuntimeError: banco caiu" in t for t in textos(app.error))
    assert any("não registrou etapas" in t for t in textos(app.info))
    assert any("não registrou checagens" in t for t in textos(app.info))


def test_execucao_sucesso_sem_falhas(estado):
    app = rodar()
    app.selectbox(key="status_execucao").select(ID_SUCESSO).run()
    assert any("sem falhas" in t for t in textos(app.success))


def test_tamanho_do_banco_contra_o_limite(estado):
    app = rodar()
    metricas = {m.label: m.value for m in app.metric}
    assert metricas["Tamanho do banco"] == "120,0 MB de 500 MB"
    assert metricas["Última execução com sucesso"] != "—"
    assert not any("limite de 500 MB" in t for t in textos(app.warning))


def test_banco_perto_do_limite_avisa(estado):
    estado["banco_bytes"] = 450 * MB
    app = rodar()
    assert any("limite de 500 MB" in t for t in textos(app.warning))


def test_sem_execucoes_mostra_mensagem(estado):
    estado["execucoes"] = []
    app = rodar()
    assert not app.exception
    assert any("Nenhuma execução registrada" in t for t in textos(app.info))


def test_execucao_rodando_tem_duracao_ausente(estado):
    estado["execucoes"] = [execucao(ID_VAZIA, 0, "rodando"), *EXECUCOES]
    app = rodar()
    assert not app.exception
    elemento = next(d for d in app.dataframe if "Gatilho" in d.value.columns)
    assert pd.isna(elemento.value.loc[0, "Duração"])  # ausente no dado, nunca zero
    assert texto_exibido(elemento).loc[0, "Duração"] == "—"
    assert any("em andamento" in t for t in textos(app.info))


def test_execucao_travada_aparece_destacada(estado):
    estado["execucoes"] = [execucao(ID_VAZIA, 1, "travada"), *EXECUCOES]
    app = rodar()
    assert not app.exception
    execs = texto_exibido(next(d for d in app.dataframe if "Gatilho" in d.value.columns))
    assert execs.loc[0, "Status"] == "Possivelmente travada"
    assert any("provavelmente foi interrompida" in t for t in textos(app.warning))
    assert not any("em andamento" in t for t in textos(app.info))
    assert not any("sem falhas" in t for t in textos(app.success))


def test_pagina_so_consulta_gold_e_ops(estado, monkeypatch):
    consultas = []
    original = dados.executar_consulta
    monkeypatch.setattr(dados, "executar_consulta", lambda sql, params=None: (consultas.append(sql), original(sql, params))[1])
    rodar()
    assert consultas
    for sql in consultas:
        assert "bronze." not in sql and "silver." not in sql
