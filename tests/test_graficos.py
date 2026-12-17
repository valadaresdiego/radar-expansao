"""O que todo gráfico do dashboard tem em comum, src/app/graficos.py (issue #145). Sem banco."""

from pathlib import Path

import plotly.graph_objects as go

from src.app import graficos

PASTA_APP = Path(__file__).resolve().parents[1] / "src" / "app"


def test_renderizar_aplica_o_separador_pt_br(monkeypatch):
    chamadas = []
    monkeypatch.setattr(graficos.st, "plotly_chart", lambda figura, **opcoes: chamadas.append((figura, opcoes)))
    graficos.renderizar(go.Figure())
    [(figura, opcoes)] = chamadas
    assert figura.layout.separators == ",."
    assert opcoes == {"width": "stretch", "config": {"displayModeBar": False}}


def test_todo_grafico_do_app_passa_por_renderizar():
    """Chamada direta ao ``st.plotly_chart`` sairia com separador americano."""
    diretas = [a.name for a in PASTA_APP.rglob("*.py") if "st.plotly_chart(" in a.read_text(encoding="utf-8")]
    assert diretas == ["graficos.py"]
