"""Exportação do ranking em CSV (issue #37, PRD R12; spec.md §8)."""

import pandas as pd

from src.app.ranking import TOP_DESTAQUE
from src.criterios import CRITERIOS, identificar_criterio_principal, rotular_motivo

# Colunas depois das que a tela mostra: valor, ano e fonte de cada indicador (R7).
# (cabeçalho, coluna do ranking, casas decimais; ``None`` = texto, ``0`` = inteiro)
COLUNAS_COMPLEMENTO = (
    ("População", "populacao", 0),
    ("Ano da população", "ano_populacao", 0),
    ("Fonte da população", "fonte_populacao", None),
    ("PIB per capita (R$)", "pib_per_capita", 2),
    ("Ano do PIB", "ano_pib", 0),
    ("Fonte do PIB", "fonte_pib", None),
    ("Crescimento populacional (% ao ano)", "cagr_pop_pct", 2),
    ("Período do crescimento populacional", "janela_pop", None),
    ("Crescimento real do PIB per capita (% ao ano)", "cresc_real_pib_pc_pct", 2),
    ("Período do crescimento do PIB per capita", "janela_pib", None),
)


def montar_tabela_csv(ranking: pd.DataFrame) -> pd.DataFrame:
    """Ranking completo do filtro, na ordem da tela, com tipos nativos (número é número, ausente é ``NA``).

    As primeiras colunas são as da tabela da tela (mesmos cabeçalhos, mesma ordem, notas com 1 casa),
    mas ``Posição`` é numérica (sem "º" nem "★"); o destaque vira a coluna final ``Top 5``.
    """
    ranking = ranking.sort_values("posicao", kind="stable")
    saida = pd.DataFrame(index=ranking.index)
    saida["Posição"] = ranking["posicao"].astype("Int64")
    saida["Município"] = ranking["nome"]
    saida["UF"] = ranking["uf_sigla"]
    saida["Principal motivo"] = [
        rotular_motivo(p) if (p := identificar_criterio_principal(linha)) else pd.NA
        for _, linha in ranking.iterrows()
    ]
    for criterio in CRITERIOS.values():
        saida[criterio.nome] = pd.to_numeric(ranking[criterio.coluna_nota]).round(1)
    saida["Nota final"] = pd.to_numeric(ranking["score"]).round(1)
    for cabecalho, coluna, casas in COLUNAS_COMPLEMENTO:
        if casas is None:
            saida[cabecalho] = ranking[coluna]
        elif casas == 0:
            saida[cabecalho] = pd.to_numeric(ranking[coluna]).round(0).astype("Int64")
        else:
            saida[cabecalho] = pd.to_numeric(ranking[coluna]).round(casas)
    saida["Top 5"] = ["Sim" if p <= TOP_DESTAQUE else "Não" for p in ranking["posicao"]]
    return saida.reset_index(drop=True)


def montar_csv(ranking: pd.DataFrame) -> bytes:
    """CSV para o Excel em pt-BR: UTF-8 com BOM, ``;`` como separador, ``,`` decimal, sem milhar e sem índice.

    Valor ausente vira célula vazia (nunca zero).
    """
    texto = montar_tabela_csv(ranking).to_csv(
        sep=";", decimal=",", index=False, na_rep="", lineterminator="\r\n"
    )
    return texto.encode("utf-8-sig")


def montar_nome_arquivo(uf: str | None, regiao: str | None, pop_min: int, pop_max: int, dia) -> str:
    """``ranking_MG_100-500mil_2026-12-03.csv``: recorte (UF, sigla da região ou ``BR``), faixa em mil e data."""
    recorte = uf or regiao or "BR"
    return f"ranking_{recorte}_{pop_min // 1000}-{pop_max // 1000}mil_{dia.isoformat()}.csv"
