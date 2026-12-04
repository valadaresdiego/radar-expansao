-- gold.indicadores_municipio: uma linha por município de silver.dim_municipio, inclusive os sem dados
-- (spec.md §3.4, §5.1, §5.2; Contexto Etapa 5; PRD M1–M5, R4, R7). TRUNCATE + INSERT, na transação da gold.
--
-- Anos de referência: max(ano) com valor não nulo em toda a silver, um para cada indicador (estimativa,
-- Censo, PIB). Nenhum ano fixo: hoje dá estimativa 2026, Censo 2022, PIB 2023 (N) e N − 3 = 2020.
-- O ano é o mesmo para todos os municípios (max global, não por município): quem não tem o valor no
-- ano de referência fica NULL e o motivo vai para motivo_exclusao, sem cair num ano mais antigo
-- (PRD §7.1, "no ano de referência"). ano_* e fonte_* trazem o ano de referência mesmo quando o
-- valor do município é NULL.
--
-- População do ano N (denominador do PIB per capita, §5.2), por município:
--   estimativa de N, se existir; N = ano do Censo → Censo; N entre o Censo e a primeira estimativa
--   posterior do município → interpolação geométrica censo × (est_prox/censo)^((N − censo)/(prox − censo));
--   senão NULL (anos antes do Censo só têm a estimativa). Hoje: 2023 = censo2022 × (est2024/censo2022)^(1/2).
--   A população interpolada não é arredondada.
--
-- Deflator I(N)/I(N−3): I(a) = média no ano a do número-índice acumulado Π(1 + v/100) do ipca_mensal.
-- A base do índice se cancela na razão, então a cadeia começa em janeiro de N − 3: um mês ausente
-- (sem linha ou valor NULL) antes da janela não afeta nada; dentro da janela, deixa o ano com menos
-- de 12 meses, I desse ano NULL e o deflator NULL (a cadeia quebrou). Sem média parcial.
--
-- pib_pc_uf = Σ PIB / Σ pop(N) da UF, só com municípios que têm os dois. acima_media_uf e pib_pc_alto
-- comparam o pib_per_capita já arredondado (o que a tela mostra); P75 nacional = percentile_cont(0.75)
-- sobre os não nulos. pib_per_capita NULL → os dois booleanos NULL.
-- Com radar.execucao_id definido, grava a etapa gold / indicadores_municipio (linhas e nulos por indicador).

TRUNCATE gold.indicadores_municipio;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
anos AS (
    SELECT max(ano) FILTER (WHERE indicador = 'populacao_estimada') AS ano_pop,
           max(ano) FILTER (WHERE indicador = 'populacao_censo')    AS ano_censo,
           max(ano) FILTER (WHERE indicador = 'pib')                AS ano_pib
    FROM silver.fato_indicador_municipal
    WHERE valor IS NOT NULL
),
referencia AS (
    SELECT a.ano_pop, a.ano_censo, a.ano_pib,
           a.ano_pib - 3 AS ano_pib_n3,  -- janela do dinamismo: N − 3 → N (§5.2)
           (SELECT agregado FROM silver.dim_indicador WHERE indicador = 'populacao_estimada') AS tabela_pop,
           (SELECT agregado FROM silver.dim_indicador WHERE indicador = 'pib')                AS tabela_pib
    FROM anos AS a
),
serie AS (  -- pivot da silver: só os anos de referência de cada município
    SELECT f.municipio_id,
           max(f.valor) FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano = r.ano_pop)    AS pop_ult,
           max(f.valor) FILTER (WHERE f.indicador = 'populacao_censo'    AND f.ano = r.ano_censo)  AS censo,
           max(f.valor) FILTER (WHERE f.indicador = 'pib'                AND f.ano = r.ano_pib)    AS pib_n,
           max(f.valor) FILTER (WHERE f.indicador = 'pib'                AND f.ano = r.ano_pib_n3) AS pib_n3,
           max(f.valor) FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano = r.ano_pib)    AS est_n,
           max(f.valor) FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano = r.ano_pib_n3) AS est_n3,
           -- primeira estimativa depois do Censo (hoje 2024): ponta direita da interpolação
           min(f.ano)   FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano > r.ano_censo)  AS ano_prox,
           (array_agg(f.valor ORDER BY f.ano)
               FILTER (WHERE f.indicador = 'populacao_estimada' AND f.ano > r.ano_censo))[1]       AS est_prox
    FROM silver.fato_indicador_municipal AS f
    CROSS JOIN referencia AS r
    WHERE f.valor IS NOT NULL
    GROUP BY f.municipio_id
),
ipca AS (  -- janela do deflator: janeiro de N − 3 a dezembro de N
    SELECT c.data,
           extract(year FROM c.data)::int AS ano,
           CASE WHEN c.valor > -100 THEN ln(1 + c.valor / 100) END AS log_fator
    FROM silver.fato_indicador_macro AS c
    CROSS JOIN referencia AS r
    WHERE c.indicador = 'ipca_mensal'
      AND c.data >= make_date(r.ano_pib_n3, 1, 1)
      AND c.data <  make_date(r.ano_pib + 1, 1, 1)
),
indice_anual AS (  -- I(a): média do índice acumulado; ano sem os 12 meses → NULL
    SELECT ano,
           CASE WHEN count(log_fator) = 12 THEN avg(indice) END AS indice_medio
    FROM (
        SELECT ano, log_fator, exp(sum(log_fator) OVER (ORDER BY data)) AS indice
        FROM ipca
    ) AS acumulado
    GROUP BY ano
),
deflator AS (  -- I(N) / I(N−3), só com todos os anos da janela completos (cadeia sem buraco)
    SELECT CASE WHEN count(i.indice_medio) = r.ano_pib - r.ano_pib_n3 + 1
                THEN max(i.indice_medio) FILTER (WHERE i.ano = r.ano_pib)
                   / nullif(max(i.indice_medio) FILTER (WHERE i.ano = r.ano_pib_n3), 0)
           END AS fator
    FROM referencia AS r
    LEFT JOIN indice_anual AS i ON true
    GROUP BY r.ano_pib, r.ano_pib_n3
),
calculado AS (
    SELECT m.municipio_id, m.nome,
           u.sigla::text  AS uf_sigla,
           rg.sigla::text AS regiao_sigla,
           rg.nome        AS regiao_nome,
           s.pop_ult, s.censo, s.pib_n, s.pib_n3, p.pop_n, p.pop_n3,
           CASE WHEN s.pop_ult > 0 AND s.censo > 0 AND r.ano_pop > r.ano_censo
                THEN (power(s.pop_ult / s.censo, 1::numeric / (r.ano_pop - r.ano_censo)) - 1) * 100
           END AS cagr,
           s.pib_n  * 1000 / nullif(p.pop_n, 0)  AS pc_n,
           s.pib_n3 * 1000 / nullif(p.pop_n3, 0) AS pc_n3
    FROM silver.dim_municipio AS m
    JOIN silver.dim_uf AS u ON u.uf_id = m.uf_id
    JOIN silver.dim_regiao AS rg ON rg.regiao_id = u.regiao_id
    CROSS JOIN referencia AS r
    LEFT JOIN serie AS s ON s.municipio_id = m.municipio_id
    CROSS JOIN LATERAL (  -- pop(N) e pop(N − 3) pela mesma regra
        SELECT max(x.pop) FILTER (WHERE x.ano = r.ano_pib)    AS pop_n,
               max(x.pop) FILTER (WHERE x.ano = r.ano_pib_n3) AS pop_n3
        FROM (
            SELECT v.ano,
                   CASE
                       WHEN v.estimativa IS NOT NULL THEN v.estimativa
                       WHEN v.ano = r.ano_censo THEN s.censo
                       WHEN v.ano > r.ano_censo AND v.ano < s.ano_prox AND s.censo > 0 AND s.est_prox > 0
                           THEN s.censo * power(s.est_prox / s.censo,
                                                (v.ano - r.ano_censo)::numeric / (s.ano_prox - r.ano_censo))
                   END AS pop
            FROM (VALUES (r.ano_pib::int, s.est_n), (r.ano_pib_n3, s.est_n3)) AS v(ano, estimativa)
        ) AS x
    ) AS p
),
media_uf AS (
    SELECT uf_sigla, sum(pib_n) * 1000 / nullif(sum(pop_n), 0) AS pib_pc_uf
    FROM calculado
    WHERE pib_n IS NOT NULL AND pop_n > 0
    GROUP BY uf_sigla
),
indicadores AS (
    SELECT c.*,
           round(c.pop_ult)::int       AS populacao,
           round(c.cagr, 4)            AS cagr_pop_pct,
           round(c.pc_n, 2)            AS pib_per_capita,
           round(CASE WHEN c.pc_n > 0 AND c.pc_n3 > 0 AND d.fator > 0
                      THEN (power(c.pc_n / (c.pc_n3 * d.fator), 1::numeric / (r.ano_pib - r.ano_pib_n3)) - 1) * 100
                 END, 4)               AS cresc_real_pib_pc_pct,
           round(mu.pib_pc_uf, 2)      AS pib_pc_uf,
           d.fator                     AS deflator
    FROM calculado AS c
    CROSS JOIN referencia AS r
    CROSS JOIN deflator AS d
    LEFT JOIN media_uf AS mu ON mu.uf_sigla = c.uf_sigla
),
p75 AS (
    SELECT percentile_cont(0.75) WITHIN GROUP (ORDER BY pib_per_capita) AS valor FROM indicadores
),
gravado AS (
    INSERT INTO gold.indicadores_municipio (
        municipio_id, nome, uf_sigla, regiao_sigla, regiao_nome,
        populacao, ano_populacao, cagr_pop_pct, janela_pop,
        pib_mil_reais, pib_per_capita, ano_pib, cresc_real_pib_pc_pct, janela_pib,
        pib_pc_uf, acima_media_uf, pib_pc_alto,
        dados_suficientes, motivo_exclusao, fonte_populacao, fonte_pib
    )
    SELECT i.municipio_id, i.nome, i.uf_sigla, i.regiao_sigla, i.regiao_nome,
           i.populacao, r.ano_pop, i.cagr_pop_pct,
           'Censo ' || r.ano_censo || ' → ' || r.ano_pop,
           i.pib_n, i.pib_per_capita, r.ano_pib, i.cresc_real_pib_pc_pct,
           r.ano_pib_n3 || ' → ' || r.ano_pib,
           i.pib_pc_uf,
           i.pib_per_capita > i.pib_pc_uf,
           i.pib_per_capita >= p75.valor,
           suficiente.ok,
           CASE WHEN NOT suficiente.ok
                THEN coalesce(nullif(array_to_string(motivo.partes, '; '), ''), 'indicadores incompletos')
           END,
           'IBGE, tabela ' || r.tabela_pop || ', estimativa ' || r.ano_pop,
           'IBGE, tabela ' || r.tabela_pib || ', PIB ' || r.ano_pib
    FROM indicadores AS i
    CROSS JOIN referencia AS r
    CROSS JOIN p75
    CROSS JOIN LATERAL (
        SELECT i.populacao IS NOT NULL AND i.pib_per_capita IS NOT NULL
               AND i.cagr_pop_pct IS NOT NULL AND i.cresc_real_pib_pc_pct IS NOT NULL AS ok
    ) AS suficiente
    CROSS JOIN LATERAL (  -- motivo legível; partes NULL somem no array_to_string
        SELECT ARRAY[
            CASE WHEN i.pop_ult IS NULL THEN 'sem estimativa de população' || coalesce(' ' || r.ano_pop, '') END,
            CASE WHEN i.censo IS NULL THEN 'sem Censo' || coalesce(' ' || r.ano_censo, '') END,
            CASE WHEN i.pib_n IS NULL THEN 'sem PIB' || coalesce(' ' || r.ano_pib, '') END,
            CASE WHEN i.pib_n3 IS NULL AND r.ano_pib IS NOT NULL THEN 'sem PIB ' || r.ano_pib_n3 END,
            -- população do ano do PIB que falta por outro motivo além do Censo ausente
            CASE WHEN i.pop_n IS NULL AND i.pib_n IS NOT NULL AND (i.censo IS NOT NULL OR r.ano_pib < r.ano_censo)
                 THEN 'sem população ' || r.ano_pib END,
            CASE WHEN i.pop_n3 IS NULL AND i.pib_n3 IS NOT NULL AND (i.censo IS NOT NULL OR r.ano_pib_n3 < r.ano_censo)
                 THEN 'sem população ' || r.ano_pib_n3 END,
            CASE WHEN i.cagr IS NULL AND i.pop_ult IS NOT NULL AND i.censo IS NOT NULL
                 THEN 'sem estimativa posterior ao Censo' END,
            CASE WHEN i.deflator IS NULL AND r.ano_pib IS NOT NULL
                 THEN 'IPCA incompleto entre ' || r.ano_pib_n3 || ' e ' || r.ano_pib END
        ] AS partes
    ) AS motivo
    RETURNING populacao, pib_per_capita, cagr_pop_pct, cresc_real_pib_pc_pct
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, nulos, duracao_ms)
SELECT p.execucao_id, 'gold', 'indicadores_municipio', 'sucesso', t.inseridas, t.nulos,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*)::int AS inseridas,
           jsonb_build_object(
               'populacao',             count(*) FILTER (WHERE populacao IS NULL),
               'pib_per_capita',        count(*) FILTER (WHERE pib_per_capita IS NULL),
               'cagr_pop_pct',          count(*) FILTER (WHERE cagr_pop_pct IS NULL),
               'cresc_real_pib_pc_pct', count(*) FILTER (WHERE cresc_real_pib_pc_pct IS NULL)
           ) AS nulos
    FROM gravado
) AS t
WHERE p.execucao_id IS NOT NULL;
