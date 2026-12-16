-- gold.malha_municipio: geometria + nome, UF e região de cada município com malha
-- (spec.md §3.4; issue #38, PRD R13).
-- Sincronizada com a silver, e não reconstruída (issue #93): só escreve a linha que entrou, mudou ou
-- saiu. O estado final é o mesmo de um TRUNCATE + INSERT, na mesma transação da gold (§1.3), mas a
-- execução do BCB, em que a malha nunca muda, não regrava os ~4,7 MB de geometria (tupla morta e WAL).
-- Três CTEs sobre o mesmo instantâneo e conjuntos disjuntos: apagadas (na gold, fora da silver),
-- atualizadas (nas duas, com alguma coluna diferente) e inseridas (na silver, fora da gold).
-- Não usa INSERT ... ON CONFLICT DO UPDATE WHERE: ele trava toda linha em conflito antes do WHERE,
-- e essa trava grava WAL nas ~5.570 linhas mesmo sem mudança.
-- Município sem geometria na silver não entra (não há o que desenhar); o mapa o trata como
-- "sem malha". Sem malha na silver, a tabela fica vazia e o app avisa.
-- Com radar.execucao_id definido, grava a etapa em ops.execucao_etapa (spec.md §11).

WITH parametros AS (
    SELECT nullif(current_setting('radar.execucao_id', true), '')::uuid AS execucao_id
),
desejadas AS (
    SELECT g.municipio_id, m.nome, u.sigla AS uf_sigla, r.sigla AS regiao_sigla, g.geometria
    FROM silver.dim_malha_municipio AS g
    JOIN silver.dim_municipio AS m ON m.municipio_id = g.municipio_id
    JOIN silver.dim_uf        AS u ON u.uf_id        = m.uf_id
    JOIN silver.dim_regiao    AS r ON r.regiao_id    = u.regiao_id
),
apagadas AS (
    DELETE FROM gold.malha_municipio AS o
    WHERE NOT EXISTS (SELECT 1 FROM desejadas AS d WHERE d.municipio_id = o.municipio_id)
    RETURNING 1
),
atualizadas AS (
    UPDATE gold.malha_municipio AS o
    SET nome = d.nome, uf_sigla = d.uf_sigla, regiao_sigla = d.regiao_sigla,
        geometria = d.geometria, atualizado_em = now()
    FROM desejadas AS d
    WHERE d.municipio_id = o.municipio_id
      AND (o.nome, o.uf_sigla, o.regiao_sigla, o.geometria)
          IS DISTINCT FROM (d.nome, d.uf_sigla, d.regiao_sigla, d.geometria)
    RETURNING 1
),
inseridas AS (
    INSERT INTO gold.malha_municipio (municipio_id, nome, uf_sigla, regiao_sigla, geometria)
    SELECT d.municipio_id, d.nome, d.uf_sigla, d.regiao_sigla, d.geometria
    FROM desejadas AS d
    WHERE NOT EXISTS (SELECT 1 FROM gold.malha_municipio AS o WHERE o.municipio_id = d.municipio_id)
    RETURNING 1
),
contagem AS (
    SELECT (SELECT count(*) FROM inseridas)::int   AS inseridas,
           (SELECT count(*) FROM atualizadas)::int AS atualizadas,
           (SELECT count(*) FROM apagadas)::int    AS apagadas
)
INSERT INTO ops.execucao_etapa
    (execucao_id, camada, tabela, status, linhas_inseridas, linhas_atualizadas, duracao_ms, detalhe)
SELECT p.execucao_id, 'gold', 'malha_municipio', 'sucesso', c.inseridas, c.atualizadas,
       round(extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000)::int,
       CASE WHEN c.apagadas > 0 THEN c.apagadas || ' removida(s): sem geometria na silver' END
FROM parametros AS p
CROSS JOIN contagem AS c
WHERE p.execucao_id IS NOT NULL;
