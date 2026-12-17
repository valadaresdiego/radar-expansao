"""Mapa do ranking (issue #38, PRD R13; spec.md §8, "Mapa"): figura e orientação dos polígonos."""

from itertools import pairwise

import pandas as pd
import plotly.graph_objects as go

from src.app.formatacao import formatar_numero

COR_FORA_DO_RANKING = "#BDBDBD"  # cinza neutro, legível nos temas claro e escuro (mapa, issue #38)
ALTURA_MAPA = 560


def _area_com_sinal(anel: list) -> float:
    """Fórmula do laço em (lon, lat): > 0 anti-horário, < 0 horário."""
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise(anel)) / 2


def _orientar_poligono(poligono: list) -> list:
    """Anel externo (o primeiro) horário; buracos anti-horários."""
    return [
        anel if (_area_com_sinal(anel) < 0) == (i == 0) else anel[::-1]
        for i, anel in enumerate(poligono)
    ]


def orientar_geometria_d3(geometria: dict) -> dict:
    """Cópia de um ``Polygon``/``MultiPolygon`` GeoJSON na convenção de anéis do d3-geo (issue #105).

    O IBGE entrega RFC 7946 (anel externo anti-horário). O ``go.Choropleth`` do Plotly desenha com
    o d3-geo, que quer o externo **horário**: com o anti-horário, cada município vira "o globo inteiro
    menos o município" e pinta o mapa todo. Idempotente; não altera a geometria recebida (que pode
    estar no cache do ``st.cache_data``). Outros tipos voltam como vieram.
    """
    if geometria.get("type") == "Polygon":
        return {"type": "Polygon", "coordinates": _orientar_poligono(geometria["coordinates"])}
    if geometria.get("type") == "MultiPolygon":
        return {
            "type": "MultiPolygon",
            "coordinates": [_orientar_poligono(p) for p in geometria["coordinates"]],
        }
    return geometria


def montar_mapa(ranking: pd.DataFrame, malha: pd.DataFrame) -> go.Figure:
    """Choropleth dos municípios da ``malha`` (o recorte do filtro), sem mapa base externo.

    ``malha`` vem de ``dados.ler_malha``, com os polígonos já orientados para o d3.

    Quem está em ``ranking`` (o mesmo DataFrame da tela) é colorido pela nota final (0 a 100); os demais
    municípios do recorte (fora da faixa ou sem dados) ficam em cinza. Cada grupo vira uma camada com as
    próprias geometrias, para cada polígono ser enviado ao navegador uma vez só.
    """
    por_id = ranking.drop_duplicates("municipio_id").set_index("municipio_id")
    no_ranking = malha["municipio_id"].isin(por_id.index)
    figura = go.Figure()

    def geojson(linhas: pd.DataFrame) -> dict:
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": mid,
                    "properties": {},
                    "geometry": geo,  # já na convenção do d3: dados.ler_malha
                }
                for mid, geo in zip(linhas["municipio_id"], linhas["geometria"])
            ],
        }

    fora = malha[~no_ranking]
    if not fora.empty:
        figura.add_trace(
            go.Choropleth(
                geojson=geojson(fora),
                locations=fora["municipio_id"],
                z=[0] * len(fora),
                colorscale=[[0, COR_FORA_DO_RANKING], [1, COR_FORA_DO_RANKING]],
                showscale=False,
                marker={"line": {"color": "white", "width": 0.5}},
                customdata=[[n, uf] for n, uf in zip(fora["nome"], fora["uf_sigla"])],
                hovertemplate="<b>%{customdata[0]} (%{customdata[1]})</b><br>Fora do ranking<extra></extra>",
                name="Fora do ranking",
            )
        )
    dentro = malha[no_ranking]
    if not dentro.empty:
        linhas = por_id.loc[dentro["municipio_id"]]
        figura.add_trace(
            go.Choropleth(
                geojson=geojson(dentro),
                locations=dentro["municipio_id"],
                z=linhas["score"].astype(float),
                zmin=0,
                zmax=100,
                colorscale="Viridis",
                colorbar={"title": {"text": "Nota final"}, "thickness": 14},
                marker={"line": {"color": "white", "width": 0.5}},
                customdata=[
                    [n, uf, f"{int(pos)}º", formatar_numero(score, 1)]
                    for n, uf, pos, score in zip(
                        dentro["nome"], dentro["uf_sigla"], linhas["posicao"], linhas["score"]
                    )
                ],
                hovertemplate=(
                    "<b>%{customdata[0]} (%{customdata[1]})</b><br>Posição: %{customdata[2]}"
                    "<br>Nota final: %{customdata[3]}<extra></extra>"
                ),
                name="Nota final",
            )
        )
    figura.update_geos(fitbounds="locations", visible=False, bgcolor="rgba(0,0,0,0)")
    figura.update_layout(
        height=ALTURA_MAPA,
        margin={"l": 0, "r": 0, "t": 10, "b": 0},
        paper_bgcolor="rgba(0,0,0,0)",
        showlegend=False,
    )
    return figura
