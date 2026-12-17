-- Silver: modelo estrela limpo e tipado (spec.md §3.3, ADR-7). Idempotente.
-- Só a estrutura; o preenchimento vem de 10_silver/. Ordem: dimensões antes dos fatos (FKs).

CREATE TABLE IF NOT EXISTS silver.dim_regiao (
    regiao_id smallint   PRIMARY KEY,
    sigla     varchar(2) NOT NULL,
    nome      text       NOT NULL
);

CREATE TABLE IF NOT EXISTS silver.dim_uf (
    uf_id     smallint PRIMARY KEY,
    sigla     char(2)  NOT NULL UNIQUE,
    nome      text     NOT NULL,
    regiao_id smallint NOT NULL REFERENCES silver.dim_regiao (regiao_id)
);

CREATE TABLE IF NOT EXISTS silver.dim_municipio (
    municipio_id   char(7)     PRIMARY KEY,
    nome           text        NOT NULL,
    uf_id          smallint    NOT NULL REFERENCES silver.dim_uf (uf_id),
    mesorregiao_id integer,
    atualizado_em  timestamptz NOT NULL DEFAULT now()
);

-- Uma linha por dia; populada em 10_silver/ com generate_series (spec.md §3.3).
CREATE TABLE IF NOT EXISTS silver.dim_calendario (
    data       date     PRIMARY KEY,
    ano        smallint NOT NULL,
    trimestre  smallint NOT NULL,
    mes        smallint NOT NULL,
    nome_mes   text     NOT NULL,
    inicio_mes date     NOT NULL,
    dia_semana smallint NOT NULL,
    dia_util   boolean  NOT NULL,
    feriado    text
);

-- Catálogo fixo: lugar único dos códigos das fontes (spec.md §13.3). Seed em 05_seed_dim_indicador.sql.
CREATE TABLE IF NOT EXISTS silver.dim_indicador (
    indicador         text    PRIMARY KEY,
    nome              text    NOT NULL,
    unidade           text    NOT NULL,
    periodicidade     text    NOT NULL CHECK (periodicidade IN ('anual', 'mensal', 'diaria')),
    escopo            text    NOT NULL CHECK (escopo IN ('municipal', 'macro')),
    fonte             text    NOT NULL CHECK (fonte IN ('IBGE', 'BCB')),
    agregado          integer,
    variavel          integer,
    serie_sgs         integer,
    data_inicio_carga date,
    classificacao     text
);

CREATE TABLE IF NOT EXISTS silver.fato_indicador_municipal (
    municipio_id    char(7)       NOT NULL REFERENCES silver.dim_municipio (municipio_id),
    ano             smallint      NOT NULL,
    indicador       text          NOT NULL REFERENCES silver.dim_indicador (indicador),
    valor           numeric(18,2),
    -- FK em coluna gerada STORED é aceita pelo PostgreSQL (só ON UPDATE CASCADE/SET NULL/SET DEFAULT não).
    data_referencia date          NOT NULL GENERATED ALWAYS AS (make_date(ano, 1, 1)) STORED
                                  REFERENCES silver.dim_calendario (data),
    atualizado_em   timestamptz   NOT NULL DEFAULT now(),
    PRIMARY KEY (municipio_id, ano, indicador)
);

CREATE TABLE IF NOT EXISTS silver.fato_indicador_macro (
    indicador     text          NOT NULL REFERENCES silver.dim_indicador (indicador),
    data          date          NOT NULL REFERENCES silver.dim_calendario (data),
    valor         numeric(18,6),
    atualizado_em timestamptz   NOT NULL DEFAULT now(),
    PRIMARY KEY (indicador, data)
);

-- Regra de limpeza de toda a silver (spec.md §4 item 4): texto que não é número vira NULL, nunca zero.
-- Cobre os símbolos do IBGE (-, .., ..., X) e vazio. [0-9], e não \d, para não aceitar outros alfabetos.
CREATE OR REPLACE FUNCTION silver.fn_valor_numerico(p_texto text)
RETURNS numeric
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT CASE WHEN p_texto ~ '^-?[0-9]+(\.[0-9]+)?$' THEN p_texto::numeric END
$$;

COMMENT ON TABLE silver.dim_regiao IS 'Cinco regiões do IBGE, da API Localidades (spec.md §3.3)';
COMMENT ON TABLE silver.dim_uf IS 'Vinte e sete UFs; uf_id são os 2 primeiros dígitos do código do município (spec.md §3.3)';
COMMENT ON TABLE silver.dim_municipio IS 'Um município por linha; municipio_id é o código IBGE de 7 dígitos (spec.md §3.3)';
COMMENT ON TABLE silver.dim_calendario IS 'Uma linha por dia, de 2001-01-01 até 31/12 do ano seguinte ao atual (spec.md §3.3)';
COMMENT ON TABLE silver.dim_indicador IS 'Catálogo fixo de indicadores e lugar único dos códigos das fontes (spec.md §3.3, ADR-7, §13.3)';
COMMENT ON TABLE silver.fato_indicador_municipal IS 'Uma linha por município, ano e indicador; valor NULL quando a fonte não informa (spec.md §3.3, §4)';
COMMENT ON TABLE silver.fato_indicador_macro IS 'Uma linha por indicador e data; indicadores mensais usam o dia 1 (spec.md §3.3, §4)';
COMMENT ON COLUMN silver.dim_municipio.mesorregiao_id IS 'Usado no fallback do particionador (spec.md §6)';
COMMENT ON COLUMN silver.dim_calendario.dia_util IS 'Segunda a sexta e não feriado nacional (feriado IS NULL); spec.md §3.3';
COMMENT ON COLUMN silver.dim_calendario.feriado IS 'Nome do feriado nacional (inclusive em fim de semana); NULL em dia comum (spec.md §3.3)';
COMMENT ON COLUMN silver.dim_indicador.classificacao IS 'Filtro classificacao= da API Agregados (ex.: 315[7169]); NULL = sem filtro (spec.md §2.2, §3.3)';
COMMENT ON COLUMN silver.dim_indicador.data_inicio_carga IS 'Início do histórico na carga completa (spec.md §7)';
COMMENT ON COLUMN silver.fato_indicador_municipal.valor IS 'NULL quando a fonte traz -, ... etc.; nunca zero (spec.md §4 item 4)';
COMMENT ON COLUMN silver.fato_indicador_municipal.data_referencia IS 'Coluna gerada: make_date(ano, 1, 1); FK para dim_calendario';
