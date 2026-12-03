-- Schemas das camadas (spec.md §3). Idempotente.
-- Nenhum deles entra na lista de schemas expostos do PostgREST (spec.md §13.2).

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS ops;

COMMENT ON SCHEMA bronze IS 'Resposta bruta das APIs, append-only (spec.md §3.2)';
COMMENT ON SCHEMA silver IS 'Modelo estrela limpo e tipado (spec.md §3.3)';
COMMENT ON SCHEMA gold   IS 'Tabelas prontas para o dashboard (spec.md §3.4)';
COMMENT ON SCHEMA ops    IS 'Execuções, etapas e checagens de qualidade (spec.md §3.5)';
