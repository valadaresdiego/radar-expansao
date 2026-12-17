"""Estado e contas do ajuste de pesos do ranking (issue #36, PRD R11; spec.md §8).

Nenhum peso fica aqui: o padrão vem de ``gold.pesos_ranking``. Os pesos são guardados em % (0 a 100) e
precisam somar 100; soma diferente não é normalizada, e valem os últimos pesos que somavam 100.
"""

import pandas as pd
import streamlit as st

from src.criterios import CRITERIOS

# Chaves persistentes do session_state (sem widget, para o Streamlit não apagá-las ao trocar de página).
CHAVE_PESOS_RASCUNHO = "ranking_pesos_rascunho_pct"  # o que os sliders mostram: {criterio: % }
CHAVE_PESOS_VALIDOS = "ranking_pesos_validos_pct"  # últimos pesos que somavam 100%: {criterio: %}
TOLERANCIA_PCT = 0.01  # soma e comparação com o padrão, em pontos percentuais


def montar_pesos(pesos: pd.DataFrame) -> dict[str, float]:
    """``{criterio: peso}`` de ``gold.pesos_ranking`` (só critérios conhecidos)."""
    return {c: float(p) for c, p in zip(pesos["criterio"], pesos["peso"]) if c in CRITERIOS}


def montar_pesos_pct(pesos: pd.DataFrame) -> dict[str, float]:
    """Pesos de ``gold.pesos_ranking`` em % (0–100), na ordem de ``CRITERIOS``."""
    por_criterio = montar_pesos(pesos)
    return {c: round(por_criterio[c] * 100, 4) for c in CRITERIOS if c in por_criterio}


def soma_valida(pesos_pct: dict[str, float]) -> bool:
    return abs(sum(pesos_pct.values()) - 100) <= TOLERANCIA_PCT


def eh_padrao(pesos_pct: dict[str, float], padrao_pct: dict[str, float]) -> bool:
    return all(abs(pesos_pct[c] - padrao_pct[c]) <= TOLERANCIA_PCT for c in padrao_pct)


def pesos_para_banco(pesos_pct: dict[str, float]) -> dict[str, float]:
    """% → fração 0–1 no formato de ``p_pesos`` de ``gold.fn_ranking``."""
    return {c: round(p / 100, 4) for c, p in pesos_pct.items()}


def chave_slider(criterio: str) -> str:
    return f"_widget_ranking_peso_{criterio}"


def inicializar_pesos(estado, padrao_pct: dict[str, float]) -> None:
    """Primeira visita (ou depois de "Voltar ao padrão"): rascunho e válidos = padrão do banco."""
    if set(estado.get(CHAVE_PESOS_RASCUNHO) or {}) != set(padrao_pct):
        estado[CHAVE_PESOS_RASCUNHO] = dict(padrao_pct)
    if set(estado.get(CHAVE_PESOS_VALIDOS) or {}) != set(padrao_pct):
        estado[CHAVE_PESOS_VALIDOS] = dict(padrao_pct)


def restaurar_pesos(estado, padrao_pct: dict[str, float]) -> None:
    estado[CHAVE_PESOS_RASCUNHO] = dict(padrao_pct)
    estado[CHAVE_PESOS_VALIDOS] = dict(padrao_pct)


def guardar_slider(criterio: str) -> None:
    """Callback dos sliders: atualiza o rascunho e, se somar 100%, também os pesos válidos."""
    estado = st.session_state
    estado[CHAVE_PESOS_RASCUNHO] = {**estado[CHAVE_PESOS_RASCUNHO], criterio: float(estado[chave_slider(criterio)])}
    if soma_valida(estado[CHAVE_PESOS_RASCUNHO]):
        estado[CHAVE_PESOS_VALIDOS] = dict(estado[CHAVE_PESOS_RASCUNHO])
