-- Role somente leitura do dashboard (spec.md §9.5, §13.2; ADR-6; AGENTS.md "Nunca").
-- O link do app é público: ele conecta só como radar_app (SUPABASE_DB_URL_APP), que enxerga
-- gold e ops e nada de bronze/silver. Idempotente: pode rodar a cada "runner --ddl".
--
-- SEM SENHA AQUI: a senha é definida à mão no deploy (issue #32), fora do repositório:
--   ALTER ROLE radar_app PASSWORD '<senha>';
-- Sem senha a role existe, mas não consegue autenticar por senha.
--
-- Roda depois de 06_gold.sql, 08_vw_regiao_pib_alto.sql e 09_fn_ranking.sql (ordem alfabética),
-- então as tabelas, a view e a função já existem quando os GRANTs são aplicados.

-- Roles são do cluster, não do banco: cria só se ainda não existe.
DO $role$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'radar_app') THEN
        CREATE ROLE radar_app LOGIN;
    END IF;
END
$role$;

COMMENT ON ROLE radar_app IS
    'Dashboard Streamlit (público): somente leitura em gold e ops; sem bronze/silver (spec.md §13.2)';

-- Defesa extra: toda transação da role nasce READ ONLY (vale a partir do próximo login).
ALTER ROLE radar_app SET default_transaction_read_only = on;

-- gold: tabelas e views (inclui gold.vw_regiao_pib_alto) e a função do ranking.
-- gold.vw_fonte_indicador_macro (11_...) é criada depois e herda o SELECT do ALTER DEFAULT PRIVILEGES abaixo.
GRANT USAGE ON SCHEMA gold TO radar_app;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO radar_app;
GRANT EXECUTE ON FUNCTION gold.fn_ranking(text, text, int, int, text, jsonb) TO radar_app;
GRANT EXECUTE ON FUNCTION gold.fn_pesos_ranking(text, jsonb) TO radar_app;

-- ops: página Status e banner de frescor (spec.md §8, §11).
GRANT USAGE ON SCHEMA ops TO radar_app;
GRANT SELECT ON ALL TABLES IN SCHEMA ops TO radar_app;

-- Tabelas e views criadas no futuro pela role que roda esta DDL (postgres) já nascem legíveis.
ALTER DEFAULT PRIVILEGES IN SCHEMA gold GRANT SELECT ON TABLES TO radar_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA ops  GRANT SELECT ON TABLES TO radar_app;

-- bronze e silver: nada. Os REVOKEs desfazem qualquer GRANT dado à mão por engano.
REVOKE ALL ON ALL TABLES IN SCHEMA bronze FROM radar_app;
REVOKE ALL ON ALL TABLES IN SCHEMA silver FROM radar_app;
REVOKE ALL ON SCHEMA bronze FROM radar_app;
REVOKE ALL ON SCHEMA silver FROM radar_app;
