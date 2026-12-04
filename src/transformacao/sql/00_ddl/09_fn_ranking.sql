-- gold.fn_ranking: ÚNICO lugar da regra do ranking (spec.md §3.4, §5.3–§5.5; AGENTS.md regra 8; PRD §7, R5).
-- gold.ranking_expansao (20_gold/02_ranking_expansao.sql) e o dashboard só chamam esta função.
-- Idempotente: CREATE OR REPLACE.
--
-- Recorte: p_uf = sigla da UF, p_regiao = sigla da região; os dois NULL = Brasil. São dois parâmetros
-- porque 'SE' é Sergipe (UF) e também Sudeste (região).
--
-- Elegibilidade (§5.3), nesta ordem: recorte → populacao BETWEEN p_pop_min AND p_pop_max → dados_suficientes.
-- Nota de cada critério (§5.4): percent_rank() × 100 dentro do conjunto elegível; com um único
-- elegível o percent_rank dá 0, então vira 100.
-- Pesos: lidos de gold.pesos_ranking para p_vertical; nenhum peso escrito aqui. Vertical sem os quatro
-- critérios → nenhuma linha (não há score sem peso, e ausente não vira zero).
-- Arredondamento: pctl_x = round(·, 2); contrib_x = round(peso_x × pctl_x, 2); score = Σ contrib_x.
-- O score é a soma exata das contribuições exibidas (diferença 0, a checagem da §11 tolera 0,01).
-- Posição (§5.5): row_number() por score DESC, populacao DESC, municipio_id: mesma entrada, mesma ordem.

CREATE OR REPLACE FUNCTION gold.fn_ranking(
    p_uf       text DEFAULT NULL,
    p_regiao   text DEFAULT NULL,
    p_pop_min  int  DEFAULT 100000,
    p_pop_max  int  DEFAULT 500000,
    p_vertical text DEFAULT 'academia'
)
RETURNS TABLE (
    municipio_id      char(7),
    nome              text,
    uf_sigla          text,
    regiao_sigla      text,
    pctl_populacao    numeric(6,2),
    pctl_pib_pc       numeric(6,2),
    pctl_cresc_pop    numeric(6,2),
    pctl_dinamismo    numeric(6,2),
    contrib_populacao numeric(6,2),
    contrib_pib_pc    numeric(6,2),
    contrib_cresc_pop numeric(6,2),
    contrib_dinamismo numeric(6,2),
    score             numeric(6,2),
    posicao           integer
)
LANGUAGE sql
STABLE
AS $fn$
WITH pesos AS (
    SELECT max(pr.peso) FILTER (WHERE pr.criterio = 'populacao')       AS w_populacao,
           max(pr.peso) FILTER (WHERE pr.criterio = 'pib_per_capita')  AS w_pib_pc,
           max(pr.peso) FILTER (WHERE pr.criterio = 'crescimento_pop') AS w_cresc_pop,
           max(pr.peso) FILTER (WHERE pr.criterio = 'dinamismo')       AS w_dinamismo
    FROM gold.pesos_ranking AS pr
    WHERE pr.vertical = p_vertical
),
elegiveis AS (
    SELECT im.municipio_id, im.nome, im.uf_sigla, im.regiao_sigla, im.populacao,
           im.pib_per_capita, im.cagr_pop_pct, im.cresc_real_pib_pc_pct
    FROM gold.indicadores_municipio AS im
    WHERE (p_uf IS NULL OR im.uf_sigla = p_uf)
      AND (p_regiao IS NULL OR im.regiao_sigla = p_regiao)
      AND im.populacao BETWEEN p_pop_min AND p_pop_max
      AND im.dados_suficientes
),
percentis AS (
    SELECT e.*,
           round(CASE WHEN count(*) OVER () = 1 THEN 100
                      ELSE percent_rank() OVER (ORDER BY e.populacao) * 100 END::numeric, 2)             AS p_pop,
           round(CASE WHEN count(*) OVER () = 1 THEN 100
                      ELSE percent_rank() OVER (ORDER BY e.pib_per_capita) * 100 END::numeric, 2)        AS p_pib_pc,
           round(CASE WHEN count(*) OVER () = 1 THEN 100
                      ELSE percent_rank() OVER (ORDER BY e.cagr_pop_pct) * 100 END::numeric, 2)          AS p_cresc_pop,
           round(CASE WHEN count(*) OVER () = 1 THEN 100
                      ELSE percent_rank() OVER (ORDER BY e.cresc_real_pib_pc_pct) * 100 END::numeric, 2) AS p_dinamismo
    FROM elegiveis AS e
),
contribuicoes AS (
    SELECT p.*,
           round(w.w_populacao * p.p_pop, 2)       AS c_pop,
           round(w.w_pib_pc    * p.p_pib_pc, 2)    AS c_pib_pc,
           round(w.w_cresc_pop * p.p_cresc_pop, 2) AS c_cresc_pop,
           round(w.w_dinamismo * p.p_dinamismo, 2) AS c_dinamismo
    FROM percentis AS p
    CROSS JOIN pesos AS w
    WHERE w.w_populacao IS NOT NULL AND w.w_pib_pc IS NOT NULL
      AND w.w_cresc_pop IS NOT NULL AND w.w_dinamismo IS NOT NULL
),
pontuados AS (
    SELECT c.*, c.c_pop + c.c_pib_pc + c.c_cresc_pop + c.c_dinamismo AS s
    FROM contribuicoes AS c
)
SELECT pt.municipio_id, pt.nome, pt.uf_sigla, pt.regiao_sigla,
       pt.p_pop, pt.p_pib_pc, pt.p_cresc_pop, pt.p_dinamismo,
       pt.c_pop, pt.c_pib_pc, pt.c_cresc_pop, pt.c_dinamismo,
       pt.s,
       (row_number() OVER (ORDER BY pt.s DESC, pt.populacao DESC, pt.municipio_id))::int AS pos
FROM pontuados AS pt
ORDER BY pos;
$fn$;

COMMENT ON FUNCTION gold.fn_ranking(text, text, int, int, text) IS
    'Ranking de potencial por recorte (spec.md §5.3–§5.5); única fonte da regra, pesos de gold.pesos_ranking';
