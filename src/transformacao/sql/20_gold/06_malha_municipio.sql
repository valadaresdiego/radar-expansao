-- gold.malha_municipio: geometria + nome, UF e região de cada município com malha
-- (spec.md §3.4; issue #38, PRD R13). Gold é reconstruída: TRUNCATE + INSERT (§1.3).
-- Município sem geometria na silver não entra (não há o que desenhar); o mapa o trata como
-- "sem malha". Sem malha na silver, a tabela fica vazia e o app avisa.
-- Com radar.execucao_id definido, grava a etapa em ops.execucao_etapa (spec.md §11).

TRUNCATE gold.malha_municipio;

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
gravadas AS (
    INSERT INTO gold.malha_municipio (municipio_id, nome, uf_sigla, regiao_sigla, geometria)
    SELECT g.municipio_id, m.nome, u.sigla, r.sigla, g.geometria
    FROM silver.dim_malha_municipio AS g
    JOIN silver.dim_municipio AS m ON m.municipio_id = g.municipio_id
    JOIN silver.dim_uf        AS u ON u.uf_id        = m.uf_id
    JOIN silver.dim_regiao    AS r ON r.regiao_id    = u.regiao_id
    RETURNING 1
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, duracao_ms)
SELECT p.execucao_id, 'gold', 'malha_municipio', 'sucesso',
       (SELECT count(*) FROM gravadas)::int,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int
FROM parametros AS p
WHERE p.execucao_id IS NOT NULL;
