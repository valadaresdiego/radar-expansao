-- silver.dim_regiao a partir da resposta mais recente do IBGE Localidades (spec.md §3.3, §4 item 2).
-- Mais recente = ORDER BY coletado_em DESC, id DESC LIMIT 1 (o mesmo critério do coletor).
-- Upsert sem ruído (spec.md §4 item 9); linhas que somem da API não são apagadas.
-- Bronze vazia → nada a fazer. Com radar.execucao_id definido, grava a etapa (spec.md §11).

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
ultima AS (
    SELECT payload
    FROM bronze.ibge_localidades
    ORDER BY coletado_em DESC, id DESC
    LIMIT 1
),
novos AS (
    SELECT DISTINCT ON ((m ->> 'regiao-id')::smallint)
           (m ->> 'regiao-id')::smallint AS regiao_id,
           m ->> 'regiao-sigla'          AS sigla,
           m ->> 'regiao-nome'           AS nome
    FROM ultima, jsonb_array_elements(ultima.payload) AS m
    ORDER BY (m ->> 'regiao-id')::smallint
),
upsert AS (
    INSERT INTO silver.dim_regiao AS r (regiao_id, sigla, nome)
    SELECT regiao_id, sigla, nome
    FROM novos
    ON CONFLICT (regiao_id) DO UPDATE
        SET sigla = EXCLUDED.sigla,
            nome  = EXCLUDED.nome
    WHERE (r.sigla, r.nome) IS DISTINCT FROM (EXCLUDED.sigla, EXCLUDED.nome)
    RETURNING (xmax = 0) AS inserida  -- xmax = 0: linha nova; senão, atualizada
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas, duracao_ms)
SELECT p.execucao_id, 'silver', 'dim_regiao', 'sucesso', t.inseridas, t.atualizadas,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t
WHERE p.execucao_id IS NOT NULL;
