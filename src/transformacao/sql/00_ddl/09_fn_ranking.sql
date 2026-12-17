-- gold.fn_ranking: ÚNICO lugar da regra do ranking (spec.md §3.4, §5.3–§5.5; AGENTS.md regra 8; PRD §7, R5).
-- gold.ranking_expansao (20_gold/02_ranking_expansao.sql) e o dashboard só chamam esta função.
-- Idempotente: CREATE OR REPLACE. Ele não troca a lista de argumentos: para mudá-la, apague antes a
-- assinatura antiga (DROP FUNCTION IF EXISTS), senão as duas convivem e a chamada fica ambígua. O GRANT EXECUTE da role radar_app está em 10_role_radar_app.sql.
--
-- Recorte: p_uf = sigla da UF, p_regiao = sigla da região; os dois NULL = Brasil. São dois parâmetros
-- porque 'SE' é Sergipe (UF) e também Sudeste (região).
--
-- Elegibilidade (§5.3), nesta ordem: recorte → populacao BETWEEN p_pop_min AND p_pop_max → dados_suficientes.
-- p_pop_min e p_pop_max NULL = faixa padrão da vertical em gold.faixa_ranking; nenhum limite escrito aqui.
-- Vertical sem faixa e limite não informado → nenhuma linha.
-- Nota de cada critério (§5.4): percent_rank() × 100 dentro do conjunto elegível; com um único
-- elegível o percent_rank dá 0, então vira 100.
-- Pesos: vêm de gold.fn_pesos_ranking(p_vertical, p_pesos); nenhum peso escrito aqui. Sem p_pesos, lê
-- gold.pesos_ranking para p_vertical; vertical sem os quatro critérios → nenhuma linha (não há score sem
-- peso, e ausente não vira zero).
-- p_pesos (R11, spec.md §5.4): jsonb {"populacao":..,"pib_per_capita":..,"crescimento_pop":..,"dinamismo":..}
-- que substitui os pesos da tabela (p_vertical deixa de importar para os pesos). Inválido → RAISE EXCEPTION
-- (não devolve 0 linhas: um erro explícito não se confunde com "recorte sem elegíveis"). Ver fn_pesos_ranking.
-- Arredondamento: pctl_x = round(·, 2); contrib_x = round(peso_x × pctl_x, 2); score = Σ contrib_x.
-- O score é a soma exata das contribuições exibidas (diferença 0, a checagem da §11 tolera 0,01).
-- Posição (§5.5): row_number() por score DESC, populacao DESC, municipio_id: mesma entrada, mesma ordem.

-- Pesos efetivos do ranking: os da tabela (p_pesos NULL) ou os informados.
-- Validação de p_pesos (qualquer falha → RAISE EXCEPTION, SQLSTATE 22023): objeto jsonb com exatamente os
-- quatro critérios, cada um número entre 0 e 1, e |soma − 1| <= 0,0001 (tolerância = 1 casa de numeric(5,4),
-- a precisão de gold.pesos_ranking). Os pesos NÃO são normalizados aqui: valem como foram enviados.
CREATE OR REPLACE FUNCTION gold.fn_pesos_ranking(
    p_vertical text DEFAULT 'academia',
    p_pesos    jsonb DEFAULT NULL
)
RETURNS TABLE (
    w_populacao numeric,
    w_pib_pc    numeric,
    w_cresc_pop numeric,
    w_dinamismo numeric
)
LANGUAGE plpgsql
STABLE
AS $fn$
DECLARE
    v_criterios constant text[] := ARRAY['populacao', 'pib_per_capita', 'crescimento_pop', 'dinamismo'];
    v_chave     text;
    v_soma      numeric := 0;
    v_valor     numeric;
BEGIN
    IF p_pesos IS NULL THEN
        RETURN QUERY
        SELECT max(pr.peso) FILTER (WHERE pr.criterio = 'populacao'),
               max(pr.peso) FILTER (WHERE pr.criterio = 'pib_per_capita'),
               max(pr.peso) FILTER (WHERE pr.criterio = 'crescimento_pop'),
               max(pr.peso) FILTER (WHERE pr.criterio = 'dinamismo')
        FROM gold.pesos_ranking AS pr
        WHERE pr.vertical = p_vertical;
        RETURN;
    END IF;

    IF jsonb_typeof(p_pesos) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'p_pesos deve ser um objeto jsonb com os criterios %', v_criterios
            USING ERRCODE = 'invalid_parameter_value';
    END IF;
    FOR v_chave IN SELECT jsonb_object_keys(p_pesos) LOOP
        IF NOT v_chave = ANY (v_criterios) THEN
            RAISE EXCEPTION 'p_pesos: criterio desconhecido "%" (esperado: %)', v_chave, v_criterios
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
    END LOOP;
    FOREACH v_chave IN ARRAY v_criterios LOOP
        IF NOT p_pesos ? v_chave THEN
            RAISE EXCEPTION 'p_pesos: falta o criterio "%"', v_chave
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        IF jsonb_typeof(p_pesos -> v_chave) IS DISTINCT FROM 'number' THEN
            RAISE EXCEPTION 'p_pesos: o peso de "%" deve ser numero', v_chave
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        v_valor := (p_pesos ->> v_chave)::numeric;
        IF v_valor < 0 OR v_valor > 1 THEN
            RAISE EXCEPTION 'p_pesos: o peso de "%" deve estar entre 0 e 1 (veio %)', v_chave, v_valor
                USING ERRCODE = 'invalid_parameter_value';
        END IF;
        v_soma := v_soma + v_valor;
    END LOOP;
    IF abs(v_soma - 1) > 0.0001 THEN
        RAISE EXCEPTION 'p_pesos: os pesos devem somar 1 (somam %)', v_soma
            USING ERRCODE = 'invalid_parameter_value';
    END IF;

    RETURN QUERY
    SELECT (p_pesos ->> 'populacao')::numeric, (p_pesos ->> 'pib_per_capita')::numeric,
           (p_pesos ->> 'crescimento_pop')::numeric, (p_pesos ->> 'dinamismo')::numeric;
END
$fn$;

COMMENT ON FUNCTION gold.fn_pesos_ranking(text, jsonb) IS
    'Pesos efetivos do ranking: gold.pesos_ranking ou p_pesos validado (4 criterios, 0..1, soma 1); spec.md §5.4';

CREATE OR REPLACE FUNCTION gold.fn_ranking(
    p_uf       text DEFAULT NULL,
    p_regiao   text DEFAULT NULL,
    p_pop_min  int  DEFAULT NULL,
    p_pop_max  int  DEFAULT NULL,
    p_vertical text DEFAULT 'academia',
    p_pesos    jsonb DEFAULT NULL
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
    SELECT * FROM gold.fn_pesos_ranking(p_vertical, p_pesos)
),
faixa AS (  -- o limite não informado vem da faixa padrão da vertical
    SELECT coalesce(p_pop_min, (SELECT f.pop_min FROM gold.faixa_ranking AS f WHERE f.vertical = p_vertical)) AS pop_min,
           coalesce(p_pop_max, (SELECT f.pop_max FROM gold.faixa_ranking AS f WHERE f.vertical = p_vertical)) AS pop_max
),
elegiveis AS (
    SELECT im.municipio_id, im.nome, im.uf_sigla, im.regiao_sigla, im.populacao,
           im.pib_per_capita, im.cagr_pop_pct, im.cresc_real_pib_pc_pct
    FROM gold.indicadores_municipio AS im
    CROSS JOIN faixa AS fx
    WHERE (p_uf IS NULL OR im.uf_sigla = p_uf)
      AND (p_regiao IS NULL OR im.regiao_sigla = p_regiao)
      AND im.populacao BETWEEN fx.pop_min AND fx.pop_max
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

COMMENT ON FUNCTION gold.fn_ranking(text, text, int, int, text, jsonb) IS
    'Ranking de potencial por recorte (spec.md §5.3–§5.5); única fonte da regra, pesos de gold.pesos_ranking ou p_pesos';
