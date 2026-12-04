-- Gold: tabelas prontas para o dashboard (spec.md §3.4). Idempotente.
-- Só a estrutura; o preenchimento vem de 20_gold/ (TRUNCATE + INSERT numa transação).
-- Sem FK para a silver: a gold é truncada e reconstruída a cada execução (§1.3).
-- Fora daqui: a view gold.vw_regiao_pib_alto (08_vw_regiao_pib_alto.sql) e gold.fn_ranking (09_fn_ranking.sql).
-- Sem GRANT aqui: os privilégios da role radar_app ficam em 10_role_radar_app.sql (#24).

CREATE TABLE IF NOT EXISTS gold.indicadores_municipio (
    municipio_id          char(7)       PRIMARY KEY,
    nome                  text,
    uf_sigla              text,
    regiao_sigla          text,
    regiao_nome           text,
    populacao             integer,
    ano_populacao         smallint,
    cagr_pop_pct          numeric(8,4),
    janela_pop            text,
    pib_mil_reais         numeric(18,2),
    pib_per_capita        numeric(14,2),
    ano_pib               smallint,
    cresc_real_pib_pc_pct numeric(8,4),
    janela_pib            text,
    pib_pc_uf             numeric(14,2),
    acima_media_uf        boolean,
    pib_pc_alto           boolean,
    dados_suficientes     boolean,
    motivo_exclusao       text,
    fonte_populacao       text,
    fonte_pib             text,
    atualizado_em         timestamptz   NOT NULL DEFAULT now()
);

-- Pesos do ranking: único lugar onde vivem (AGENTS.md regra 8). A soma = 1 por vertical
-- é checada em 90_qualidade (§11), não por constraint, para permitir editar pesos um a um.
CREATE TABLE IF NOT EXISTS gold.pesos_ranking (
    vertical text         NOT NULL,
    criterio text         NOT NULL CHECK (criterio IN ('populacao', 'pib_per_capita', 'crescimento_pop', 'dinamismo')),
    peso     numeric(5,4) NOT NULL CHECK (peso BETWEEN 0 AND 1),
    PRIMARY KEY (vertical, criterio)
);

-- Sem coluna vertical: na v1 só existe 'academia' (§3.4).
CREATE TABLE IF NOT EXISTS gold.ranking_expansao (
    recorte_tipo         text         NOT NULL CHECK (recorte_tipo IN ('brasil', 'regiao', 'uf')),
    recorte              text         NOT NULL,
    municipio_id         char(7)      NOT NULL,
    nome                 text,
    uf_sigla             text,
    regiao_sigla         text,
    pctl_populacao       numeric(6,2),
    pctl_pib_pc          numeric(6,2),
    pctl_cresc_pop       numeric(6,2),
    pctl_dinamismo       numeric(6,2),
    contrib_populacao    numeric(6,2),
    contrib_pib_pc       numeric(6,2),
    contrib_cresc_pop    numeric(6,2),
    contrib_dinamismo    numeric(6,2),
    score                numeric(6,2),
    posicao              integer,
    PRIMARY KEY (recorte_tipo, recorte, municipio_id)
);

-- numeric sem precisão, como na spec (valores das séries do BCB/IBGE).
CREATE TABLE IF NOT EXISTS gold.contexto_macro (
    mes           date    PRIMARY KEY,
    selic_meta    numeric,
    dolar_fim_mes numeric,
    dolar_media   numeric,
    ipca_mensal   numeric,
    ipca_12m      numeric
);

CREATE TABLE IF NOT EXISTS gold.termometro_sinal (
    indicador        text    PRIMARY KEY CHECK (indicador IN ('selic', 'ipca_12m', 'dolar')),
    data_referencia  date,
    valor_atual      numeric,
    data_base        date,
    valor_base       numeric,
    variacao         numeric,
    unidade_variacao text    CHECK (unidade_variacao IN ('p.p.', '%')),
    sinal            text    CHECK (sinal IN ('favoravel', 'neutro', 'desfavoravel')),
    regra            text
);

CREATE TABLE IF NOT EXISTS gold.termometro_veredito (
    data_referencia date        PRIMARY KEY,
    favoraveis      smallint,
    desfavoraveis   smallint,
    veredito        text        CHECK (veredito IN ('Expandir agora', 'Expandir com cautela', 'Esperar')),
    calculado_em    timestamptz NOT NULL DEFAULT now()
);
