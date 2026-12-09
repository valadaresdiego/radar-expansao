-- Série anual por município para a ficha (issue #39, PRD R14; spec.md §3.4, §5.2). Idempotente.
--
-- 1) silver.vw_populacao_municipio_ano: a regra única de "população do ano N" (§5.2), uma linha por
--    município × ano em que existe alguma observação (população, Censo ou PIB) na silver. Quem precisa
--    da população de um ano (20_gold/01_indicadores_municipio.sql e 20_gold/05_serie_municipio.sql)
--    lê esta view; não há segunda cópia da regra.
--      estimativa de N, se existir                              -> origem 'estimativa'
--      N = ano do Censo (max(ano) de populacao_censo)           -> 'censo'
--      N entre o Censo e a 1ª estimativa posterior do município -> 'interpolada' (geométrica, sem arredondar)
--      senão NULL (origem NULL)
--    View na silver: a radar_app não a enxerga (fica sem GRANT; só a gold é exposta ao app).
-- 2) gold.serie_municipio: tabela reconstruída por 20_gold/05_serie_municipio.sql.

CREATE OR REPLACE VIEW silver.vw_populacao_municipio_ano AS
WITH censo_ref AS (
    SELECT max(ano) AS ano_censo
    FROM silver.fato_indicador_municipal
    WHERE indicador = 'populacao_censo' AND valor IS NOT NULL
),
anos AS (
    SELECT DISTINCT ano
    FROM silver.fato_indicador_municipal
    WHERE indicador IN ('populacao_estimada', 'populacao_censo', 'pib') AND valor IS NOT NULL
),
por_municipio AS (
    SELECT f.municipio_id,
           max(f.valor) FILTER (WHERE f.indicador = 'populacao_censo' AND f.ano = r.ano_censo) AS censo,
           -- primeira estimativa depois do Censo: ponta direita da interpolação
           min(f.ano) FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano > r.ano_censo) AS ano_prox,
           (array_agg(f.valor ORDER BY f.ano)
               FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano > r.ano_censo))[1] AS est_prox
    FROM silver.fato_indicador_municipal AS f
    CROSS JOIN censo_ref AS r
    WHERE f.valor IS NOT NULL
    GROUP BY f.municipio_id
),
estimativa AS (
    SELECT municipio_id, ano, max(valor) AS valor
    FROM silver.fato_indicador_municipal
    WHERE indicador = 'populacao_estimada' AND valor IS NOT NULL
    GROUP BY municipio_id, ano
)
SELECT m.municipio_id,
       a.ano::smallint AS ano,
       calc.populacao,
       calc.origem
FROM por_municipio AS m
CROSS JOIN anos AS a
CROSS JOIN censo_ref AS r
LEFT JOIN estimativa AS e ON e.municipio_id = m.municipio_id AND e.ano = a.ano
CROSS JOIN LATERAL (
    SELECT CASE
               WHEN e.valor IS NOT NULL THEN e.valor
               WHEN a.ano = r.ano_censo THEN m.censo
               WHEN a.ano > r.ano_censo AND a.ano < m.ano_prox AND m.censo > 0 AND m.est_prox > 0
                   THEN m.censo * power(m.est_prox / m.censo, (a.ano - r.ano_censo)::numeric / (m.ano_prox - r.ano_censo))
           END AS populacao,
           CASE
               WHEN e.valor IS NOT NULL THEN 'estimativa'
               WHEN a.ano = r.ano_censo AND m.censo IS NOT NULL THEN 'censo'
               WHEN a.ano > r.ano_censo AND a.ano < m.ano_prox AND m.censo > 0 AND m.est_prox > 0 THEN 'interpolada'
           END AS origem
) AS calc;

COMMENT ON VIEW silver.vw_populacao_municipio_ano IS
    'Regra única da população do ano N (spec.md §5.2); lida por gold.indicadores_municipio e gold.serie_municipio';

-- Uma linha por município × ano com população ou PIB. Ausente = NULL (nunca zero).
-- Sem FK para a silver: a gold é truncada e reconstruída a cada execução (§1.3).
CREATE TABLE IF NOT EXISTS gold.serie_municipio (
    municipio_id     char(7)       NOT NULL,
    ano              smallint      NOT NULL,
    populacao        integer,
    origem_populacao text          CHECK (origem_populacao IN ('estimativa', 'censo', 'interpolada')),
    base_populacao   text,
    pib_mil_reais    numeric(18,2),
    pib_per_capita   numeric(14,2),
    pib_pc_uf        numeric(14,2),
    atualizado_em    timestamptz   NOT NULL DEFAULT now(),
    PRIMARY KEY (municipio_id, ano)
);
