"""Critérios do ranking e "principal motivo" (src/criterios.py, issue #144). Sem banco nem rede."""

import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from src.app import dados
from src.criterios import CRITERIOS, identificar_criterio_principal, rotular_motivo

RAIZ = Path(__file__).resolve().parents[1]


def test_criterios_sao_os_de_pesos_ranking():
    """Chaves = domínio do CHECK de gold.pesos_ranking.criterio (06_gold.sql)."""
    ddl = (RAIZ / "src/transformacao/sql/00_ddl/06_gold.sql").read_text(encoding="utf-8")
    dominio = re.search(r"criterio\s+text\s+NOT NULL CHECK \(criterio IN \(([^)]*)\)\)", ddl).group(1)
    assert list(CRITERIOS) == re.findall(r"'(\w+)'", dominio)


def test_criterios_apontam_para_colunas_do_ranking():
    for criterio in CRITERIOS.values():
        assert f"r.{criterio.coluna_nota}" in dados.SQL_RANKING
        assert f"r.{criterio.coluna_contribuicao}" in dados.SQL_RANKING
        assert criterio.nome and criterio.descricao and criterio.indicador and criterio.indicador_curto
        assert not re.search(r"\d+\s*%", criterio.descricao + criterio.indicador + criterio.indicador_curto)  # sem peso no texto


def test_criterio_principal():
    linha = {"contrib_populacao": 10.0, "contrib_pib_pc": 25.5, "contrib_cresc_pop": 20.0, "contrib_dinamismo": None}
    assert identificar_criterio_principal(linha) == "pib_per_capita"
    empate = {"contrib_populacao": 10.0, "contrib_pib_pc": 10.0}
    assert identificar_criterio_principal(empate) == "populacao"
    assert identificar_criterio_principal({}) is None


@pytest.mark.parametrize("ausente", [None, float("nan"), pd.NA, Decimal("NaN")])
def test_contribuicao_ausente_nao_vira_motivo(ausente):
    assert identificar_criterio_principal({"contrib_populacao": ausente}) is None
    assert identificar_criterio_principal({"contrib_populacao": ausente, "contrib_dinamismo": Decimal("0.5")}) == "dinamismo"


def test_motivo_diz_o_indicador_em_linguagem_simples():
    """Issue #83: o motivo diz qual indicador puxou a nota, com o texto do mapa único ``CRITERIOS``."""
    assert rotular_motivo("pib_per_capita") == "Poder de compra (PIB per capita)"
    assert rotular_motivo("populacao") == "Tamanho de mercado (número de habitantes)"
    assert rotular_motivo("crescimento_pop") == "Crescimento populacional (ritmo anual desde o último Censo)"
    assert rotular_motivo("dinamismo") == "Dinamismo econômico (crescimento real do PIB per capita)"
    for criterio in CRITERIOS.values():  # curto de verdade: cabe na coluna da tabela
        assert len(criterio.indicador_curto) <= 45, criterio.indicador_curto


def test_pipeline_nao_importa_as_bibliotecas_do_app():
    """O bcb.yml e o ibge.yml só instalam o requirements-pipeline.txt (issue #81)."""
    codigo = "import sys, src.pipeline; print({'streamlit', 'pandas', 'plotly'} & set(sys.modules))"
    processo = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, capture_output=True, text=True, check=True)
    assert processo.stdout.strip() == "set()"
