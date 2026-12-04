-- gold.vw_fonte_indicador_macro: fonte de cada indicador macro (Selic, dólar, IPCA) para a legenda do
-- Termômetro (spec.md §3.4; PRD R7; issue #65). Idempotente.
-- Lê silver.dim_indicador, o lugar único dos códigos (§13.3): o app não guarda código de série.
-- Permissão: a view pertence a quem roda a DDL (postgres) e roda com os direitos do dono, então a
-- radar_app lê a view sem ter acesso à silver (REVOKE em silver continua valendo). Não usar
-- security_invoker. Roda depois de 10_role_radar_app.sql (ordem alfabética): o SELECT vem do
-- ALTER DEFAULT PRIVILEGES daquele arquivo.
-- indicador = nome em silver.dim_indicador (selic_meta, dolar, ipca_mensal, ipca_12m);
-- codigo = série do SGS (BCB) ou tabela/agregado (IBGE); rotulo = texto pronto, ex.: BCB/SGS 432.

CREATE OR REPLACE VIEW gold.vw_fonte_indicador_macro AS
SELECT indicador,
       fonte,
       coalesce(serie_sgs, agregado)::text AS codigo,
       CASE fonte
           WHEN 'BCB' THEN 'BCB/SGS ' || serie_sgs
           ELSE fonte || ' ' || agregado
       END AS rotulo
FROM silver.dim_indicador
WHERE escopo = 'macro';

COMMENT ON VIEW gold.vw_fonte_indicador_macro IS
    'Fonte de cada indicador macro, vinda de silver.dim_indicador: BCB/SGS 432, BCB/SGS 10813, IBGE 7060 (spec.md §3.4; PRD R7)';
