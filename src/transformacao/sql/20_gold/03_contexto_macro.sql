-- gold.contexto_macro: uma linha por mês, agregando silver.fato_indicador_macro por
-- dim_calendario.inicio_mes (spec.md §3.4, §5.7). Gold é reconstruída: TRUNCATE + INSERT (§1.3).
-- Meses sem buracos, do primeiro mês com dado macro até o mês corrente (nenhum ano fixo).
-- Sem fatos macro, a tabela fica vazia.
-- selic_meta = último valor não nulo do mês; dolar_fim_mes = valor do último dia útil com cotação
-- não nula; dolar_media = média das cotações não nulas; IPCA = valor do mês (data = dia 1).
-- Mês sem valor vira NULL, nunca zero. Indicadores pelo nome (chaves de dim_indicador).
-- "Mês corrente" = mês de radar.data_referencia (spec.md §4); sem o parâmetro, current_date.
-- Com radar.execucao_id definido, grava a etapa em ops.execucao_etapa (spec.md §11).

TRUNCATE gold.contexto_macro;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id,
           coalesce(nullif(current_setting('radar.data_referencia', true), '')::date, current_date) AS data_referencia
),
fatos AS (
    SELECT c.inicio_mes, c.dia_util, f.indicador, f.data, f.valor
    FROM silver.fato_indicador_macro AS f
    JOIN silver.dim_calendario AS c ON c.data = f.data
),
meses AS (
    SELECT DISTINCT c.inicio_mes AS mes
    FROM silver.dim_calendario AS c
    WHERE c.inicio_mes BETWEEN (SELECT min(inicio_mes) FROM fatos)
                           AND date_trunc('month', (SELECT data_referencia FROM parametros))::date
),
selic AS (
    SELECT DISTINCT ON (inicio_mes) inicio_mes, valor
    FROM fatos
    WHERE indicador = 'selic_meta' AND valor IS NOT NULL
    ORDER BY inicio_mes, data DESC
),
dolar_fim AS (
    SELECT DISTINCT ON (inicio_mes) inicio_mes, valor
    FROM fatos
    WHERE indicador = 'dolar' AND dia_util AND valor IS NOT NULL
    ORDER BY inicio_mes, data DESC
),
dolar_med AS (
    SELECT inicio_mes, avg(valor) AS valor
    FROM fatos
    WHERE indicador = 'dolar' AND valor IS NOT NULL
    GROUP BY inicio_mes
),
ipca AS (
    SELECT inicio_mes,
           max(valor) FILTER (WHERE indicador = 'ipca_mensal') AS ipca_mensal,
           max(valor) FILTER (WHERE indicador = 'ipca_12m')    AS ipca_12m
    FROM fatos
    WHERE indicador IN ('ipca_mensal', 'ipca_12m') AND data = inicio_mes
    GROUP BY inicio_mes
),
gravadas AS (
    INSERT INTO gold.contexto_macro
        (mes, selic_meta, dolar_fim_mes, dolar_media, ipca_mensal, ipca_12m)
    SELECT m.mes, s.valor, df.valor, dm.valor, i.ipca_mensal, i.ipca_12m
    FROM meses AS m
    LEFT JOIN selic     AS s  ON s.inicio_mes  = m.mes
    LEFT JOIN dolar_fim AS df ON df.inicio_mes = m.mes
    LEFT JOIN dolar_med AS dm ON dm.inicio_mes = m.mes
    LEFT JOIN ipca      AS i  ON i.inicio_mes  = m.mes
    RETURNING *
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, nulos, duracao_ms)
SELECT p.execucao_id, 'gold', 'contexto_macro', 'sucesso', count(g.mes)::int,
       jsonb_build_object(
           'selic_meta',    count(*) FILTER (WHERE g.mes IS NOT NULL AND g.selic_meta IS NULL),
           'dolar_fim_mes', count(*) FILTER (WHERE g.mes IS NOT NULL AND g.dolar_fim_mes IS NULL),
           'dolar_media',   count(*) FILTER (WHERE g.mes IS NOT NULL AND g.dolar_media IS NULL),
           'ipca_mensal',   count(*) FILTER (WHERE g.mes IS NOT NULL AND g.ipca_mensal IS NULL),
           'ipca_12m',      count(*) FILTER (WHERE g.mes IS NOT NULL AND g.ipca_12m IS NULL)
       ),
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
LEFT JOIN gravadas AS g ON true
WHERE p.execucao_id IS NOT NULL
GROUP BY p.execucao_id;
