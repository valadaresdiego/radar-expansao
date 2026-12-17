-- gold.faixa_ranking: faixa de população padrão do ranking, por vertical (spec.md §3.4, issue #143).
-- Lugar único do "100 a 500 mil": gold.fn_ranking, o app, o resumo por IA e a checagem
-- ranking_recortes_elegiveis leem daqui. Arquivo próprio, antes do 09_fn_ranking.sql, que depende da tabela.

CREATE TABLE IF NOT EXISTS gold.faixa_ranking (
    vertical text    PRIMARY KEY,
    pop_min  integer NOT NULL CHECK (pop_min >= 0),
    pop_max  integer NOT NULL,
    CHECK (pop_min <= pop_max)
);

-- DO NOTHING (e não DO UPDATE): reexecutar a DDL não sobrescreve uma faixa ajustada direto no banco.
INSERT INTO gold.faixa_ranking (vertical, pop_min, pop_max)
VALUES ('academia', 100000, 500000)
ON CONFLICT (vertical) DO NOTHING;

COMMENT ON TABLE gold.faixa_ranking IS
    'Faixa de população padrão do ranking, por vertical, em habitantes (spec.md §3.4, §5.3)';
