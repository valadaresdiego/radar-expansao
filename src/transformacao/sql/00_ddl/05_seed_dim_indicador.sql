-- Seed de silver.dim_indicador (spec.md §3.3, ADR-7). Idempotente: reexecutar atualiza os campos.
-- Lugar único dos códigos das fontes (agregado/variável do IBGE, série do SGS).
-- data_inicio_carga: BCB desde 2019-01-01 (§2.3); IBGE = primeiro período disponível da
-- tabela (§2.2), que é o que a carga completa busca ("todos os períodos").

INSERT INTO silver.dim_indicador
    (indicador, nome, unidade, periodicidade, escopo, fonte, agregado, variavel, serie_sgs, data_inicio_carga, classificacao)
VALUES
    ('populacao_estimada', 'População residente estimada', 'pessoas', 'anual', 'municipal', 'IBGE', 6579, 9324, NULL, DATE '2001-01-01', NULL),
    ('populacao_censo', 'População residente (Censo 2022)', 'pessoas', 'anual', 'municipal', 'IBGE', 4709, 93, NULL, DATE '2022-01-01', NULL),
    ('pib', 'PIB municipal a preços correntes', 'mil reais', 'anual', 'municipal', 'IBGE', 5938, 37, NULL, DATE '2002-01-01', NULL),
    ('ipca_mensal', 'IPCA, variação mensal', '%', 'mensal', 'macro', 'IBGE', 7060, 63, NULL, DATE '2020-01-01', '315[7169]'),
    ('ipca_12m', 'IPCA, variação acumulada em 12 meses', '%', 'mensal', 'macro', 'IBGE', 7060, 2265, NULL, DATE '2020-01-01', '315[7169]'),
    ('selic_meta', 'Taxa Selic meta', '% a.a.', 'diaria', 'macro', 'BCB', NULL, NULL, 432, DATE '2019-01-01', NULL),
    ('dolar', 'Taxa de câmbio livre, dólar americano (compra)', 'R$/US$', 'diaria', 'macro', 'BCB', NULL, NULL, 10813, DATE '2019-01-01', NULL)
ON CONFLICT (indicador) DO UPDATE SET
    nome              = EXCLUDED.nome,
    unidade           = EXCLUDED.unidade,
    periodicidade     = EXCLUDED.periodicidade,
    escopo            = EXCLUDED.escopo,
    fonte             = EXCLUDED.fonte,
    agregado          = EXCLUDED.agregado,
    variavel          = EXCLUDED.variavel,
    serie_sgs         = EXCLUDED.serie_sgs,
    data_inicio_carga = EXCLUDED.data_inicio_carga,
    classificacao     = EXCLUDED.classificacao;
