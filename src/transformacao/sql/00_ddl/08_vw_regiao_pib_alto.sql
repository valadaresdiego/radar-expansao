-- gold.vw_regiao_pib_alto: M5, região com mais municípios de PIB per capita alto (spec.md §3.4; PRD M5).
-- Idempotente. Lê só gold.indicadores_municipio (pib_pc_alto = PIB per capita ≥ P75 nacional, §5.2).
-- municipios = municípios da região com PIB per capita calculado: é o mesmo universo do P75, e é o
-- denominador de pct_pib_pc_alto. Município sem PIB per capita (ex.: 5101837) não entra na conta.
-- Toda região de gold.indicadores_municipio aparece, mesmo com 0 municípios de PIB pc alto.

CREATE OR REPLACE VIEW gold.vw_regiao_pib_alto AS
SELECT regiao_nome,
       count(pib_per_capita)::int                  AS municipios,
       count(*) FILTER (WHERE pib_pc_alto)::int    AS municipios_pib_pc_alto,
       round(100.0 * count(*) FILTER (WHERE pib_pc_alto) / nullif(count(pib_per_capita), 0), 2)
                                                   AS pct_pib_pc_alto
FROM gold.indicadores_municipio
GROUP BY regiao_nome;

COMMENT ON VIEW gold.vw_regiao_pib_alto IS
    'M5: municípios com PIB per capita calculado e quantos/quantos % estão no P75 nacional, por região (spec.md §3.4)';
