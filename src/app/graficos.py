"""O que todo gráfico plotly do dashboard tem em comum (spec.md §8)."""

import plotly.graph_objects as go
import streamlit as st

SEPARADORES_PT_BR = ",."  # decimal vírgula, milhar ponto


def renderizar(figura: go.Figure) -> None:
    """Desenha a figura na largura da página, com números em pt-BR e sem a barra de ferramentas do plotly.

    Toda figura do app passa por aqui: quem a monta não precisa definir o separador.
    """
    figura.update_layout(separators=SEPARADORES_PT_BR)
    st.plotly_chart(figura, width="stretch", config={"displayModeBar": False})
