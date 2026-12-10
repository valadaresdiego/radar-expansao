-- Análise (NÃO executada pelo runner): calibração dos limiares do termômetro (issues #23 e #61, spec.md §5.6, §14).
-- Recalcula, mês a mês, os 3 sinais e o veredito com a MESMA regra de 20_gold/04_termometro.sql,
-- tomando o último dia de cada mês como "hoje": data_atual = maior data <= fim do mês com valor não nulo;
-- base = último valor não nulo com data <= data_atual - intervalo; comparação em numeric exato,
-- limites inclusivos, e IPCA acima do teto nunca favorável. Selic e dólar desde 2019-01; IPCA desde 2020-01 (sem dado antes: sinal NULL).
-- Limitação: o IPCA do mês M entra já no fim de M, embora o IBGE o divulgue só por volta do dia 10 de M+1.
-- Uso: psql "$TEST_DB_URL" -f src/transformacao/analise/calibracao_termometro.sql  (banco com a silver carregada)
-- Parte 1: tabela mês × sinais × veredito. Parte 2: sensibilidade a limiares alternativos.
-- Parte 3: regras para o nível do IPCA, comparadas (issue #61).
-- Para testar outro limiar na Parte 1, edite o VALUES 'limiares' (mesmo formato do 04_termometro.sql).

CREATE TEMP VIEW variacao_mensal AS
WITH limiares (indicador, indicador_fonte, comparacao, meses) AS (
    VALUES ('selic', 'selic_meta', 'dif', 12), ('ipca_12m', 'ipca_12m', 'dif', 3), ('dolar', 'dolar', 'pct', 12)
),
meses AS (
    SELECT m::date AS mes, (m + interval '1 month - 1 day')::date AS fim_mes
    FROM generate_series('2019-01-01'::date, date_trunc('month', current_date), interval '1 month') AS m
),
pontos AS (
    SELECT me.mes, l.indicador, l.comparacao, a.valor AS valor_atual, b.valor AS valor_base
    FROM meses AS me
    CROSS JOIN limiares AS l
    LEFT JOIN LATERAL (
        SELECT f.data, f.valor FROM silver.fato_indicador_macro AS f
        WHERE f.indicador = l.indicador_fonte AND f.valor IS NOT NULL AND f.data <= me.fim_mes
        ORDER BY f.data DESC LIMIT 1
    ) AS a ON true
    LEFT JOIN LATERAL (
        SELECT f.valor FROM silver.fato_indicador_macro AS f
        WHERE f.indicador = l.indicador_fonte AND f.valor IS NOT NULL
          AND f.data <= (a.data - make_interval(months => l.meses))::date
        ORDER BY f.data DESC LIMIT 1
    ) AS b ON a.data IS NOT NULL
)
SELECT p.mes, p.indicador, p.valor_atual,
       CASE WHEN p.valor_base IS NULL THEN NULL
            WHEN p.comparacao = 'dif' THEN p.valor_atual - p.valor_base
            WHEN p.valor_base <> 0    THEN (p.valor_atual / p.valor_base - 1) * 100 END AS variacao
FROM pontos AS p;

-- Parte 1: mês × sinais × veredito (limiares atuais)
WITH limiares (indicador, limite_favoravel, limite_desfavoravel, teto_favoravel) AS (
    VALUES ('selic', -0.50::numeric, 0.50::numeric, NULL::numeric),
           ('ipca_12m', -0.25::numeric, 0.25::numeric, 4.50::numeric),
           ('dolar', -5::numeric, 10::numeric, NULL::numeric)
),
sinais AS (
    SELECT v.*,
           CASE WHEN v.variacao IS NULL                  THEN NULL
                WHEN v.variacao >= l.limite_desfavoravel THEN 'desfavoravel'
                WHEN v.valor_atual > l.teto_favoravel    THEN 'neutro'
                WHEN v.variacao <= l.limite_favoravel    THEN 'favoravel'
                ELSE 'neutro' END AS sinal
    FROM variacao_mensal AS v
    JOIN limiares AS l USING (indicador)
),
mensal AS (
    SELECT s.mes,
           max(s.valor_atual) FILTER (WHERE s.indicador = 'selic')    AS selic,
           round(max(s.variacao) FILTER (WHERE s.indicador = 'selic'), 2)    AS selic_var_pp,
           max(s.sinal)       FILTER (WHERE s.indicador = 'selic')    AS selic_sinal,
           max(s.valor_atual) FILTER (WHERE s.indicador = 'ipca_12m') AS ipca_12m,
           round(max(s.variacao) FILTER (WHERE s.indicador = 'ipca_12m'), 2) AS ipca_var_pp,
           max(s.sinal)       FILTER (WHERE s.indicador = 'ipca_12m') AS ipca_sinal,
           round(max(s.valor_atual) FILTER (WHERE s.indicador = 'dolar'), 4) AS dolar,
           round(max(s.variacao) FILTER (WHERE s.indicador = 'dolar'), 1)    AS dolar_var_pct,
           max(s.sinal)       FILTER (WHERE s.indicador = 'dolar')    AS dolar_sinal,
           count(*) FILTER (WHERE s.sinal = 'favoravel')::int         AS fav,
           count(*) FILTER (WHERE s.sinal = 'desfavoravel')::int      AS desf
    FROM sinais AS s
    GROUP BY s.mes
)
SELECT to_char(mes, 'YYYY-MM') AS mes,
       selic, selic_var_pp, selic_sinal,
       ipca_12m, ipca_var_pp, ipca_sinal,
       dolar, dolar_var_pct, dolar_sinal,
       fav, desf,
       CASE WHEN fav >= 2 AND desf = 0 THEN 'Expandir agora'
            WHEN desf >= 2             THEN 'Esperar'
            ELSE 'Expandir com cautela' END AS veredito
FROM mensal
ORDER BY mes;

-- Parte 2: sensibilidade. Por indicador e par de limiares alternativos: meses com sinal e % favorável /
-- neutro / desfavorável, e quantas vezes o sinal troca de um mês para o seguinte (oscilação).
-- Olha só a variação: o teto do IPCA fica de fora (é o assunto da Parte 3).
WITH candidatos (indicador, lim_fav, lim_desf) AS (
    VALUES ('selic', -0.25::numeric, 0.25::numeric), ('selic', -0.50, 0.50), ('selic', -1.00, 1.00),
           ('ipca_12m', -0.10, 0.10), ('ipca_12m', -0.25, 0.25), ('ipca_12m', -0.50, 0.50),
           ('dolar', -5, 10), ('dolar', -5, 5), ('dolar', -10, 10), ('dolar', -10, 15), ('dolar', -5, 15)
),
cls AS (
    SELECT c.indicador, c.lim_fav, c.lim_desf, v.mes,
           CASE WHEN v.variacao <= c.lim_fav THEN 'F' WHEN v.variacao >= c.lim_desf THEN 'D' ELSE 'N' END AS s
    FROM candidatos AS c
    JOIN variacao_mensal AS v USING (indicador)
    WHERE v.variacao IS NOT NULL
),
trocas AS (
    SELECT *, (s IS DISTINCT FROM lag(s) OVER (PARTITION BY indicador, lim_fav, lim_desf ORDER BY mes)
               AND lag(s) OVER (PARTITION BY indicador, lim_fav, lim_desf ORDER BY mes) IS NOT NULL) AS trocou
    FROM cls
)
SELECT indicador, lim_fav, lim_desf, count(*) AS meses,
       round(100.0 * count(*) FILTER (WHERE s = 'F') / count(*), 0) AS pct_fav,
       round(100.0 * count(*) FILTER (WHERE s = 'N') / count(*), 0) AS pct_neutro,
       round(100.0 * count(*) FILTER (WHERE s = 'D') / count(*), 0) AS pct_desf,
       count(*) FILTER (WHERE trocou) AS trocas_de_sinal
FROM trocas
GROUP BY indicador, lim_fav, lim_desf
ORDER BY indicador, lim_fav DESC, lim_desf;

-- Parte 3: o nível do IPCA no sinal (issue #61), do primeiro mês com IPCA de 12 meses em diante.
--   A = só a variação (regra até a #61); B = acima de 4,5% nunca favorável (regra atual);
--   C = acima do teto da meta de cada ano, sempre desfavorável.
-- Meta anual: BCB, série SGS 13521; teto = meta + 1,5 p.p. (a tolerância de 2020 em diante).
WITH metas (ano, meta) AS (
    VALUES (2020, 4.00::numeric), (2021, 3.75), (2022, 3.50), (2023, 3.25), (2024, 3.00)
),
base AS (
    SELECT v.*,
           (SELECT m.meta + 1.5 FROM metas AS m WHERE m.ano <= extract(year FROM v.mes)
             ORDER BY m.ano DESC LIMIT 1) AS teto_ano,
           CASE v.indicador
               WHEN 'selic'    THEN CASE WHEN v.variacao <= -0.50 THEN 'F' WHEN v.variacao >= 0.50 THEN 'D' WHEN v.variacao IS NOT NULL THEN 'N' END
               WHEN 'ipca_12m' THEN CASE WHEN v.variacao <= -0.25 THEN 'F' WHEN v.variacao >= 0.25 THEN 'D' WHEN v.variacao IS NOT NULL THEN 'N' END
               ELSE                 CASE WHEN v.variacao <= -5    THEN 'F' WHEN v.variacao >= 10   THEN 'D' WHEN v.variacao IS NOT NULL THEN 'N' END
           END AS s
    FROM variacao_mensal AS v
    WHERE v.mes >= (SELECT min(mes) FROM variacao_mensal WHERE indicador = 'ipca_12m' AND valor_atual IS NOT NULL)
),
por_regra AS (
    SELECT r.regra, b.mes, b.indicador,
           CASE WHEN b.indicador <> 'ipca_12m' OR b.s IS NULL               THEN b.s
                WHEN r.regra = 'B' AND b.s = 'F' AND b.valor_atual > 4.5    THEN 'N'
                WHEN r.regra = 'C' AND b.valor_atual > b.teto_ano           THEN 'D'
                ELSE b.s END AS s
    FROM base AS b
    CROSS JOIN (VALUES ('A'), ('B'), ('C')) AS r (regra)
),
mensal AS (
    SELECT regra, mes, max(s) FILTER (WHERE indicador = 'ipca_12m') AS ipca,
           CASE WHEN count(*) FILTER (WHERE s = 'F') >= 2 AND count(*) FILTER (WHERE s = 'D') = 0 THEN 'Expandir agora'
                WHEN count(*) FILTER (WHERE s = 'D') >= 2                                         THEN 'Esperar'
                ELSE 'Expandir com cautela' END AS veredito
    FROM por_regra
    GROUP BY regra, mes
)
SELECT m.regra, count(*) AS meses,
       count(*) FILTER (WHERE m.ipca = 'F') AS ipca_fav,
       count(*) FILTER (WHERE m.ipca = 'N') AS ipca_neutro,
       count(*) FILTER (WHERE m.ipca = 'D') AS ipca_desf,
       count(*) FILTER (WHERE m.ipca IS DISTINCT FROM a.ipca)         AS sinais_que_mudam,
       count(*) FILTER (WHERE m.veredito = 'Expandir agora')          AS expandir_agora,
       count(*) FILTER (WHERE m.veredito = 'Expandir com cautela')    AS com_cautela,
       count(*) FILTER (WHERE m.veredito = 'Esperar')                 AS esperar,
       count(*) FILTER (WHERE m.veredito <> a.veredito)               AS vereditos_que_mudam,
       string_agg(to_char(m.mes, 'YYYY-MM'), ', ' ORDER BY m.mes) FILTER (WHERE m.veredito <> a.veredito) AS meses_que_mudam
FROM mensal AS m
JOIN mensal AS a ON a.mes = m.mes AND a.regra = 'A'
GROUP BY m.regra
ORDER BY m.regra;
