-- Estatísticas da silver depois da carga (issue #106, spec.md §4 item 11).
--
-- Último arquivo da pasta: roda depois das dimensões e dos fatos, dentro da mesma transação.
-- O ANALYZE pode rodar em transação e conta como vivas as linhas que ela mesma inseriu, então a
-- gold (20_gold) já planeja com o tamanho real das tabelas. Sem ele, quando o autovacuum grava
-- reltuples = 0 (tabela vazia na hora, como nos testes, que são sempre desfeitos), o planejador
-- estima 1 linha e escolhe laços aninhados que não terminam. Em produção vale depois de um upsert
-- grande, antes de o autovacuum alcançar.
--
-- Tabela nova na silver entra aqui (tests/test_silver_fatos.py confere todas as do schema).
ANALYZE silver.dim_calendario,
        silver.dim_indicador,
        silver.dim_regiao,
        silver.dim_uf,
        silver.dim_municipio,
        silver.dim_malha_municipio,
        silver.fato_indicador_municipal,
        silver.fato_indicador_macro;
