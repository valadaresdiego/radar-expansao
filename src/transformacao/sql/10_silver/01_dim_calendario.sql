-- silver.dim_calendario: uma linha por dia, de 2001-01-01 até 31/12 do ano seguinte ao atual
-- (spec.md §3.3). Gerado em SQL, sem fonte externa. Upsert sem ruído (spec.md §4 item 9);
-- dias antigos nunca são apagados.
-- nome_mes vem de um array, e não de to_char(..., 'TMMonth'), que depende do locale do servidor.
-- "Ano atual" = ano de radar.data_referencia (spec.md §4), que sem o parâmetro é current_date.
-- Com radar.execucao_id definido, grava a etapa em ops.execucao_etapa (spec.md §11).

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id,
           coalesce(nullif(current_setting('radar.data_referencia', true), '')::date, current_date) AS data_referencia
),
dias AS (
    SELECT d::date AS data
    FROM generate_series(
        date '2001-01-01',
        make_date(extract(year FROM (SELECT data_referencia FROM parametros))::int + 1, 12, 31),
        interval '1 day'
    ) AS d
),
novos AS (
    SELECT data,
           extract(year FROM data)::smallint    AS ano,
           extract(quarter FROM data)::smallint AS trimestre,
           extract(month FROM data)::smallint   AS mes,
           (ARRAY['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho',
                  'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'])
               [extract(month FROM data)::int]  AS nome_mes,
           date_trunc('month', data)::date      AS inicio_mes,
           extract(isodow FROM data)::smallint  AS dia_semana,
           extract(isodow FROM data) < 6        AS dia_util
    FROM dias
),
upsert AS (
    INSERT INTO silver.dim_calendario AS c
        (data, ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util)
    SELECT data, ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util
    FROM novos
    ON CONFLICT (data) DO UPDATE
        SET ano        = EXCLUDED.ano,
            trimestre  = EXCLUDED.trimestre,
            mes        = EXCLUDED.mes,
            nome_mes   = EXCLUDED.nome_mes,
            inicio_mes = EXCLUDED.inicio_mes,
            dia_semana = EXCLUDED.dia_semana,
            dia_util   = EXCLUDED.dia_util
    WHERE (c.ano, c.trimestre, c.mes, c.nome_mes, c.inicio_mes, c.dia_semana, c.dia_util)
          IS DISTINCT FROM
          (EXCLUDED.ano, EXCLUDED.trimestre, EXCLUDED.mes, EXCLUDED.nome_mes,
           EXCLUDED.inicio_mes, EXCLUDED.dia_semana, EXCLUDED.dia_util)
    RETURNING (xmax = 0) AS inserida  -- xmax = 0: linha nova; senão, atualizada
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas, duracao_ms)
SELECT p.execucao_id, 'silver', 'dim_calendario', 'sucesso', t.inseridas, t.atualizadas,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*) FILTER (WHERE inserida)::int     AS inseridas,
           count(*) FILTER (WHERE NOT inserida)::int AS atualizadas
    FROM upsert
) AS t
WHERE p.execucao_id IS NOT NULL;
