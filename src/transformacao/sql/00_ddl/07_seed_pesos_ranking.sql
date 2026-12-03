-- Seed de gold.pesos_ranking (spec.md §3.4): vertical 'academia'.
-- DO NOTHING (e não DO UPDATE): reexecutar a DDL não sobrescreve um peso ajustado direto no banco (R11).
-- Soma = 1 por vertical; a checagem fica em 90_qualidade (§11).

INSERT INTO gold.pesos_ranking (vertical, criterio, peso)
VALUES
    ('academia', 'populacao',       0.30),
    ('academia', 'pib_per_capita',  0.30),
    ('academia', 'crescimento_pop', 0.25),
    ('academia', 'dinamismo',       0.15)
ON CONFLICT (vertical, criterio) DO NOTHING;
