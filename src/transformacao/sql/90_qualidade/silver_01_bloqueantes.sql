-- Checagens BLOQUEANTES da silver (spec.md §11): se alguma falhar, o pipeline não reconstrói a gold.
-- Uma linha por checagem em ops.checagem_qualidade (camada 'silver', bloqueante = true):
--   municipios_igual_api, ufs_27, regioes_5, codigos_coerentes, pk_sem_duplicata,
--   valor_positivo, calendario_cobre_fatos.
-- Sem radar.execucao_id definido (ex.: depuração com o runner) nada é gravado: a FK exige a execução.
-- Silver vazia não dá erro de SQL. Decisão: checagem de contagem ou de cobertura FALHA quando
-- falta o dado que ela inspeciona (sem Localidades na bronze, sem UFs, calendário vazio);
-- checagem de "nada ruim presente" (PK duplicada, valor <= 0, código incoerente) PASSA numa tabela vazia.
-- Nenhum número de município fixo: o esperado vem da resposta mais recente da Localidades (§4 item 2).

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
ultima AS (
    SELECT payload
    FROM bronze.ibge_localidades
    ORDER BY coletado_em DESC, id DESC
    LIMIT 1
),
api AS (
    SELECT (SELECT count(*) FROM ultima) AS respostas,
           (SELECT count(DISTINCT lpad(m ->> 'municipio-id', 7, '0'))
            FROM ultima, jsonb_array_elements(ultima.payload) AS m) AS municipios
),
incoerentes AS (
    SELECT m.municipio_id
    FROM silver.dim_municipio AS m
    JOIN silver.dim_uf AS u ON u.uf_id = m.uf_id
    WHERE left(m.municipio_id, 2)::smallint <> m.uf_id
       OR left(m.municipio_id, 1)::smallint <> u.regiao_id
),
duplicatas AS (
    SELECT tabela, total - distintos AS duplicadas
    FROM (
        SELECT 'dim_regiao' AS tabela, count(*) AS total, count(DISTINCT regiao_id) AS distintos
        FROM silver.dim_regiao
        UNION ALL
        SELECT 'dim_uf', count(*), count(DISTINCT uf_id) FROM silver.dim_uf
        UNION ALL
        SELECT 'dim_municipio', count(*), count(DISTINCT municipio_id) FROM silver.dim_municipio
        UNION ALL
        SELECT 'dim_calendario', count(*), count(DISTINCT data) FROM silver.dim_calendario
        UNION ALL
        SELECT 'dim_indicador', count(*), count(DISTINCT indicador) FROM silver.dim_indicador
        UNION ALL
        SELECT 'fato_indicador_municipal', count(*), count(DISTINCT (municipio_id, ano, indicador))
        FROM silver.fato_indicador_municipal
        UNION ALL
        SELECT 'fato_indicador_macro', count(*), count(DISTINCT (indicador, data))
        FROM silver.fato_indicador_macro
    ) AS t
    WHERE total <> distintos
),
nao_positivos AS (
    SELECT municipio_id, ano, indicador, valor
    FROM silver.fato_indicador_municipal
    WHERE (indicador LIKE 'populacao\_%' OR indicador = 'pib')
      AND valor <= 0
),
calendario AS (
    SELECT min(data) AS primeira, max(data) AS ultima FROM silver.dim_calendario
),
fatos AS (
    SELECT max(d) AS ultima
    FROM (
        SELECT max(data_referencia) AS d FROM silver.fato_indicador_municipal
        UNION ALL
        SELECT max(data) FROM silver.fato_indicador_macro
    ) AS t
),
resultados (checagem, passou, detalhe) AS (
    SELECT 'municipios_igual_api',
           a.respostas > 0 AND a.municipios = s.n,
           CASE WHEN a.respostas = 0
                THEN 'sem resposta de Localidades na bronze; dim_municipio tem ' || s.n
                ELSE 'dim_municipio tem ' || s.n || ' municípios; a resposta mais recente da API tem '
                     || a.municipios END
    FROM api AS a CROSS JOIN (SELECT count(*) AS n FROM silver.dim_municipio) AS s
    UNION ALL
    SELECT 'ufs_27', s.n = 27, 'dim_uf tem ' || s.n || ' UFs; esperado 27'
    FROM (SELECT count(*) AS n FROM silver.dim_uf) AS s
    UNION ALL
    SELECT 'regioes_5', s.n = 5, 'dim_regiao tem ' || s.n || ' regiões; esperado 5'
    FROM (SELECT count(*) AS n FROM silver.dim_regiao) AS s
    UNION ALL
    SELECT 'codigos_coerentes',
           count(*) = 0,
           CASE WHEN count(*) = 0
                THEN 'todos os municipio_id batem com uf_id e regiao_id'
                ELSE count(*) || ' município(s) com código incoerente; primeiros: '
                     || array_to_string((array_agg(municipio_id ORDER BY municipio_id))[1:10], ', ') END
    FROM incoerentes
    UNION ALL
    SELECT 'pk_sem_duplicata',
           count(*) = 0,
           CASE WHEN count(*) = 0
                THEN 'nenhuma PK duplicada nas 5 dimensões e nos 2 fatos'
                ELSE 'PK duplicada em: ' || string_agg(tabela || ' (' || duplicadas || ')', ', ' ORDER BY tabela) END
    FROM duplicatas
    UNION ALL
    SELECT 'valor_positivo',
           count(*) = 0,
           CASE WHEN count(*) = 0
                THEN 'nenhum valor <= 0 em população ou PIB'
                ELSE count(*) || ' valor(es) <= 0; primeiros (município/ano/indicador): '
                     || array_to_string(
                            (array_agg(municipio_id || '/' || ano || '/' || indicador
                                       ORDER BY municipio_id, ano, indicador))[1:10], ', ') END
    FROM nao_positivos
    UNION ALL
    SELECT 'calendario_cobre_fatos',
           c.primeira IS NOT NULL
               AND c.primeira <= DATE '2001-01-01'
               AND (f.ultima IS NULL OR c.ultima >= f.ultima),
           CASE WHEN c.primeira IS NULL THEN 'dim_calendario vazia'
                ELSE 'dim_calendario cobre ' || c.primeira || ' a ' || c.ultima
                     || '; maior data dos fatos: ' || coalesce(f.ultima::text, 'sem fatos')
                     || '; exigido: começar em 2001-01-01 ou antes' END
    FROM calendario AS c CROSS JOIN fatos AS f
)
INSERT INTO ops.checagem_qualidade (execucao_id, camada, checagem, bloqueante, passou, detalhe)
SELECT p.execucao_id, 'silver', r.checagem, true, r.passou, left(r.detalhe, 500)
FROM parametros AS p
CROSS JOIN resultados AS r
WHERE p.execucao_id IS NOT NULL;
