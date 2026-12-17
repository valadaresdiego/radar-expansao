-- silver.dim_uf a partir da resposta mais recente do IBGE Localidades (spec.md §3.3, §4 item 2).
-- Roda depois de 02_dim_regiao.sql (FK regiao_id). Mesmas regras de 02_dim_regiao.sql.

WITH ultima AS (
    SELECT payload
    FROM bronze.ibge_localidades
    ORDER BY coletado_em DESC, id DESC
    LIMIT 1
),
novos AS (
    SELECT DISTINCT ON ((m ->> 'UF-id')::smallint)
           (m ->> 'UF-id')::smallint     AS uf_id,
           m ->> 'UF-sigla'              AS sigla,
           m ->> 'UF-nome'               AS nome,
           (m ->> 'regiao-id')::smallint AS regiao_id
    FROM ultima, jsonb_array_elements(ultima.payload) AS m
    ORDER BY (m ->> 'UF-id')::smallint
),
upsert AS (
    INSERT INTO silver.dim_uf AS u (uf_id, sigla, nome, regiao_id)
    SELECT uf_id, sigla, nome, regiao_id
    FROM novos
    ON CONFLICT (uf_id) DO UPDATE
        SET sigla     = EXCLUDED.sigla,
            nome      = EXCLUDED.nome,
            regiao_id = EXCLUDED.regiao_id
    WHERE (u.sigla, u.nome, u.regiao_id)
          IS DISTINCT FROM (EXCLUDED.sigla, EXCLUDED.nome, EXCLUDED.regiao_id)
    RETURNING (xmax = 0) AS inserida  -- xmax = 0: linha nova; senão, atualizada
)
-- Métricas da etapa: o runner as grava em ops.execucao_etapa (spec.md §4).
SELECT 'dim_uf' AS tabela,
       t.inseridas AS linhas_inseridas,
       t.atualizadas AS linhas_atualizadas
FROM (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t;
