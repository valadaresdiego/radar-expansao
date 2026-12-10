-- gold.termometro_sinal e gold.termometro_veredito a partir de silver.fato_indicador_macro
-- (spec.md §3.4, §5.6; PRD §8, R6, C3). Não altera o ranking.
-- Gold por TRUNCATE + INSERT; roda dentro da transação do runner (spec.md §1.3).
--
-- Regras (spec.md §5.6):
-- 1. data_atual = maior data com valor NÃO nulo do indicador; valor base = último valor não nulo
--    com data <= data_atual - intervalo (ex.: sexta-feira quando a base cai no sábado).
-- 2. Variação em numeric exato: 'dif' = atual - base (p.p.); 'pct' = (atual / base - 1) * 100 (%).
--    A COMPARAÇÃO usa a variação sem arredondar e os limites são inclusivos (<= favorável, >= desfavorável).
--    A coluna variacao guarda o valor exato (sem arredondar). O texto da regra exibe a variação
--    TRUNCADA (em direção a zero) em 2 casas, para que o número mostrado nunca atinja um limite
--    que o sinal não atingiu (ex.: -4,996% aparece como 4,99% e é neutro).
--    Teto do IPCA (issue #61): com a inflação acima de teto_favoravel, a queda vale neutro, nunca
--    favorável. O teto não muda o desfavorável; o limite é inclusivo (no teto ainda é favorável).
-- 3. Sem dado (indicador sem valor, ou sem valor na data base): a linha existe, sinal = NULL e a
--    regra explica; não conta como favorável nem desfavorável. Sempre 3 linhas em termometro_sinal.
-- 4. Veredito: >= 2 favoráveis e 0 desfavoráveis -> Expandir agora; >= 2 desfavoráveis -> Esperar;
--    demais -> Expandir com cautela. data_referencia = maior data_referencia dos sinais (a data
--    mais recente de qualquer sinal); sem nenhum dado, radar.data_referencia (sem o parâmetro, current_date; a PK não aceita NULL).
-- 5. Indicadores pelo nome em silver.dim_indicador; nenhum código de série neste arquivo.
-- 6. Com radar.execucao_id definido, grava uma linha em ops.execucao_etapa por tabela.

TRUNCATE gold.termometro_sinal, gold.termometro_veredito;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
-- Limiares: único lugar a mexer na calibração (spec.md §5.6, §14). Calibrados com o histórico desde
-- 2019 (issue #23, src/transformacao/analise/calibracao_termometro.sql): IPCA passou de ±0,10 para ±0,25.
-- teto_favoravel (NULL = sem teto): nível, em %, acima do qual o sinal não pode ser favorável. No IPCA é
-- o teto da meta de inflação (3% + 1,5 p.p.); se o CMN mudar a meta, ajuste aqui.
-- indicador = nome do sinal; indicador_fonte = nome em silver.dim_indicador;
-- comparacao: 'dif' (p.p.) ou 'pct' (%); meses = intervalo da base.
limiares (indicador, indicador_fonte, comparacao, meses, unidade, limite_favoravel, limite_desfavoravel, teto_favoravel) AS (
    VALUES
        ('selic',    'selic_meta', 'dif', 12, 'p.p.', -0.50::numeric,  0.50::numeric, NULL::numeric),
        ('ipca_12m', 'ipca_12m',   'dif',  3, 'p.p.', -0.25::numeric,  0.25::numeric, 4.50::numeric),
        ('dolar',    'dolar',      'pct', 12, '%',    -5::numeric,    10::numeric,    NULL::numeric)
),
atual AS (
    SELECT l.indicador,
           (SELECT max(f.data) FROM silver.fato_indicador_macro AS f
             WHERE f.indicador = l.indicador_fonte AND f.valor IS NOT NULL) AS data_atual
    FROM limiares AS l
),
pontos AS (
    SELECT l.*,
           a.data_atual,
           (SELECT f.valor FROM silver.fato_indicador_macro AS f
             WHERE f.indicador = l.indicador_fonte AND f.data = a.data_atual) AS valor_atual,
           b.data  AS data_base,
           b.valor AS valor_base
    FROM limiares AS l
    JOIN atual AS a USING (indicador)
    LEFT JOIN LATERAL (
        SELECT f.data, f.valor
        FROM silver.fato_indicador_macro AS f
        WHERE f.indicador = l.indicador_fonte
          AND f.valor IS NOT NULL
          AND f.data <= (a.data_atual - make_interval(months => l.meses))::date
        ORDER BY f.data DESC
        LIMIT 1
    ) AS b ON a.data_atual IS NOT NULL
),
calculo AS (
    SELECT p.*,
           CASE
               WHEN p.valor_base IS NULL THEN NULL
               WHEN p.comparacao = 'dif' THEN p.valor_atual - p.valor_base
               WHEN p.valor_base <> 0    THEN (p.valor_atual / p.valor_base - 1) * 100
           END AS variacao
    FROM pontos AS p
),
classificado AS (
    SELECT c.*,
           CASE
               WHEN c.variacao IS NULL                       THEN NULL
               WHEN c.variacao >= c.limite_desfavoravel      THEN 'desfavoravel'
               WHEN c.valor_atual > c.teto_favoravel         THEN 'neutro'
               WHEN c.variacao <= c.limite_favoravel         THEN 'favoravel'
               ELSE 'neutro'
           END AS sinal
    FROM calculo AS c
),
textos AS (
    SELECT c.*,
           -- número no padrão pt-BR: trim_scale tira zeros à direita; vírgula decimal
           replace(trim_scale(abs(c.limite_favoravel))::text, '.', ',')    AS lim_fav_txt,
           replace(trim_scale(abs(c.limite_desfavoravel))::text, '.', ',') AS lim_desf_txt,
           coalesce(' e estiver em até ' || replace(trim_scale(c.teto_favoravel)::text, '.', ',') || '%', '') AS teto_txt,
           replace(to_char(trunc(abs(c.variacao), 2), 'FM999999990.00'), '.', ',') AS var_txt,
           CASE c.unidade WHEN '%' THEN '%' ELSE ' ' || c.unidade END      AS un_txt
    FROM classificado AS c
),
final AS (
    SELECT t.indicador,
           t.data_atual  AS data_referencia,
           t.valor_atual,
           t.data_base,
           t.valor_base,
           t.variacao,
           CASE WHEN t.variacao IS NOT NULL THEN t.unidade END AS unidade_variacao,
           t.sinal,
           CASE
               WHEN t.data_atual IS NULL THEN
                   'Sem dado: indicador sem valor na base'
               WHEN t.variacao IS NULL THEN
                   'Sem dado: sem valor de base há ' || t.meses || ' meses para comparar'
               ELSE
                   CASE WHEN t.variacao < 0 THEN 'Caiu ' || t.var_txt || t.un_txt
                        WHEN t.variacao > 0 THEN 'Subiu ' || t.var_txt || t.un_txt
                        ELSE 'Ficou estável (0,00' || t.un_txt || ')'
                   END
                   || ' em ' || t.meses || ' meses'
                   || ' (favorável se cair ≥ ' || t.lim_fav_txt || t.un_txt || t.teto_txt
                   || '; desfavorável se subir ≥ ' || t.lim_desf_txt || t.un_txt || ')'
           END AS regra
    FROM textos AS t
),
ins AS (
    INSERT INTO gold.termometro_sinal
        (indicador, data_referencia, valor_atual, data_base, valor_base, variacao,
         unidade_variacao, sinal, regra)
    SELECT indicador, data_referencia, valor_atual, data_base, valor_base, variacao,
           unidade_variacao, sinal, regra
    FROM final
    RETURNING sinal
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, nulos, duracao_ms)
SELECT p.execucao_id, 'gold', 'termometro_sinal', 'sucesso', r.total,
       jsonb_build_object('sinal', r.sem_sinal),
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (
    SELECT count(*)::int AS total, count(*) FILTER (WHERE sinal IS NULL)::int AS sem_sinal
    FROM ins
) AS r
WHERE p.execucao_id IS NOT NULL;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id,
           coalesce(nullif(current_setting('radar.data_referencia', true), '')::date, current_date) AS data_referencia
),
contagem AS (
    SELECT max(data_referencia)                                  AS data_referencia,
           count(*) FILTER (WHERE sinal = 'favoravel')::smallint     AS favoraveis,
           count(*) FILTER (WHERE sinal = 'desfavoravel')::smallint  AS desfavoraveis
    FROM gold.termometro_sinal
),
ins AS (
    INSERT INTO gold.termometro_veredito
        (data_referencia, favoraveis, desfavoraveis, veredito)
    SELECT coalesce(c.data_referencia, p.data_referencia),
           c.favoraveis,
           c.desfavoraveis,
           CASE
               WHEN c.favoraveis >= 2 AND c.desfavoraveis = 0 THEN 'Expandir agora'
               WHEN c.desfavoraveis >= 2                      THEN 'Esperar'
               ELSE 'Expandir com cautela'
           END
    FROM contagem AS c
    CROSS JOIN parametros AS p
    RETURNING veredito
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, duracao_ms)
SELECT p.execucao_id, 'gold', 'termometro_veredito', 'sucesso', r.total,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
CROSS JOIN (SELECT count(*)::int AS total FROM ins) AS r
WHERE p.execucao_id IS NOT NULL;
