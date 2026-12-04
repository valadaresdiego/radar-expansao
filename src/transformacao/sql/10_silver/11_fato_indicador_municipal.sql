-- silver.fato_indicador_municipal a partir de bronze.ibge_agregados (spec.md §3.3, §4 itens 1 e 3 a 10).
-- Roda depois das dimensões (FKs em dim_municipio, dim_indicador e dim_calendario).
-- 1. Usa só a resposta mais recente de cada partição (desempate: coletado_em DESC, id DESC).
-- 3. Achata payload -> resultados -> series -> serie: uma linha por localidade + período + valor.
-- 4. Texto fora de ^-?\d+(\.\d+)?$ (-, .., ..., X, vazio) vira NULL, nunca zero.
--    A mesma regex está espelhada em src/transformacao/limpeza.py (tests/test_limpeza.py confere).
-- 4b. PIB negativo vira NULL (conta nos nulos do item 10).
-- 5. municipio_id = lpad(id, 7, '0'). Município fora de dim_municipio é descartado e contado.
-- 6. (agregado, variavel) -> indicador pelo join com dim_indicador (escopo municipal; o 7060 fica de fora).
-- 8. DISTINCT ON (municipio_id, ano, indicador): partições sobrepostas (carga completa x incremental,
--    fallback por mesorregião) ficam com a coleta mais recente.
-- 9. Upsert com IS DISTINCT FROM: linhas_atualizadas conta só revisões reais.
-- 10. nulos = nulos das linhas válidas, por indicador municipal (0 incluído).

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
particoes AS (
    SELECT DISTINCT ON (b.agregado, b.variavel, b.localidades, b.periodos)
           b.id, b.coletado_em, b.variavel, b.payload, i.indicador
    FROM bronze.ibge_agregados AS b
    JOIN silver.dim_indicador AS i
      ON i.agregado = b.agregado
     AND i.variavel = b.variavel
     AND i.escopo = 'municipal'
    ORDER BY b.agregado, b.variavel, b.localidades, b.periodos, b.coletado_em DESC, b.id DESC
),
achatado AS (
    SELECT p.indicador,
           lpad(s -> 'localidade' ->> 'id', 7, '0') AS municipio_id,
           kv.periodo::smallint                     AS ano,
           CASE WHEN kv.valor_txt ~ '^-?\d+(\.\d+)?$' THEN kv.valor_txt::numeric END AS valor,
           p.coletado_em,
           p.id                                     AS bronze_id
    FROM particoes AS p,
         jsonb_array_elements(p.payload)          AS v,
         jsonb_array_elements(v -> 'resultados')  AS r,
         jsonb_array_elements(r -> 'series')      AS s,
         jsonb_each_text(s -> 'serie')            AS kv(periodo, valor_txt)
    WHERE v ->> 'id' = p.variavel::text
),
unicos AS (
    SELECT DISTINCT ON (municipio_id, ano, indicador)
           municipio_id, ano, indicador, valor,
           EXISTS (
               SELECT 1 FROM silver.dim_municipio AS m WHERE m.municipio_id = a.municipio_id
           ) AS municipio_existe
    FROM achatado AS a
    ORDER BY municipio_id, ano, indicador, coletado_em DESC, bronze_id DESC
),
validos AS (
    -- 4b. PIB < 0 vira NULL (issue #67): o IBGE publica PIB municipal negativo em casos raros
    --     (Guamaré/RN, 2012); silver e gold não aceitam PIB negativo. A bronze guarda o original.
    SELECT municipio_id, ano, indicador,
           CASE WHEN indicador = 'pib' AND valor < 0 THEN NULL ELSE valor END AS valor
    FROM unicos
    WHERE municipio_existe
),
upsert AS (
    INSERT INTO silver.fato_indicador_municipal AS f (municipio_id, ano, indicador, valor)
    SELECT municipio_id::char(7), ano, indicador, valor
    FROM validos
    ON CONFLICT (municipio_id, ano, indicador) DO UPDATE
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
    WHERE i.escopo = 'municipal'
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas,
     linhas_descartadas, nulos, duracao_ms)
SELECT p.execucao_id, 'silver', 'fato_indicador_municipal', 'sucesso', t.inseridas, t.atualizadas,
       d.descartadas, nulos.por_indicador,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t
CROSS JOIN (
    SELECT count(*)::int AS descartadas FROM unicos WHERE NOT municipio_existe
) AS d
CROSS JOIN nulos
WHERE p.execucao_id IS NOT NULL;
