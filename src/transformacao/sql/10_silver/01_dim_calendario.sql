-- silver.dim_calendario: uma linha por dia, de 2001-01-01 até 31/12 do ano seguinte ao atual
-- (spec.md §3.3). Gerado em SQL, sem fonte externa. Upsert sem ruído (spec.md §4 item 9);
-- dias antigos nunca são apagados.
-- nome_mes vem de um array, e não de to_char(..., 'TMMonth'), que depende do locale do servidor.
-- "Ano atual" = ano de radar.data_referencia (spec.md §4), que sem o parâmetro é current_date.
-- Feriados nacionais (dias sem cotação do BCB): fixos + móveis a partir da Páscoa, calculada em SQL
-- (algoritmo de Meeus/Jones/Butcher), sem lista de anos. dia_util = segunda a sexta e feriado IS NULL.
-- Consciência Negra (20/nov) só vale a partir de 2024 (Lei 14.759/2023). Feriado em fim de semana
-- também é registrado. O upsert atualiza linhas antigas (calendário sem feriados) só se algo mudou.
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
anos AS (
    SELECT DISTINCT extract(year FROM data)::int AS ano FROM dias
),
-- Meeus/Jones/Butcher: a..m são as variáveis do algoritmo; divisões são inteiras.
pascoa_passos AS (
    SELECT ano, ano % 19 AS a, ano / 100 AS b, ano % 100 AS c FROM anos
),
pascoa_h AS (
    SELECT ano, a, b, c, b / 4 AS d, b % 4 AS e, (b + 8) / 25 AS f FROM pascoa_passos
),
pascoa_g AS (
    SELECT ano, a, b, c, d, e, (b - f + 1) / 3 AS g FROM pascoa_h
),
pascoa_hh AS (
    SELECT ano, a, c, e, (19 * a + b - d - g + 15) % 30 AS h FROM pascoa_g
),
pascoa_l AS (
    SELECT ano, a, h, (32 + 2 * e + 2 * (c / 4) - h - (c % 4)) % 7 AS l FROM pascoa_hh
),
pascoa AS (
    SELECT ano,
           make_date(ano, (h + l - 7 * m + 114) / 31, (h + l - 7 * m + 114) % 31 + 1) AS data
    FROM (SELECT ano, h, l, (a + 11 * h + 22 * l) / 451 AS m FROM pascoa_l) AS t
),
feriados AS (
    SELECT make_date(a.ano, f.mes, f.dia) AS data, f.nome
    FROM anos AS a
    CROSS JOIN (VALUES
        (1, 1, 'Confraternização Universal'),
        (4, 21, 'Tiradentes'),
        (5, 1, 'Dia do Trabalho'),
        (9, 7, 'Independência do Brasil'),
        (10, 12, 'Nossa Senhora Aparecida'),
        (11, 2, 'Finados'),
        (11, 15, 'Proclamação da República'),
        (12, 25, 'Natal')
    ) AS f (mes, dia, nome)
    UNION ALL
    SELECT make_date(ano, 11, 20), 'Consciência Negra' FROM anos WHERE ano >= 2024
    UNION ALL
    SELECT data - 48, 'Carnaval (segunda-feira)' FROM pascoa
    UNION ALL
    SELECT data - 47, 'Carnaval (terça-feira)' FROM pascoa
    UNION ALL
    SELECT data - 2, 'Sexta-feira Santa' FROM pascoa
    UNION ALL
    SELECT data + 60, 'Corpus Christi' FROM pascoa
),
novos AS (
    SELECT dias.data,
           extract(year FROM dias.data)::smallint    AS ano,
           extract(quarter FROM dias.data)::smallint AS trimestre,
           extract(month FROM dias.data)::smallint   AS mes,
           (ARRAY['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho',
                  'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'])
               [extract(month FROM dias.data)::int]  AS nome_mes,
           date_trunc('month', dias.data)::date      AS inicio_mes,
           extract(isodow FROM dias.data)::smallint  AS dia_semana,
           extract(isodow FROM dias.data) < 6 AND f.nome IS NULL AS dia_util,
           f.nome                               AS feriado
    FROM dias
    LEFT JOIN feriados AS f ON f.data = dias.data
),
upsert AS (
    INSERT INTO silver.dim_calendario AS c
        (data, ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util, feriado)
    SELECT data, ano, trimestre, mes, nome_mes, inicio_mes, dia_semana, dia_util, feriado
    FROM novos
    ON CONFLICT (data) DO UPDATE
        SET ano        = EXCLUDED.ano,
            trimestre  = EXCLUDED.trimestre,
            mes        = EXCLUDED.mes,
            nome_mes   = EXCLUDED.nome_mes,
            inicio_mes = EXCLUDED.inicio_mes,
            dia_semana = EXCLUDED.dia_semana,
            dia_util   = EXCLUDED.dia_util,
            feriado    = EXCLUDED.feriado
    WHERE (c.ano, c.trimestre, c.mes, c.nome_mes, c.inicio_mes, c.dia_semana, c.dia_util, c.feriado)
          IS DISTINCT FROM
          (EXCLUDED.ano, EXCLUDED.trimestre, EXCLUDED.mes, EXCLUDED.nome_mes,
           EXCLUDED.inicio_mes, EXCLUDED.dia_semana, EXCLUDED.dia_util, EXCLUDED.feriado)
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
