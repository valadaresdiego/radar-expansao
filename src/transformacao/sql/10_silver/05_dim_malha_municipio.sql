-- silver.dim_malha_municipio: geometria de cada município, da malha mais recente de cada UF
-- em bronze.ibge_malhas (spec.md §3.3, §4; issue #38).
-- Roda depois de 04_dim_municipio.sql (FK). A propriedade `codarea` da Feature é o código de 7 dígitos.
-- Feature sem geometria (objeto) é ignorada; código fora de dim_municipio é descartado e contado
-- (não quebra a FK). Município sem Feature simplesmente não tem linha. Bronze vazia → nada a fazer.
-- Upsert sem ruído: só conta como atualizada a linha cuja geometria mudou.

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
ultimas AS (
    SELECT DISTINCT ON (uf_id, qualidade, intrarregiao) payload
    FROM bronze.ibge_malhas
    ORDER BY uf_id, qualidade, intrarregiao, coletado_em DESC, id DESC
),
features AS (
    SELECT lpad(f -> 'properties' ->> 'codarea', 7, '0')::char(7) AS municipio_id,
           f -> 'geometry'                                        AS geometria
    FROM ultimas, jsonb_array_elements(ultimas.payload -> 'features') AS f
    WHERE jsonb_typeof(f -> 'geometry') = 'object'
      AND f -> 'properties' ->> 'codarea' IS NOT NULL
),
unicas AS (
    SELECT DISTINCT ON (municipio_id) municipio_id, geometria
    FROM features
    ORDER BY municipio_id
),
validas AS (
    SELECT u.municipio_id, u.geometria
    FROM unicas AS u
    JOIN silver.dim_municipio AS m USING (municipio_id)
),
upsert AS (
    INSERT INTO silver.dim_malha_municipio AS d (municipio_id, geometria)
    SELECT municipio_id, geometria FROM validas
    ON CONFLICT (municipio_id) DO UPDATE
        SET geometria = EXCLUDED.geometria, atualizado_em = now()
    WHERE d.geometria IS DISTINCT FROM EXCLUDED.geometria
    RETURNING (xmax = 0) AS inserida
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas, linhas_descartadas, duracao_ms)
SELECT p.execucao_id, 'silver', 'dim_malha_municipio', 'sucesso', t.inseridas, t.atualizadas,
       (SELECT count(*) FROM unicas)::int - (SELECT count(*) FROM validas)::int,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t
WHERE p.execucao_id IS NOT NULL;
