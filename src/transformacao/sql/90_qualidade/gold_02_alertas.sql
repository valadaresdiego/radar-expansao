-- Checagens NÃO bloqueantes da gold (spec.md §11): geram alerta na página Status e nunca
-- causam ROLLBACK nem deixam a execução 'parcial' (pipeline.reconstruir_gold só olha as bloqueantes).
--
-- Contrato (igual ao de gold_01_bloqueantes.sql): um único SELECT com as colunas
-- checagem, bloqueante, passou, detalhe. NÃO grava nada; o Python grava em ops.checagem_qualidade
-- depois do COMMIT/ROLLBACK. detalhe com até 500 caracteres.
--
--   indicadores_linhas_igual_dim  gold.indicadores_municipio tem uma linha por silver.dim_municipio
--   indicadores_cobertura_dados   dados_suficientes em >= 99,9% das linhas de indicadores_municipio
--   contexto_macro_sem_lacuna     nenhum mês faltando entre o primeiro e o último de contexto_macro
--   contexto_macro_mes_corrente   existe a linha do mês de radar.data_referencia
--   contexto_macro_selic_atual    selic_meta não nula no último mês
--   termometro_sinal_coerente     sinal NULL <=> variacao NULL; favoravel => variacao < 0;
--                                 desfavoravel => variacao > 0 (só o sinal, sem repetir os limiares
--                                 de 20_gold/04_termometro.sql; o limite exato é testado lá)
--   termometro_datas_proximas     data_referencia dos sinais com no máximo 80 dias de diferença
--
-- "Hoje" = radar.data_referencia (spec.md §4); sem o parâmetro, current_date.
-- Dado ausente reprova a checagem que o inspeciona (tabela vazia, sinal sem data): sem dado não há
-- como afirmar que está tudo certo.

WITH
-- constantes de calibração (documentadas no spec.md §11)
limites (cobertura_min_milesimos, defasagem_max_dias) AS (
    VALUES (999, 80)
),
ref AS (
    SELECT date_trunc('month', coalesce(nullif(current_setting('radar.data_referencia', true), '')::date,
                                        current_date))::date AS mes_corrente
),
-- 1 e 2. indicadores_municipio. Denominador da cobertura = TODAS as linhas da gold (municípios sem
-- dados por motivo legítimo, como 5101837, contam contra: 1 em 5.570 dá 99,98%, acima de 99,9%).
ind AS (
    SELECT count(*) AS linhas,
           count(*) FILTER (WHERE dados_suficientes) AS suficientes,
           (SELECT count(*) FROM silver.dim_municipio) AS municipios
    FROM gold.indicadores_municipio
),
sem_dados AS (
    SELECT array_to_string((array_agg(municipio_id ORDER BY municipio_id))[1:5], ', ')
           || CASE WHEN count(*) > 5 THEN ' (+' || (count(*) - 5) || ')' ELSE '' END AS itens
    FROM gold.indicadores_municipio
    WHERE NOT dados_suficientes
),
-- 3. contexto_macro
macro AS (
    SELECT count(*) AS linhas, min(mes) AS primeiro, max(mes) AS ultimo FROM gold.contexto_macro
),
meses_faltando AS (
    SELECT g.mes::date AS mes
    FROM macro AS m
    CROSS JOIN LATERAL generate_series(m.primeiro, m.ultimo, interval '1 month') AS g(mes)
    WHERE NOT EXISTS (SELECT 1 FROM gold.contexto_macro AS c WHERE c.mes = g.mes::date)
),
selic_ultimo AS (
    SELECT c.selic_meta FROM gold.contexto_macro AS c JOIN macro AS m ON c.mes = m.ultimo
),
-- 4. termômetro
sinais AS (
    SELECT indicador, sinal, variacao, data_referencia FROM gold.termometro_sinal
),
sinal_incoerente AS (
    SELECT indicador || ' (sinal ' || coalesce(sinal, 'NULL') || ', variacao ' || coalesce(variacao::text, 'NULL') || ')' AS item
    FROM sinais
    WHERE (sinal IS NULL) <> (variacao IS NULL)
       OR (sinal = 'favoravel'    AND variacao >= 0)
       OR (sinal = 'desfavoravel' AND variacao <= 0)
),
datas AS (
    SELECT count(*) AS sinais,
           count(data_referencia) AS com_data,
           max(data_referencia) AS mais_recente,
           min(data_referencia) AS mais_antiga,
           max(data_referencia) - min(data_referencia) AS dias,
           string_agg(indicador || ' ' || coalesce(data_referencia::text, 'sem data'), ', ' ORDER BY indicador) AS lista
    FROM sinais
)
SELECT 'indicadores_linhas_igual_dim' AS checagem,
       false AS bloqueante,
       i.municipios > 0 AND i.linhas = i.municipios AS passou,
       left(CASE WHEN i.municipios = 0 THEN 'silver.dim_municipio vazia'
                 ELSE 'gold.indicadores_municipio tem ' || i.linhas || ' linha(s); silver.dim_municipio tem ' || i.municipios
            END, 500) AS detalhe
FROM ind AS i
UNION ALL
SELECT 'indicadores_cobertura_dados', false,
       i.linhas > 0 AND i.suficientes * 1000 >= i.linhas * l.cobertura_min_milesimos,
       left(CASE WHEN i.linhas = 0 THEN 'gold.indicadores_municipio vazia'
                 ELSE i.suficientes || ' de ' || i.linhas || ' municípios com dados_suficientes ('
                      || replace(round(i.suficientes * 100.0 / i.linhas, 2)::text, '.', ',') || '%; mínimo '
                      || replace((l.cobertura_min_milesimos / 10.0)::numeric(5,1)::text, '.', ',') || '%)'
                      || CASE WHEN i.suficientes < i.linhas
                              THEN '; sem dados: ' || (SELECT itens FROM sem_dados) ELSE '' END
            END, 500)
FROM ind AS i CROSS JOIN limites AS l
UNION ALL
SELECT 'contexto_macro_sem_lacuna', false,
       m.linhas > 0 AND NOT EXISTS (SELECT 1 FROM meses_faltando),
       left(CASE WHEN m.linhas = 0 THEN 'gold.contexto_macro vazia'
                 WHEN EXISTS (SELECT 1 FROM meses_faltando)
                     THEN 'meses faltando entre ' || m.primeiro || ' e ' || m.ultimo || ': '
                          || (SELECT array_to_string((array_agg(mes ORDER BY mes))[1:12], ', ')
                                     || CASE WHEN count(*) > 12 THEN ' (+' || (count(*) - 12) || ')' ELSE '' END
                              FROM meses_faltando)
                 ELSE m.linhas || ' meses seguidos, de ' || m.primeiro || ' a ' || m.ultimo
            END, 500)
FROM macro AS m
UNION ALL
SELECT 'contexto_macro_mes_corrente', false,
       EXISTS (SELECT 1 FROM gold.contexto_macro AS c WHERE c.mes = r.mes_corrente),
       'mês corrente ' || r.mes_corrente || '; último mês de contexto_macro: ' || coalesce(m.ultimo::text, 'nenhum (tabela vazia)')
FROM ref AS r CROSS JOIN macro AS m
UNION ALL
SELECT 'contexto_macro_selic_atual', false,
       m.linhas > 0 AND (SELECT selic_meta IS NOT NULL FROM selic_ultimo),
       left(CASE WHEN m.linhas = 0 THEN 'gold.contexto_macro vazia'
                 ELSE 'selic_meta em ' || m.ultimo || ': ' || coalesce((SELECT selic_meta::text FROM selic_ultimo), 'NULL')
            END, 500)
FROM macro AS m
UNION ALL
SELECT 'termometro_sinal_coerente', false,
       (SELECT count(*) FROM sinais) > 0 AND (SELECT count(*) FROM sinal_incoerente) = 0,
       left(CASE WHEN (SELECT count(*) FROM sinais) = 0 THEN 'gold.termometro_sinal vazia'
                 WHEN (SELECT count(*) FROM sinal_incoerente) = 0
                     THEN (SELECT count(*) FROM sinais) || ' sinais coerentes com a variação'
                 ELSE 'sinal incoerente com a variação: '
                      || (SELECT string_agg(item, '; ' ORDER BY item) FROM sinal_incoerente)
            END, 500)
UNION ALL
SELECT 'termometro_datas_proximas', false,
       d.sinais > 0 AND d.com_data = d.sinais AND d.dias <= l.defasagem_max_dias,
       left(CASE WHEN d.sinais = 0 THEN 'gold.termometro_sinal vazia'
                 WHEN d.com_data < d.sinais THEN 'sinal sem data_referencia: ' || d.lista
                 ELSE 'diferença de ' || d.dias || ' dia(s) entre ' || d.mais_antiga || ' e ' || d.mais_recente
                      || ' (máximo ' || l.defasagem_max_dias || '): ' || d.lista
            END, 500)
FROM datas AS d CROSS JOIN limites AS l;
