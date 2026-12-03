-- silver.dim_municipio a partir da resposta mais recente do IBGE Localidades (spec.md §3.3, §4 itens 2 e 5).
-- Roda depois de 03_dim_uf.sql (FK uf_id). Mesmas regras de 02_dim_regiao.sql.
-- municipio_id = lpad(id, 7, '0')::char(7). mesorregiao_id fica NULL quando a API não traz.
-- Município que some da API não é apagado: os fatos dependem dele pela FK.
-- atualizado_em só muda quando algum campo mudou.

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
    -- DISTINCT ON: um id repetido no payload quebraria o ON CONFLICT ("cannot affect row a second time").
    SELECT DISTINCT ON (lpad(m ->> 'municipio-id', 7, '0'))
           lpad(m ->> 'municipio-id', 7, '0')::char(7) AS municipio_id,
           m ->> 'municipio-nome'                      AS nome,
           (m ->> 'UF-id')::smallint                   AS uf_id,
           (m ->> 'mesorregiao-id')::integer           AS mesorregiao_id
    FROM ultima, jsonb_array_elements(ultima.payload) AS m
    ORDER BY lpad(m ->> 'municipio-id', 7, '0')
),
upsert AS (
    INSERT INTO silver.dim_municipio AS mu (municipio_id, nome, uf_id, mesorregiao_id)
    SELECT municipio_id, nome, uf_id, mesorregiao_id
    FROM novos
    ON CONFLICT (municipio_id) DO UPDATE
        SET nome           = EXCLUDED.nome,
            uf_id          = EXCLUDED.uf_id,
            mesorregiao_id = EXCLUDED.mesorregiao_id,
            atualizado_em  = now()
    WHERE (mu.nome, mu.uf_id, mu.mesorregiao_id)
          IS DISTINCT FROM (EXCLUDED.nome, EXCLUDED.uf_id, EXCLUDED.mesorregiao_id)
    RETURNING (xmax = 0) AS inserida  -- xmax = 0: linha nova; senão, atualizada
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas, duracao_ms)
SELECT p.execucao_id, 'silver', 'dim_municipio', 'sucesso', t.inseridas, t.atualizadas,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t
WHERE p.execucao_id IS NOT NULL;
