"""Testes de src/db.py que não precisam de banco: a URL nunca vai inteira para o log."""

import logging

import pytest

from src import db

URL_SECRETA = "postgresql://postgres.ref:senha%40secreta@aws-0-sa-east-1.pooler.supabase.com:5432/postgres"


def test_descrever_url_mostra_so_host_porta_e_banco():
    descricao = db.descrever_url(URL_SECRETA)
    assert descricao == "aws-0-sa-east-1.pooler.supabase.com:5432/postgres"
    assert "senha" not in descricao
    assert "postgres.ref" not in descricao


def test_descrever_url_porta_padrao():
    assert db.descrever_url("postgresql://u:p@127.0.0.1/radar_teste") == "127.0.0.1:5432/radar_teste"


def test_descrever_url_invalida_nao_vaza_conteudo():
    assert db.descrever_url("postgresql://u:senha@host:porta/db") == "<url inválida>"


def test_conectar_usa_supabase_db_url_e_nao_loga_senha(monkeypatch, caplog):
    chamadas = []
    monkeypatch.setenv("SUPABASE_DB_URL", URL_SECRETA)
    monkeypatch.setattr(db.psycopg, "connect", lambda url, **kw: chamadas.append((url, kw)) or "conexao")

    with caplog.at_level(logging.DEBUG, logger="src.db"):
        assert db.conectar(autocommit=True) == "conexao"

    assert chamadas == [(URL_SECRETA, {"autocommit": True})]
    assert "secreta" not in caplog.text
    assert "aws-0-sa-east-1.pooler.supabase.com" in caplog.text


def test_conectar_sem_url_configurada_gera_erro(monkeypatch):
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    with pytest.raises(db.config.ErroConfiguracao, match="SUPABASE_DB_URL"):
        db.conectar()
