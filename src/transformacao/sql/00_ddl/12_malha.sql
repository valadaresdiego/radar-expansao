-- Malha municipal do IBGE (API de Malhas v3), para o mapa do ranking (issue #38, PRD R13; spec.md §2.4, §3).
-- Três tabelas, uma por camada, no mesmo arquivo (tudo da malha vive aqui). Idempotente.
-- Roda depois de 10_role_radar_app.sql (ordem alfabética): gold.malha_municipio nasce legível
-- para radar_app pelo ALTER DEFAULT PRIVILEGES de lá; bronze e silver continuam fechadas.

-- Bronze: um GeoJSON (FeatureCollection) por UF, exatamente como veio. Append-only (spec.md §3.2).
-- Colunas comuns do §3.2; partição = (uf_id, qualidade, intrarregiao). Todas NOT NULL (NULL não conflita).
CREATE TABLE IF NOT EXISTS bronze.ibge_malhas (
    id           bigserial   PRIMARY KEY,
    execucao_id  uuid        NOT NULL REFERENCES ops.execucao (execucao_id),
    fonte        text        NOT NULL CHECK (fonte IN ('IBGE', 'BCB')),
    endpoint     text        NOT NULL,
    parametros   jsonb       NOT NULL,
    url          text        NOT NULL,
    coletado_em  timestamptz NOT NULL DEFAULT now(),
    http_status  smallint    NOT NULL,
    payload      jsonb       NOT NULL,
    payload_hash text        NOT NULL,
    uf_id        smallint    NOT NULL,
    qualidade    text        NOT NULL,
    intrarregiao text        NOT NULL,
    CONSTRAINT ibge_malhas_particao_hash_uk UNIQUE (uf_id, qualidade, intrarregiao, payload_hash)
);

-- Versão mais recente por UF (silver) e "quais UFs já têm malha" (coleta incremental).
CREATE INDEX IF NOT EXISTS ibge_malhas_particao_coletado_em_idx
    ON bronze.ibge_malhas (uf_id, qualidade, intrarregiao, coletado_em DESC);

-- Silver: uma geometria por município (a geometria GeoJSON, sem o envelope da Feature).
CREATE TABLE IF NOT EXISTS silver.dim_malha_municipio (
    municipio_id char(7)     PRIMARY KEY REFERENCES silver.dim_municipio (municipio_id),
    geometria    jsonb       NOT NULL,
    atualizado_em timestamptz NOT NULL DEFAULT now()
);

-- Gold: o que o mapa lê. Só municípios com geometria; nome, UF e região desnormalizados.
-- Sincronizada com a silver, só nas linhas que mudam (20_gold/06_malha_municipio.sql, issue #93),
-- sem FK para a silver (§3.4).
CREATE TABLE IF NOT EXISTS gold.malha_municipio (
    municipio_id  char(7)     PRIMARY KEY,
    nome          text        NOT NULL,
    uf_sigla      char(2)     NOT NULL,
    regiao_sigla  varchar(2)  NOT NULL,
    geometria     jsonb       NOT NULL,
    atualizado_em timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS malha_municipio_uf_idx     ON gold.malha_municipio (uf_sigla);
CREATE INDEX IF NOT EXISTS malha_municipio_regiao_idx ON gold.malha_municipio (regiao_sigla);

-- Garante o SELECT mesmo se a tabela existir de antes do ALTER DEFAULT PRIVILEGES (idempotente).
-- Só roda se a role já existe (ela é criada em 10_role_radar_app.sql, que vem antes).
DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'radar_app') THEN
        GRANT SELECT ON gold.malha_municipio TO radar_app;
    END IF;
END
$grant$;
