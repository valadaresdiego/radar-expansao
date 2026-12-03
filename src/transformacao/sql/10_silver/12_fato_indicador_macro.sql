-- silver.fato_indicador_macro a partir de bronze.ibge_agregados (IPCA) e bronze.bcb_sgs (Selic, dólar)
-- (spec.md §3.3, §4 itens 1, 3, 4, 6 a 10).
-- Roda depois de 11_ (ordem alfabética) e das dimensões (FKs em dim_indicador e dim_calendario).
-- 1. Usa só a resposta mais recente de cada partição (desempate: coletado_em DESC, id DESC).
-- 3. IPCA: achata payload -> resultados -> series -> serie; data = to_date(periodo, 'YYYYMM') (dia 1).
--    A localidade (Brasil) não entra na chave. O filtro de classificação (315[7169], índice geral)
--    é da coleta (§2.2); a silver não o reaplica.
-- 4. Mesma regex do 11_ (espelhada em src/transformacao/limpeza.py): o que não casa vira NULL, nunca zero.
-- 6/7. (agregado, variavel) e serie_sgs -> indicador pelo join com dim_indicador (escopo macro);
--    nenhum código de fonte fixo neste arquivo.
-- 8. DISTINCT ON (indicador, data): janelas sobrepostas do BCB ficam com a coleta mais recente.
--    Data fora de dim_calendario é descartada e contada.
-- 9. Upsert com IS DISTINCT FROM: linhas_atualizadas conta só revisões reais.
-- 10. nulos = nulos das linhas válidas, por indicador macro (0 incluído).

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
particoes_ibge AS (
    SELECT DISTINCT ON (b.agregado, b.variavel, b.localidades, b.periodos)
           b.id, b.coletado_em, b.variavel, b.payload, i.indicador
    FROM bronze.ibge_agregados AS b
    JOIN silver.dim_indicador AS i
      ON i.agregado = b.agregado
     AND i.variavel = b.variavel
     AND i.escopo = 'macro'
     AND i.fonte = 'IBGE'
    ORDER BY b.agregado, b.variavel, b.localidades, b.periodos, b.coletado_em DESC, b.id DESC
),
achatado_ibge AS (
    SELECT p.indicador,
           to_date(kv.periodo, 'YYYYMM') AS data,
           CASE WHEN kv.valor_txt ~ '^-?\d+(\.\d+)?$' THEN kv.valor_txt::numeric END AS valor,
           p.coletado_em,
           p.id                          AS bronze_id
    FROM particoes_ibge AS p,
         jsonb_array_elements(p.payload)          AS v,
         jsonb_array_elements(v -> 'resultados')  AS r,
         jsonb_array_elements(r -> 'series')      AS s,
         jsonb_each_text(s -> 'serie')            AS kv(periodo, valor_txt)
    WHERE v ->> 'id' = p.variavel::text
),
particoes_bcb AS (
    SELECT DISTINCT ON (b.serie_codigo, b.data_inicial, b.data_final)
           b.id, b.coletado_em, b.payload, i.indicador
    FROM bronze.bcb_sgs AS b
    JOIN silver.dim_indicador AS i
      ON i.serie_sgs = b.serie_codigo
     AND i.escopo = 'macro'
     AND i.fonte = 'BCB'
    ORDER BY b.serie_codigo, b.data_inicial, b.data_final, b.coletado_em DESC, b.id DESC
),
achatado_bcb AS (
    SELECT p.indicador,
           to_date(e ->> 'data', 'DD/MM/YYYY') AS data,
           CASE WHEN e ->> 'valor' ~ '^-?\d+(\.\d+)?$' THEN (e ->> 'valor')::numeric END AS valor,
           p.coletado_em,
           p.id                                AS bronze_id
    FROM particoes_bcb AS p,
         jsonb_array_elements(p.payload) AS e
),
todos AS (
    SELECT * FROM achatado_ibge
    UNION ALL
    SELECT * FROM achatado_bcb
),
unicos AS (
    SELECT DISTINCT ON (t.indicador, t.data)
           t.indicador, t.data, t.valor,
           EXISTS (
               SELECT 1 FROM silver.dim_calendario AS c WHERE c.data = t.data
           ) AS data_existe
    FROM todos AS t
    ORDER BY t.indicador, t.data, t.coletado_em DESC, t.bronze_id DESC
),
validos AS (
    SELECT indicador, data, valor FROM unicos WHERE data_existe
),
upsert AS (
    INSERT INTO silver.fato_indicador_macro AS f (indicador, data, valor)
    SELECT indicador, data, valor
    FROM validos
    ON CONFLICT (indicador, data) DO UPDATE
        SET valor         = EXCLUDED.valor,
            atualizado_em = now()
    WHERE f.valor IS DISTINCT FROM EXCLUDED.valor
    RETURNING (xmax = 0) AS inserida  -- xmax = 0: linha nova; senão, atualizada
),
nulos AS (
    SELECT jsonb_object_agg(i.indicador, coalesce(n.qtd, 0) ORDER BY i.indicador) AS por_indicador
    FROM silver.dim_indicador AS i
    LEFT JOIN (
        SELECT indicador, count(*) FILTER (WHERE valor IS NULL)::int AS qtd
        FROM validos
        GROUP BY indicador
    ) AS n USING (indicador)
    WHERE i.escopo = 'macro'
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas,
     linhas_descartadas, nulos, duracao_ms)
SELECT p.execucao_id, 'silver', 'fato_indicador_macro', 'sucesso', t.inseridas, t.atualizadas,
       d.descartadas, nulos.por_indicador,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t
CROSS JOIN (
    SELECT count(*)::int AS descartadas FROM unicos WHERE NOT data_existe
) AS d
CROSS JOIN nulos
WHERE p.execucao_id IS NOT NULL;
