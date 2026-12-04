import raiz  # noqa: F401  (põe a raiz do repositório no sys.path; ver src/app/raiz.py)
import streamlit as st

from src.app import componentes

st.set_page_config(page_title="Radar Expansão", layout="wide")
filtros = componentes.iniciar_pagina()

st.title("Radar Expansão")
st.write("Aplicação em construção.")  # página inicial completa: issue #25
