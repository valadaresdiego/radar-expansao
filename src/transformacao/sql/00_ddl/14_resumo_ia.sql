-- gold.resumo_ia: resumo em linguagem natural do ranking, por recorte (PRD R15; spec.md §3.4, §11.1).
-- Gerado pelo pipeline DEPOIS do COMMIT da gold (src/resumo_ia.py), nunca pelo app: a chave da API de
-- IA não pode ir para o app público. Idempotente (IF NOT EXISTS).
--
-- Fora da transação da gold: as 20_gold/*.sql NÃO truncam esta tabela. Ela guarda o último resumo
-- válido de cada recorte; uma falha da IA ou da validação de números mantém o anterior.
-- Escrita só pelo pipeline (role postgres); a role radar_app só lê.

CREATE TABLE IF NOT EXISTS gold.resumo_ia (
    recorte_tipo  text        NOT NULL CHECK (recorte_tipo IN ('brasil', 'regiao', 'uf')),
    recorte       text        NOT NULL,           -- BR, sigla da região ou sigla da UF
    texto         text        NOT NULL,           -- parágrafo já validado (todo número existe em "entrada")
    modelo        text        NOT NULL,           -- ex.: openai/gpt-oss-120b
    prompt_versao text        NOT NULL,           -- versão de prompts/resumo_ranking.md
    entrada_hash  text        NOT NULL,           -- sha256(entrada canônica + prompt_versao + modelo)
    entrada       jsonb       NOT NULL,           -- exatamente o que a IA recebeu (e a base da validação)
    gerado_em     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (recorte_tipo, recorte)
);

COMMENT ON TABLE gold.resumo_ia IS
    'Resumo por IA do ranking de cada recorte (PRD R15). Não é truncada pela gold; só o pipeline escreve.';

-- A role do dashboard já herda o SELECT pelo ALTER DEFAULT PRIVILEGES de 10_role_radar_app.sql;
-- o GRANT explícito deixa claro o contrato e cobre tabela criada por outra role.
GRANT SELECT ON gold.resumo_ia TO radar_app;
