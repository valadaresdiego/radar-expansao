"""Particionador de chamadas à API de Agregados do IBGE (spec.md §6.2).

Lógica pura, sem rede e sem banco. A API devolve 500 quando a chamada passa de
algo entre ~56 mil e ~100 mil valores (municípios × períodos), então o coletor
faz uma chamada por (agregado, variável, UF) e agrupa os períodos até
``IBGE_LIMITE_VALORES``.
"""

from dataclasses import dataclass

from src.config import IBGE_LIMITE_VALORES

# Único lugar onde ficam os códigos do IBGE (spec.md §2.2, risco do §13.3).
# Agregados municipais (N6): agregado -> variável.
AGREGADOS_MUNICIPAIS: dict[int, int] = {
    6579: 9324,  # população estimada
    4709: 93,  # população do Censo 2022
    5938: 37,  # PIB municipal a preços correntes
}
AGREGADO_IPCA = 7060
VARIAVEIS_IPCA: tuple[int, ...] = (63, 2265)  # variação mensal e acumulada em 12 meses

LOCALIDADES_BRASIL = "N1[all]"


@dataclass(frozen=True)
class Particao:
    """Uma chamada planejada à API. ``periodos`` já vem unido por ``|``."""

    agregado: int
    variavel: int
    localidades: str
    uf_id: int | None
    periodos: str


def agrupar_periodos(
    periodos: list[str], n_municipios: int, limite: int = IBGE_LIMITE_VALORES
) -> list[list[str]]:
    """Grupos contíguos com ``n_municipios × len(grupo) ≤ limite``.

    Se ``n_municipios > limite``, um período por grupo (o menor possível; o
    chamador cai no fallback por mesorregião se ainda falhar).
    """
    if not periodos:
        return []
    if n_municipios <= 0:
        return [list(periodos)]
    tamanho = max(1, limite // n_municipios)
    return [list(periodos[i : i + tamanho]) for i in range(0, len(periodos), tamanho)]


def bissectar(periodos: list[str]) -> tuple[list[str], list[str]] | None:
    """Divide a lista ao meio (a metade direita fica com o elemento extra se ímpar).

    Devolve ``None`` quando a lista tem 1 elemento: não é bissectável e o
    chamador deve usar o fallback por mesorregião (spec.md §6.3).
    """
    if not periodos:
        raise ValueError("Lista de períodos vazia não pode ser bissectada.")
    if len(periodos) == 1:
        return None
    meio = len(periodos) // 2
    return list(periodos[:meio]), list(periodos[meio:])


def localidades_uf(uf_id: int) -> str:
    return f"N6[N3[{uf_id}]]"


def localidades_mesorregiao(mesorregiao_id: int) -> str:
    return f"N6[N7[{mesorregiao_id}]]"


def planejar_particoes(
    agregado: int,
    variavel: int,
    municipios_por_uf: dict[int, int],
    periodos: list[str],
    limite: int = IBGE_LIMITE_VALORES,
) -> list[Particao]:
    """Partições de um (agregado, variável).

    Municipal: uma por (UF, grupo de períodos), em ordem de ``uf_id``.
    IPCA (7060): uma só, ``N1[all]``, todos os meses, ``uf_id`` None.
    """
    if agregado == AGREGADO_IPCA:
        if variavel not in VARIAVEIS_IPCA:
            raise ValueError(f"Variável {variavel} desconhecida para o agregado {agregado}.")
        return [Particao(agregado, variavel, LOCALIDADES_BRASIL, None, "|".join(periodos))]
    if AGREGADOS_MUNICIPAIS.get(agregado) != variavel:
        raise ValueError(f"Agregado {agregado} / variável {variavel} desconhecidos.")
    particoes = []
    for uf_id in sorted(municipios_por_uf):
        for grupo in agrupar_periodos(periodos, municipios_por_uf[uf_id], limite):
            particoes.append(Particao(agregado, variavel, localidades_uf(uf_id), uf_id, "|".join(grupo)))
    return particoes
