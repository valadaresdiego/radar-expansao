-- gold.serie_municipio: série anual de população e PIB por município, para a ficha (issue #39, PRD R14;
-- spec.md §3.4, §5.2). TRUNCATE + INSERT, na transação da gold.
--
-- A população do ano vem de silver.vw_populacao_municipio_ano, a MESMA regra que dá o denominador do PIB
-- per capita em 01_indicadores_municipio.sql (estimativa > Censo > interpolação geométrica; §5.2).
-- Linha = município × ano com população ou PIB. Ausente fica NULL, nunca zero.
--   populacao        round(pop), a interpolada não é arredondada no cálculo do PIB per capita
--   origem_populacao estimativa | censo | interpolada
--   base_populacao   'projeção anterior ao Censo AAAA' (ano < Censo) ou 'Censo AAAA' (ano ≥ Censo): a quebra
--                    de base das estimativas (ADR-4). AAAA = max(ano) de populacao_censo
--   pib_per_capita   pib × 1000 / pop(ano), arredondado a 2 casas como em indicadores_municipio
--   pib_pc_uf        Σ PIB da UF / Σ pop da UF no ano, só municípios com os dois (média ponderada, §5.2)
-- Com radar.execucao_id definido, grava a etapa gold / serie_municipio.

TRUNCATE gold.serie_municipio;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
censo_ref AS (
    SELECT max(ano) AS ano_censo
    FROM silver.fato_indicador_municipal
    WHERE indicador = 'populacao_censo' AND valor IS NOT NULL
),
pib AS (
    SELECT municipio_id, ano, max(valor) AS pib
    FROM silver.fato_indicador_municipal
    WHERE indicador = 'pib' AND valor IS NOT NULL
    GROUP BY municipio_id, ano
),
base AS (
    SELECT coalesce(p.municipio_id, b.municipio_id) AS municipio_id,
           coalesce(p.ano, b.ano)                   AS ano,
           p.populacao, p.origem, b.pib
    FROM (SELECT * FROM silver.vw_populacao_municipio_ano WHERE populacao IS NOT NULL) AS p
    FULL JOIN pib AS b ON b.municipio_id = p.municipio_id AND b.ano = p.ano
),
media_uf AS (
    SELECT m.uf_id, x.ano, sum(x.pib) * 1000 / nullif(sum(x.populacao), 0) AS pib_pc_uf
    FROM base AS x
    JOIN silver.dim_municipio AS m ON m.municipio_id = x.municipio_id
    WHERE x.pib IS NOT NULL AND x.populacao > 0
    GROUP BY m.uf_id, x.ano
),
gravado AS (
    INSERT INTO gold.serie_municipio (
        municipio_id, ano, populacao, origem_populacao, base_populacao,
        pib_mil_reais, pib_per_capita, pib_pc_uf
    )
    SELECT x.municipio_id, x.ano::smallint,
           round(x.populacao)::int,
           x.origem,
           CASE WHEN r.ano_censo IS NULL THEN NULL
                WHEN x.ano < r.ano_censo THEN 'projeção anterior ao Censo ' || r.ano_censo
                ELSE 'Censo ' || r.ano_censo END,
           x.pib,
           round(x.pib * 1000 / nullif(x.populacao, 0), 2),
           round(u.pib_pc_uf, 2)
    FROM base AS x
    CROSS JOIN censo_ref AS r
    LEFT JOIN silver.dim_municipio AS m ON m.municipio_id = x.municipio_id
    LEFT JOIN media_uf AS u ON u.uf_id = m.uf_id AND u.ano = x.ano
    RETURNING populacao, pib_mil_reais, pib_per_capita
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, nulos, duracao_ms)
SELECT p.execucao_id, 'gold', 'serie_municipio', 'sucesso', t.inseridas, t.nulos,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*)::int AS inseridas,
           jsonb_build_object(
               'populacao',      count(*) FILTER (WHERE populacao IS NULL),
               'pib_mil_reais',  count(*) FILTER (WHERE pib_mil_reais IS NULL),
               'pib_per_capita', count(*) FILTER (WHERE pib_per_capita IS NULL)
           ) AS nulos
    FROM gravado
) AS t
WHERE p.execucao_id IS NOT NULL;
