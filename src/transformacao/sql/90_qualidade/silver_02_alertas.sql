-- Checagens NÃO bloqueantes da silver (spec.md §6.4, §11): geram alerta na página Status e não
-- impedem a gold. Uma linha por checagem em ops.checagem_qualidade (bloqueante = false):
--   cobertura_populacao (silver), serie_bcb_sem_lacuna (silver), ipca_sem_mes_faltando (silver),
--   particao_municipios_completos (bronze: a validação por partição é da bronze, §3.5).
-- "Hoje" = radar.data_referencia (spec.md §4); sem o parâmetro, current_date.
-- Sem radar.execucao_id definido nada é gravado. Nenhum código de fonte nem de município fixo no SQL.
-- Dado ausente (silver sem população, série sem observação, bronze sem partições) FALHA a checagem:
-- sem dado não há como afirmar que está tudo certo.

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id,
           coalesce(nullif(current_setting('radar.data_referencia', true), '')::date, current_date) AS data_referencia
),
-- 1. Cobertura: municípios com população estimada no último ano >= 99,9% de dim_municipio.
ano_pop AS (
    SELECT max(ano) AS ano FROM silver.fato_indicador_municipal WHERE indicador = 'populacao_estimada'
),
cobertura AS (
    SELECT a.ano,
           (SELECT count(*) FROM silver.dim_municipio) AS total,
           (SELECT count(DISTINCT f.municipio_id)
            FROM silver.fato_indicador_municipal AS f
            WHERE f.indicador = 'populacao_estimada' AND f.ano = a.ano AND f.valor IS NOT NULL) AS com_populacao
    FROM ano_pop AS a
),
-- 2. Séries diárias do BCB: no último ano (até hoje), nenhum intervalo entre duas observações
--    (ou entre a última e hoje) com mais de 5 dias úteis sem dado. Dia útil = dim_calendario.dia_util.
series AS (
    SELECT indicador FROM silver.dim_indicador WHERE serie_sgs IS NOT NULL AND periodicidade = 'diaria'
),
pontos AS (
    SELECT f.indicador, f.data
    FROM silver.fato_indicador_macro AS f
    JOIN series AS s USING (indicador)
    WHERE f.valor IS NOT NULL AND f.data <= (SELECT data_referencia FROM parametros)
    UNION ALL
    SELECT indicador, (SELECT data_referencia FROM parametros) FROM series  -- ponta final: a última observação até hoje
),
intervalos AS (
    SELECT indicador, data, lag(data) OVER (PARTITION BY indicador ORDER BY data) AS anterior
    FROM pontos
),
lacunas AS (
    SELECT i.indicador, i.anterior, i.data,
           (SELECT count(*) FROM silver.dim_calendario AS c
            WHERE c.dia_util AND c.data > i.anterior AND c.data < i.data) AS dias_uteis
    FROM intervalos AS i
    WHERE i.anterior IS NOT NULL
      AND i.data > (SELECT data_referencia FROM parametros) - INTERVAL '1 year'
),
por_serie AS (
    SELECT s.indicador, max(l.dias_uteis) AS maior_lacuna,
           (array_agg(l.anterior || ' a ' || l.data ORDER BY l.dias_uteis DESC))[1] AS onde
    FROM series AS s
    LEFT JOIN lacunas AS l USING (indicador)
    GROUP BY s.indicador
),
-- 3. IPCA (indicadores macro mensais): nenhum mês faltando de data_inicio_carga até o último mês divulgado.
mensais AS (
    SELECT i.indicador, date_trunc('month', i.data_inicio_carga)::date AS inicio,
           (SELECT max(f.data) FROM silver.fato_indicador_macro AS f WHERE f.indicador = i.indicador) AS fim
    FROM silver.dim_indicador AS i
    WHERE i.escopo = 'macro' AND i.periodicidade = 'mensal'
),
meses_faltando AS (
    SELECT m.indicador, g::date AS mes
    FROM mensais AS m
    CROSS JOIN LATERAL generate_series(m.inicio, m.fim, INTERVAL '1 month') AS g
    WHERE NOT EXISTS (
        SELECT 1 FROM silver.fato_indicador_macro AS f WHERE f.indicador = m.indicador AND f.data = g::date
    )
),
por_mensal AS (
    SELECT m.indicador, m.fim,
           count(f.mes) AS faltando,
           array_to_string((array_agg(to_char(f.mes, 'YYYY-MM') ORDER BY f.mes))[1:12], ', ') AS meses
    FROM mensais AS m
    LEFT JOIN meses_faltando AS f USING (indicador)
    GROUP BY m.indicador, m.fim
),
-- 4. §6.4: por (agregado municipal, UF), municípios retornados na bronze mais recente = municípios da UF
--    em dim_municipio. Tolerância derivada dos dados: município ausente do agregado A é aceito quando
--    ainda não tinha nenhum dado na silver até o último ano de A (município criado depois do período,
--    como 5101837 nas tabelas 4709 e 5938).
agregados AS (
    SELECT i.agregado, max(f.ano) AS ultimo_ano
    FROM silver.dim_indicador AS i
    LEFT JOIN silver.fato_indicador_municipal AS f ON f.indicador = i.indicador
    WHERE i.escopo = 'municipal' AND i.agregado IS NOT NULL
    GROUP BY i.agregado
),
particoes AS (
    SELECT DISTINCT ON (b.agregado, b.variavel, b.localidades, b.periodos) b.agregado, b.payload
    FROM bronze.ibge_agregados AS b
    JOIN agregados AS a USING (agregado)
    ORDER BY b.agregado, b.variavel, b.localidades, b.periodos, b.coletado_em DESC, b.id DESC
),
retornados AS (
    SELECT DISTINCT p.agregado, lpad(s -> 'localidade' ->> 'id', 7, '0') AS municipio_id
    FROM particoes AS p,
         jsonb_array_elements(p.payload)         AS v,
         jsonb_array_elements(v -> 'resultados') AS r,
         jsonb_array_elements(r -> 'series')     AS s
),
esperados AS (
    SELECT a.agregado, a.ultimo_ano, m.municipio_id, m.uf_id
    FROM agregados AS a CROSS JOIN silver.dim_municipio AS m
),
ausentes AS (
    SELECT e.agregado, e.uf_id, e.municipio_id,
           -- Só valor não nulo conta como dado: a 6579 devolve anos antigos com "..." (NULL na silver)
           -- para municípios que ainda não existiam, como 5101837 (issue #98).
           e.ultimo_ano IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM silver.fato_indicador_municipal AS f
               WHERE f.municipio_id = e.municipio_id AND f.ano <= e.ultimo_ano AND f.valor IS NOT NULL
           ) AS tolerado
    FROM esperados AS e
    WHERE NOT EXISTS (
        SELECT 1 FROM retornados AS r WHERE r.agregado = e.agregado AND r.municipio_id = e.municipio_id
    )
),
sobrando AS (
    SELECT r.agregado, left(r.municipio_id, 2)::smallint AS uf_id, r.municipio_id
    FROM retornados AS r
    WHERE NOT EXISTS (SELECT 1 FROM silver.dim_municipio AS m WHERE m.municipio_id = r.municipio_id)
),
divergencias AS (
    SELECT agregado, uf_id,
           count(*) FILTER (WHERE NOT tolerado) AS faltando,
           0 AS sobrando,
           array_to_string((array_agg(municipio_id ORDER BY municipio_id) FILTER (WHERE NOT tolerado))[1:5], ', ') AS ids
    FROM ausentes
    GROUP BY agregado, uf_id
    HAVING count(*) FILTER (WHERE NOT tolerado) > 0
    UNION ALL
    SELECT agregado, uf_id, 0, count(*),
           array_to_string((array_agg(municipio_id ORDER BY municipio_id))[1:5], ', ')
    FROM sobrando
    GROUP BY agregado, uf_id
),
validacao AS (
    SELECT (SELECT count(*) FROM agregados)                     AS agregados,
           (SELECT count(*) FROM silver.dim_municipio)          AS municipios,
           (SELECT count(*) FROM ausentes WHERE tolerado)       AS tolerados,
           (SELECT count(*) FROM divergencias)                  AS grupos_divergentes,
           (SELECT string_agg(
                       d.agregado || '/UF ' || d.uf_id || ': faltam ' || d.faltando || ' e sobram ' || d.sobrando
                       || ' (' || d.ids || ')',
                       '; ' ORDER BY d.agregado, d.uf_id)
            FROM divergencias AS d)                             AS descricao
),
resultados (camada, checagem, passou, detalhe) AS (
    SELECT 'silver', 'cobertura_populacao',
           c.total > 0 AND c.ano IS NOT NULL AND c.com_populacao >= 0.999 * c.total,
           CASE WHEN c.total = 0 OR c.ano IS NULL
                THEN 'sem municípios em dim_municipio ou sem população estimada na silver'
                ELSE c.com_populacao || ' de ' || c.total || ' municípios com população estimada em '
                     || c.ano || ' (' || round(100.0 * c.com_populacao / c.total, 2) || '%; mínimo 99,9%)' END
    FROM cobertura AS c
    UNION ALL
    SELECT 'silver', 'serie_bcb_sem_lacuna',
           count(*) > 0 AND bool_and(coalesce(maior_lacuna, 99999) <= 5),
           CASE WHEN count(*) = 0 THEN 'nenhuma série diária do BCB em dim_indicador'
                WHEN bool_and(coalesce(maior_lacuna, 99999) <= 5)
                THEN 'maior lacuna no último ano: ' || max(maior_lacuna) || ' dia(s) útil(eis); limite 5'
                ELSE 'lacuna > 5 dias úteis em: ' || string_agg(
                         indicador || ' (' || coalesce(maior_lacuna || ' dias úteis, ' || onde, 'sem observações') || ')',
                         '; ' ORDER BY indicador) FILTER (WHERE coalesce(maior_lacuna, 99999) > 5) END
    FROM por_serie
    UNION ALL
    SELECT 'silver', 'ipca_sem_mes_faltando',
           count(*) > 0 AND bool_and(fim IS NOT NULL AND faltando = 0),
           CASE WHEN count(*) = 0 THEN 'nenhum indicador macro mensal em dim_indicador'
                WHEN bool_and(fim IS NOT NULL AND faltando = 0)
                THEN 'sem mês faltando até ' || to_char(max(fim), 'YYYY-MM') || ' em: '
                     || string_agg(indicador, ', ' ORDER BY indicador)
                ELSE string_agg(
                         indicador || CASE WHEN fim IS NULL THEN ': sem dados'
                                           ELSE ': ' || faltando || ' mês(es) faltando (' || meses || ')' END,
                         '; ' ORDER BY indicador) FILTER (WHERE fim IS NULL OR faltando > 0) END
    FROM por_mensal
    UNION ALL
    SELECT 'bronze', 'particao_municipios_completos',
           v.agregados > 0 AND v.municipios > 0 AND v.grupos_divergentes = 0,
           CASE WHEN v.agregados = 0 OR v.municipios = 0
                THEN 'sem agregado municipal em dim_indicador ou sem municípios em dim_municipio'
                WHEN v.grupos_divergentes = 0
                THEN 'municípios retornados = dim_municipio em todos os (agregado, UF); '
                     || v.tolerados || ' ausência(s) tolerada(s) por município sem valor até o último ano do agregado'
                ELSE v.grupos_divergentes || ' (agregado, UF) divergente(s): ' || v.descricao END
    FROM validacao AS v
)
INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou, detalhe)
SELECT p.execucao_id, r.camada, r.checagem, false, r.passou, left(r.detalhe, 500)
FROM parametros AS p
CROSS JOIN resultados AS r
WHERE p.execucao_id IS NOT NULL;
