-- Checagens BLOQUEANTES da gold (spec.md §11). Rodam DENTRO da transação da gold, depois de 20_gold/.
--
-- Contrato: um único SELECT com as colunas checagem, bloqueante, passou, detalhe. NÃO grava nada.
-- O Python lê o resultado, faz COMMIT ou ROLLBACK e só depois grava em ops.checagem_qualidade,
-- fora da transação. Se gravasse aqui, o ROLLBACK apagaria justamente o registro da falha.
--
--   pesos_soma_1                toda vertical tem os 4 critérios e soma = 1
--   ranking_contrib_igual_score abs(Σ contrib − score) ≤ 0,01 em toda linha do ranking
--   ranking_recortes_elegiveis  recortes = Brasil + dim_regiao + dim_uf; em cada um, nº de linhas =
--                               nº de elegíveis em indicadores_municipio; nenhuma linha fora do recorte,
--                               da faixa ou sem dados_suficientes. Recorte sem elegível (DF) passa.
--   termometro_completo         exatamente 3 sinais e 1 veredito
--
-- A faixa padrão vem dos DEFAULTs de gold.fn_ranking (pg_get_expr), para não repetir os números aqui.
-- Falta de dado que a checagem inspeciona (sem pesos) reprova; "nada ruim presente" passa numa tabela vazia.

WITH pesos AS (
    SELECT vertical, count(*) AS criterios, sum(peso) AS soma
    FROM gold.pesos_ranking
    GROUP BY vertical
),
contrib_divergente AS (
    SELECT recorte_tipo, recorte, municipio_id,
           contrib_populacao + contrib_pib_pc + contrib_cresc_pop + contrib_dinamismo AS soma, score
    FROM gold.ranking_expansao
    WHERE score IS NULL
       OR abs(contrib_populacao + contrib_pib_pc + contrib_cresc_pop + contrib_dinamismo - score) > 0.01
       OR (contrib_populacao + contrib_pib_pc + contrib_cresc_pop + contrib_dinamismo) IS NULL
),
faixa AS (  -- DEFAULTs de fn_ranking: 'NULL::text, NULL::text, <pop_min>, <pop_max>, ''academia''::text, NULL::jsonb'
    SELECT split_part(d, ', ', 3)::int AS pop_min,
           split_part(d, ', ', 4)::int AS pop_max
    FROM (SELECT pg_get_expr(proargdefaults, 0) AS d
          FROM pg_proc
          WHERE oid = 'gold.fn_ranking(text, text, int, int, text, jsonb)'::regprocedure) AS f
),
recortes (recorte_tipo, recorte, uf_sigla, regiao_sigla) AS (
    SELECT 'brasil', 'BR', NULL::text, NULL::text
    UNION ALL
    SELECT 'regiao', r.sigla::text, NULL, r.sigla::text FROM silver.dim_regiao AS r
    UNION ALL
    SELECT 'uf', u.sigla::text, u.sigla::text, NULL FROM silver.dim_uf AS u
),
por_recorte AS (
    SELECT rc.recorte_tipo, rc.recorte,
           (SELECT count(*)
            FROM gold.indicadores_municipio AS im
            CROSS JOIN faixa AS fx
            WHERE (rc.uf_sigla IS NULL OR im.uf_sigla = rc.uf_sigla)
              AND (rc.regiao_sigla IS NULL OR im.regiao_sigla = rc.regiao_sigla)
              AND im.populacao BETWEEN fx.pop_min AND fx.pop_max
              AND im.dados_suficientes) AS esperado,
           (SELECT count(*)
            FROM gold.ranking_expansao AS re
            WHERE re.recorte_tipo = rc.recorte_tipo AND re.recorte = rc.recorte) AS gravado
    FROM recortes AS rc
),
recorte_divergente AS (
    SELECT recorte_tipo || ':' || recorte || ' (' || gravado || ' linhas, ' || esperado || ' elegíveis)' AS item
    FROM por_recorte
    WHERE gravado <> esperado
),
recorte_desconhecido AS (
    SELECT DISTINCT re.recorte_tipo || ':' || re.recorte AS item
    FROM gold.ranking_expansao AS re
    WHERE NOT EXISTS (SELECT 1 FROM recortes AS rc
                      WHERE rc.recorte_tipo = re.recorte_tipo AND rc.recorte = re.recorte)
),
linha_inelegivel AS (
    SELECT re.recorte_tipo || ':' || re.recorte || '/' || re.municipio_id AS item
    FROM gold.ranking_expansao AS re
    CROSS JOIN faixa AS fx
    LEFT JOIN gold.indicadores_municipio AS im ON im.municipio_id = re.municipio_id
    WHERE im.municipio_id IS NULL
       OR NOT coalesce(im.dados_suficientes, false)
       OR NOT coalesce(im.populacao BETWEEN fx.pop_min AND fx.pop_max, false)
       OR (re.recorte_tipo = 'uf' AND im.uf_sigla IS DISTINCT FROM re.recorte)
       OR (re.recorte_tipo = 'regiao' AND im.regiao_sigla IS DISTINCT FROM re.recorte)
),
problemas_recorte AS (
    SELECT 'recorte com contagem errada' AS tipo, item FROM recorte_divergente
    UNION ALL
    SELECT 'recorte fora dos esperados', item FROM recorte_desconhecido
    UNION ALL
    SELECT 'município fora do recorte, da faixa ou sem dados', item FROM linha_inelegivel
),
termometro AS (
    SELECT (SELECT count(*) FROM gold.termometro_sinal)    AS sinais,
           (SELECT count(*) FROM gold.termometro_veredito) AS vereditos
)
SELECT 'pesos_soma_1' AS checagem,
       true AS bloqueante,
       count(*) > 0 AND bool_and(criterios = 4 AND soma = 1) AS passou,
       left(CASE WHEN count(*) = 0 THEN 'gold.pesos_ranking vazia'
                 WHEN bool_and(criterios = 4 AND soma = 1)
                     THEN 'todas as verticais com 4 critérios e soma 1: '
                          || string_agg(vertical, ', ' ORDER BY vertical)
                 ELSE 'verticais reprovadas: '
                      || string_agg(vertical || ' (' || criterios || ' critérios, soma ' || soma || ')', ', '
                                    ORDER BY vertical) FILTER (WHERE NOT (criterios = 4 AND soma = 1))
            END, 500) AS detalhe
FROM pesos
UNION ALL
SELECT 'ranking_contrib_igual_score', true, count(*) = 0,
       left(CASE WHEN count(*) = 0 THEN 'todas as linhas com abs(soma das contribuições − score) <= 0,01'
                 ELSE count(*) || ' linha(s) divergente(s); primeiras: '
                      || array_to_string((array_agg(recorte_tipo || ':' || recorte || '/' || municipio_id
                                                    || ' soma ' || coalesce(soma::text, 'NULL')
                                                    || ' score ' || coalesce(score::text, 'NULL')
                                                    ORDER BY recorte_tipo, recorte, municipio_id))[1:5], ', ')
            END, 500)
FROM contrib_divergente
UNION ALL
SELECT 'ranking_recortes_elegiveis', true,
       (SELECT count(*) FROM problemas_recorte) = 0 AND (SELECT count(*) FROM recortes) > 1,
       left(CASE WHEN (SELECT count(*) FROM recortes) <= 1 THEN 'silver.dim_regiao e silver.dim_uf vazias'
                 WHEN (SELECT count(*) FROM problemas_recorte) = 0
                     THEN (SELECT count(*) FROM por_recorte) || ' recortes conferidos ('
                          || (SELECT count(*) FROM por_recorte WHERE gravado > 0) || ' com linhas); faixa '
                          || (SELECT pop_min || '–' || pop_max FROM faixa)
                 ELSE (SELECT string_agg(tipo || ': ' || itens, '; ')
                       FROM (SELECT tipo, array_to_string((array_agg(item ORDER BY item))[1:5], ', ')
                                          || CASE WHEN count(*) > 5 THEN ' (+' || (count(*) - 5) || ')' ELSE '' END AS itens
                             FROM problemas_recorte GROUP BY tipo) AS p)
            END, 500)
UNION ALL
SELECT 'termometro_completo', true, t.sinais = 3 AND t.vereditos = 1,
       'termometro_sinal tem ' || t.sinais || ' linha(s), termometro_veredito tem ' || t.vereditos
       || '; esperado 3 e 1'
FROM termometro AS t;
