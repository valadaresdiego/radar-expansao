-- Camada bronze: resposta bruta das APIs, append-only (spec.md §1.3, §3.2). Idempotente.
-- Nunca há UPDATE, DELETE, TRUNCATE ou DROP aqui. A idempotência da coleta vem do UNIQUE com
-- payload_hash: INSERT ... ON CONFLICT ON CONSTRAINT <nome> DO NOTHING.
-- Todas as colunas comuns são NOT NULL: a bronze só grava uma resposta que chegou.
-- As colunas do UNIQUE também precisam ser NOT NULL, porque NULL nunca conflita com NULL
-- e deixaria passar uma duplicata.

-- Cadastro de municípios (IBGE Localidades, view=nivelado). Sem partição: uma resposta por coleta.
CREATE TABLE IF NOT EXISTS bronze.ibge_localidades (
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
    CONSTRAINT ibge_localidades_payload_hash_uk UNIQUE (payload_hash)
);

-- Versão mais recente da resposta (spec.md §4 item 1).
CREATE INDEX IF NOT EXISTS ibge_localidades_coletado_em_idx
    ON bronze.ibge_localidades (coletado_em DESC);

-- População, PIB e IPCA (IBGE Agregados v3). Partição = (agregado, variavel, localidades, periodos).
CREATE TABLE IF NOT EXISTS bronze.ibge_agregados (
    id             bigserial   PRIMARY KEY,
    execucao_id    uuid        NOT NULL REFERENCES ops.execucao (execucao_id),
    fonte          text        NOT NULL CHECK (fonte IN ('IBGE', 'BCB')),
    endpoint       text        NOT NULL,
    parametros     jsonb       NOT NULL,
    url            text        NOT NULL,
    coletado_em    timestamptz NOT NULL DEFAULT now(),
    http_status    smallint    NOT NULL,
    payload        jsonb       NOT NULL,
    payload_hash   text        NOT NULL,
    agregado       integer     NOT NULL,
    variavel       integer     NOT NULL,
    localidades    text        NOT NULL,
    uf_id          smallint,
    mesorregiao_id integer,
    periodos       text        NOT NULL,
    CONSTRAINT ibge_agregados_particao_hash_uk
        UNIQUE (agregado, variavel, localidades, periodos, payload_hash)
);

-- DISTINCT ON (agregado, variavel, localidades, periodos) ... ORDER BY ..., coletado_em DESC.
CREATE INDEX IF NOT EXISTS ibge_agregados_particao_coletado_em_idx
    ON bronze.ibge_agregados (agregado, variavel, localidades, periodos, coletado_em DESC);

-- Cenário econômico (BCB SGS). Partição = (serie_codigo, data_inicial, data_final).
CREATE TABLE IF NOT EXISTS bronze.bcb_sgs (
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
    serie_codigo integer     NOT NULL,
    data_inicial date        NOT NULL,
    data_final   date        NOT NULL,
    CONSTRAINT bcb_sgs_particao_hash_uk
        UNIQUE (serie_codigo, data_inicial, data_final, payload_hash)
);

CREATE INDEX IF NOT EXISTS bcb_sgs_particao_coletado_em_idx
    ON bronze.bcb_sgs (serie_codigo, data_inicial, data_final, coletado_em DESC);

COMMENT ON TABLE bronze.ibge_localidades IS 'Resposta bruta do IBGE Localidades (view=nivelado), append-only (spec.md §3.2)';
COMMENT ON TABLE bronze.ibge_agregados IS 'Resposta bruta do IBGE Agregados v3 por partição de coleta, append-only (spec.md §3.2, §6.2)';
COMMENT ON TABLE bronze.bcb_sgs IS 'Resposta bruta do BCB SGS por série e janela de datas, append-only (spec.md §3.2)';

COMMENT ON COLUMN bronze.ibge_localidades.payload_hash IS 'SHA-256 do corpo da resposta; a mesma resposta não gera linha nova (spec.md §3.2)';
COMMENT ON COLUMN bronze.ibge_localidades.parametros IS 'Query string como objeto jsonb';
COMMENT ON COLUMN bronze.ibge_localidades.endpoint IS 'Caminho sem query string';
COMMENT ON COLUMN bronze.ibge_localidades.url IS 'URL completa chamada (reproduz a requisição)';

COMMENT ON COLUMN bronze.ibge_agregados.payload_hash IS 'SHA-256 do corpo da resposta; revisão da fonte gera hash novo e fica ao lado da antiga';
COMMENT ON COLUMN bronze.ibge_agregados.parametros IS 'Query string como objeto jsonb';
COMMENT ON COLUMN bronze.ibge_agregados.endpoint IS 'Caminho sem query string';
COMMENT ON COLUMN bronze.ibge_agregados.url IS 'URL completa chamada (reproduz a requisição)';
COMMENT ON COLUMN bronze.ibge_agregados.localidades IS 'Ex.: N6[N3[31]]; N6[N7[3101]] no fallback; N1[all] no IPCA';
COMMENT ON COLUMN bronze.ibge_agregados.uf_id IS 'NULL no IPCA (não particionado por UF)';
COMMENT ON COLUMN bronze.ibge_agregados.mesorregiao_id IS 'Só preenchido no fallback por mesorregião (spec.md §6)';
COMMENT ON COLUMN bronze.ibge_agregados.periodos IS 'Ex.: 2024|2025|2026 ou 202609|202610';

COMMENT ON COLUMN bronze.bcb_sgs.payload_hash IS 'SHA-256 do corpo da resposta; a mesma resposta não gera linha nova';
COMMENT ON COLUMN bronze.bcb_sgs.parametros IS 'Query string como objeto jsonb';
COMMENT ON COLUMN bronze.bcb_sgs.endpoint IS 'Caminho sem query string';
COMMENT ON COLUMN bronze.bcb_sgs.url IS 'URL completa chamada (reproduz a requisição)';
COMMENT ON COLUMN bronze.bcb_sgs.serie_codigo IS '432 (Selic meta) ou 10813 (dólar)';
