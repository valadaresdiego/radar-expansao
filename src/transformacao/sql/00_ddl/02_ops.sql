-- Observabilidade do pipeline (spec.md §3.5, §11; PRD R9). Idempotente.
-- Coluna nova numa tabela que já existe: ALTER TABLE ... ADD COLUMN IF NOT EXISTS
-- (o CREATE TABLE IF NOT EXISTS não altera tabelas existentes).

-- Uma linha por execução do pipeline.
CREATE TABLE IF NOT EXISTS ops.execucao (
    execucao_id   uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    iniciado_em   timestamptz NOT NULL DEFAULT now(),
    finalizado_em timestamptz,
    gatilho       text        NOT NULL CHECK (gatilho IN ('agenda', 'manual')),
    escopo        text        NOT NULL CHECK (escopo IN ('bcb', 'ibge', 'todas')),
    modo          text        NOT NULL CHECK (modo IN ('incremental', 'full', 'sem_coleta')),
    status        text        NOT NULL DEFAULT 'rodando'
                              CHECK (status IN ('rodando', 'sucesso', 'parcial', 'falha')),
    erro          text
);

-- Banco criado antes do modo sem_coleta (issue #142): o CREATE TABLE IF NOT EXISTS não troca o CHECK.
ALTER TABLE ops.execucao
    DROP CONSTRAINT IF EXISTS execucao_modo_check,
    ADD CONSTRAINT execucao_modo_check CHECK (modo IN ('incremental', 'full', 'sem_coleta'));

-- Frescor do dashboard: max(finalizado_em) WHERE status = 'sucesso' AND modo <> 'sem_coleta' (spec.md §11).
CREATE INDEX IF NOT EXISTS execucao_status_finalizado_em_idx
    ON ops.execucao (status, finalizado_em DESC);

-- Uma linha por tabela (ou partição de coleta) processada numa execução.
CREATE TABLE IF NOT EXISTS ops.execucao_etapa (
    id                 bigserial   PRIMARY KEY,
    execucao_id        uuid        NOT NULL REFERENCES ops.execucao (execucao_id),
    camada             text        NOT NULL CHECK (camada IN ('bronze', 'silver', 'gold')),
    tabela             text        NOT NULL,
    status             text        NOT NULL CHECK (status IN ('sucesso', 'falha')),
    linhas_inseridas   integer     NOT NULL DEFAULT 0 CHECK (linhas_inseridas >= 0),
    linhas_atualizadas integer     NOT NULL DEFAULT 0 CHECK (linhas_atualizadas >= 0),
    linhas_descartadas integer     NOT NULL DEFAULT 0 CHECK (linhas_descartadas >= 0),
    nulos              jsonb,
    duracao_ms         integer     CHECK (duracao_ms >= 0),
    detalhe            text,
    registrado_em      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS execucao_etapa_execucao_id_idx
    ON ops.execucao_etapa (execucao_id);

-- Resultado de cada checagem de qualidade (spec.md §11).
CREATE TABLE IF NOT EXISTS ops.checagem_qualidade (
    id            bigserial   PRIMARY KEY,
    execucao_id   uuid        NOT NULL REFERENCES ops.execucao (execucao_id),
    camada        text        NOT NULL CHECK (camada IN ('bronze', 'silver', 'gold')),
    checagem      text        NOT NULL,
    bloqueante    boolean     NOT NULL,
    passou        boolean     NOT NULL,
    detalhe       text,
    registrado_em timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS checagem_qualidade_execucao_id_idx
    ON ops.checagem_qualidade (execucao_id);

COMMENT ON TABLE ops.execucao IS 'Uma linha por execução do pipeline (spec.md §3.5)';
COMMENT ON TABLE ops.execucao_etapa IS 'Linhas, nulos e erros por tabela ou partição de cada execução (spec.md §3.5, §4, §6.3)';
COMMENT ON TABLE ops.checagem_qualidade IS 'Checagens de qualidade por execução (spec.md §11)';
COMMENT ON COLUMN ops.execucao_etapa.detalhe IS 'Na falha de coleta: URL e mensagem de erro (spec.md §6.3)';
COMMENT ON COLUMN ops.execucao_etapa.linhas_descartadas IS 'Ex.: linhas de município fora de silver.dim_municipio (spec.md §4 item 5)';
COMMENT ON COLUMN ops.execucao_etapa.nulos IS 'Nulos por indicador, ex.: {"populacao_estimada": 1} (spec.md §4 item 10)';
