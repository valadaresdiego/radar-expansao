"""Os 4 critérios do ranking: textos de tela e a regra do "principal motivo" (spec.md §8, issue #144).

Um lugar só para o app e para o pipeline (``src/resumo_ia.py``). Por isso não importa ``streamlit``,
``pandas`` nem nada de ``src/app/``: o pipeline não os instala (issue #81).
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Criterio:
    """Texto legível de um critério do ranking. O peso NÃO fica aqui: vem de ``gold.pesos_ranking``."""

    nome: str
    indicador: str
    indicador_curto: str  # o indicador em poucas palavras, para o "principal motivo" (issue #83)
    descricao: str
    coluna_nota: str  # percentil 0–100 em gold.ranking_expansao / fn_ranking
    coluna_contribuicao: str  # nota × peso


# Chaves = gold.pesos_ranking.criterio. Ordem = ordem de exibição (PRD §7.2).
CRITERIOS: dict[str, Criterio] = {
    "populacao": Criterio(
        nome="Tamanho de mercado",
        indicador="População estimada mais recente",
        indicador_curto="número de habitantes",
        descricao="Mais gente por perto significa mais alunos potenciais para cada unidade.",
        coluna_nota="pctl_populacao",
        coluna_contribuicao="contrib_populacao",
    ),
    "pib_per_capita": Criterio(
        nome="Poder de compra",
        indicador="PIB per capita do último ano disponível",
        indicador_curto="PIB per capita",
        descricao="Renda maior sustenta a mensalidade de uma rede de posicionamento intermediário.",
        coluna_nota="pctl_pib_pc",
        coluna_contribuicao="contrib_pib_pc",
    ),
    "crescimento_pop": Criterio(
        nome="Crescimento populacional",
        indicador="Crescimento anual da população desde o último Censo",
        indicador_curto="ritmo anual desde o último Censo",
        descricao="Cidade que cresce traz demanda nova e menos concorrência estabelecida.",
        coluna_nota="pctl_cresc_pop",
        coluna_contribuicao="contrib_cresc_pop",
    ),
    "dinamismo": Criterio(
        nome="Dinamismo econômico",
        indicador="Crescimento real do PIB per capita (descontada a inflação) nos últimos 3 anos",
        indicador_curto="crescimento real do PIB per capita",
        descricao="Separa as cidades que estão enriquecendo das ricas, mas estagnadas.",
        coluna_nota="pctl_dinamismo",
        coluna_contribuicao="contrib_dinamismo",
    ),
}


def _eh_ausente(valor) -> bool:
    """``None``, ``NaN`` e ``pd.NA`` (que o ``isnan`` recusa), sem importar o pandas."""
    if valor is None:
        return True
    try:
        return math.isnan(valor)
    except TypeError:
        return True


def identificar_criterio_principal(linha: Mapping) -> str | None:
    """Chave do critério com a maior contribuição na linha do ranking ("principal motivo").

    Empate: o primeiro na ordem de ``CRITERIOS``. Sem nenhuma contribuição: ``None``.
    """
    melhor, maior = None, None
    for chave, criterio in CRITERIOS.items():
        valor = linha.get(criterio.coluna_contribuicao)
        if _eh_ausente(valor):
            continue
        if maior is None or valor > maior:
            melhor, maior = chave, valor
    return melhor


def rotular_motivo(chave: str) -> str:
    """"Poder de compra (PIB per capita)": o critério e o indicador que puxou a nota (issue #83).

    Texto da coluna "Principal motivo" do Ranking (tela e CSV); a Início usa os mesmos campos.
    """
    criterio = CRITERIOS[chave]
    return f"{criterio.nome} ({criterio.indicador_curto})"
