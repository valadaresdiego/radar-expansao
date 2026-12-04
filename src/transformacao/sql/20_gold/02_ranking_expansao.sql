-- gold.ranking_expansao: materialização de gold.fn_ranking() na faixa padrão (spec.md §3.4, §5.5).
-- TRUNCATE + INSERT, na transação da gold. A regra do ranking NÃO está aqui: só a função a conhece.
--
-- 33 recortes: Brasil ('BR'), as 5 regiões de silver.dim_regiao e as 27 UFs de silver.dim_uf.
-- Recorte sem município elegível fica sem linhas, e isso não é erro: o DF tem um único município,
-- Brasília, acima de 500 mil habitantes.
-- Com radar.execucao_id definido, grava a etapa gold / ranking_expansao (linhas e recortes vazios).

TRUNCATE gold.ranking_expansao;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
recortes (recorte_tipo, recorte, p_uf, p_regiao) AS (
    SELECT 'brasil', 'BR', NULL::text, NULL::text
    UNION ALL
    SELECT 'regiao', r.sigla::text, NULL, r.sigla::text FROM silver.dim_regiao AS r
    UNION ALL
    SELECT 'uf', u.sigla::text, u.sigla::text, NULL FROM silver.dim_uf AS u
),
gravado AS (
    INSERT INTO gold.ranking_expansao (
        recorte_tipo, recorte, municipio_id, nome, uf_sigla, regiao_sigla,
        pctl_populacao, pctl_pib_pc, pctl_cresc_pop, pctl_dinamismo,
        contrib_populacao, contrib_pib_pc, contrib_cresc_pop, contrib_dinamismo,
        score, posicao
    )
    SELECT rc.recorte_tipo, rc.recorte, f.municipio_id, f.nome, f.uf_sigla, f.regiao_sigla,
           f.pctl_populacao, f.pctl_pib_pc, f.pctl_cresc_pop, f.pctl_dinamismo,
           f.contrib_populacao, f.contrib_pib_pc, f.contrib_cresc_pop, f.contrib_dinamismo,
           f.score, f.posicao
    FROM recortes AS rc
    CROSS JOIN LATERAL gold.fn_ranking(p_uf => rc.p_uf, p_regiao => rc.p_regiao) AS f
    RETURNING recorte_tipo, recorte
),
resumo AS (
    SELECT (SELECT count(*) FROM gravado)::int AS inseridas,
           (SELECT count(*) FROM recortes)::int AS recortes,
           (SELECT count(DISTINCT (recorte_tipo, recorte)) FROM gravado)::int AS com_linhas,
           (SELECT string_agg(rc.recorte_tipo || ':' || rc.recorte, ', ' ORDER BY rc.recorte_tipo, rc.recorte)
            FROM recortes AS rc
            WHERE NOT EXISTS (SELECT 1 FROM gravado AS g
                              WHERE g.recorte_tipo = rc.recorte_tipo AND g.recorte = rc.recorte)) AS vazios
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, duracao_ms, detalhe)
SELECT p.execucao_id, 'gold', 'ranking_expansao', 'sucesso', r.inseridas,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int,
       left(r.com_linhas || ' de ' || r.recortes || ' recortes com municípios elegíveis'
            || coalesce('; sem elegíveis: ' || r.vazios, ''), 500)
FROM parametros AS p
CROSS JOIN resumo AS r
WHERE p.execucao_id IS NOT NULL;
