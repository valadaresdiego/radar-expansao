# Instruções para agentes

## Sempre
1. Antes de qualquer tarefa, leia `prd.md` e `spec.md`. `Contexto.md` é o enunciado do desafio: se a spec ou o PRD divergirem dele, ele vence, e quem se corrige é a spec. Mapa requisito → solução: `spec.md` §0.3.
2. Mudou o modelo de dados ou uma regra de negócio (tabela, coluna, tipo, fórmula, peso, código de série)? Atualize o `spec.md` no mesmo commit.
3. Uma tabela gold nova só entra se responder a uma pergunta do PRD; registre-a em `spec.md` §0.2.
4. Variável de ambiente nova vai para `.env.example` e para `spec.md` §10.
5. DDL idempotente (`IF NOT EXISTS`, `CREATE OR REPLACE`); silver por upsert; gold reconstruída dentro de uma transação (`spec.md` §1.3).
6. Toda chamada HTTP passa por `src/ingestao/http.py` (retry, timeout, try/except).
7. Valor ausente da fonte vira `NULL`.
8. A regra do ranking vive só em `gold.fn_ranking`; os pesos vêm de `gold.pesos_ranking` e a faixa de população padrão, de `gold.faixa_ranking`.
9. Testes rodam sem rede: `responses` + fixtures reais em `tests/fixtures/`. Ao relatar testes, cole a saída literal do `pytest`; se não rodou, diga que não rodou.
10. As tarefas do projeto ficam no GitHub Issues (`gh issue list`, `gh issue view <n>`). Trabalhe a partir da issue e vincule o commit a ela (ver Commits).
11. Tarefa de operação (workflows, secrets, deploy, avisos, app publicado, versões das dependências)? Leia também `docs/operacao.md` e atualize-o no mesmo commit se o roteiro mudar.
12. O `spec.md` descreve só o estado atual. O histórico (como era antes, medições, alternativas descartadas) vai na issue ou numa ADR curta (`spec.md` §13.1). Não renumere as seções: o código as cita.
13. Surgiu algum novo ajuste ou feature, registre como backlog nas issues do GitHub (`gh issue create`).

## Nunca
| Nunca | Faça no lugar |
|---|---|
| `DELETE`, `UPDATE` ou `TRUNCATE` em `bronze.*`; `DROP` de tabela bronze | Bronze é append-only. Corrija na silver/gold ou colete de novo. |
| Chave, senha ou connection string no código, em commit, log ou fixture | `.env` local, GitHub Secrets ou `st.secrets`, lidos por `src/config.py`. |
| Alterar o modelo sem atualizar o `spec.md` | Spec e código no mesmo commit. |
| Editar `Contexto.md` | É o enunciado. Ajuste a spec. |
| Trocar ausente (`-`, `...`) por zero | `NULL`. |
| Pesos ou regra do ranking fixos em Python ou no app | Ler de `gold.pesos_ranking` / `gold.fn_ranking`. |
| Dashboard lendo `bronze`/`silver` ou usando `SUPABASE_DB_URL` | Role `radar_app` via `SUPABASE_DB_URL_APP`. |
| Testes apontando para o banco de produção | `TEST_DB_URL`. |

## Estrutura de pastas
Árvore completa: `spec.md` §9.2.

| Onde | O que vai |
|---|---|
| `src/ingestao/` | Python + `requests`: chamadas às APIs e gravação na bronze, sem transformar. |
| `src/transformacao/runner.py` | Executa os `.sql` em ordem. |
| `src/transformacao/sql/00_ddl/` | Schemas, tabelas, seeds, `gold.fn_ranking`. |
| `src/transformacao/sql/10_silver/` | Bronze → silver. |
| `src/transformacao/sql/20_gold/` | Silver → gold, numa transação. |
| `src/transformacao/sql/90_qualidade/` | Checagens gravadas em `ops.checagem_qualidade`. |
| `src/app/` | Streamlit. Lê só `gold` (e `ops` na página Status). |
| `src/pipeline.py`, `src/config.py`, `src/db.py` | CLI do pipeline, leitura do `.env`, conexão. |
| `src/conferir_app.py` | Abre as páginas do app publicado num navegador headless; só o `conferir_app.yml` o roda. |
| `src/criterios.py` | Os 4 critérios do ranking (textos) e a regra do "principal motivo". O app e o pipeline importam daqui; sem `streamlit` nem `pandas`. |
| `src/resumo_ia.py` | Resumo por IA (R15): passo do pipeline depois da gold; único módulo que usa `GROQ_API_KEY`. |
| `.github/workflows/` | `bcb.yml` e `ibge.yml` (cron), que chamam os passos do `pipeline.yml`; `avisos.yml` (abre issue de falha, execução parcial ou inatividade); `ci.yml` (lint e testes em todo PR, sem secrets); `conferir_app.yml` (confere o app publicado depois do deploy). |
| `tests/` | pytest; `tests/fixtures/` guarda respostas reais das APIs em JSON. |
| `prompts/` | Prompts versionados. |
| `docs/` | `operacao.md`: roteiro de quem mantém o Radar no ar. |

Toda transformação é SQL dentro do banco (ELT): o Python só coleta e orquestra.

## Convenções de nomes
Tudo em português, `snake_case`, sem acento. Tipos das colunas: `spec.md` §3.1.

**Banco**
- Schema = camada: `bronze`, `silver`, `gold`, `ops`.
- Bronze: `<fonte>_<api>` (`ibge_agregados`, `bcb_sgs`).
- Silver: `dim_<entidade>` e `fato_<assunto>`.
- Gold: o nome diz o que a tabela responde (`ranking_expansao`); views com `vw_`, funções com `fn_`.
- Chaves `<entidade>_id`; `municipio_id` é `char(7)`.
- Instantes terminam em `_em` (`coletado_em`) e são `timestamptz` em UTC.
- Unidade no nome quando não é óbvia: `pib_mil_reais`, `cagr_pop_pct`.
- Ano de referência em `ano_<indicador>`, fonte em `fonte_<indicador>`.

**Arquivos**
- SQL: `NN_<tabela>.sql`, porque o runner executa em ordem alfabética (`01_dim_calendario.sql`).
- Páginas Streamlit: `N_Nome.py` (`1_Ranking.py`).
- Testes: `tests/test_<modulo>.py`.
- Fixtures: `<fonte>_<codigo>_<recorte>.json` (`ibge_6579_mg.json`, `bcb_432.json`).

**Python**
- Módulos e funções em `snake_case`; funções começam com verbo (`coletar_agregado`, `montar_url`).
- Constantes e variáveis de ambiente em `MAIUSCULAS`, com prefixo da fonte quando houver (`IBGE_LIMITE_VALORES`).

## Branches
A `main` só recebe merges; o desenvolvimento acontece numa branch de trabalho.
1. Antes da primeira edição, atualize a `main` e crie a branch a partir dela: `<tipo>/<issue>-<descricao-curta>` (`feat/12-coletor-sgs`), com o mesmo `<tipo>` dos commits.
2. Commits vão para essa branch.
3. Tarefa concluída e pedida pelo usuário: push da branch e pull request para a `main` (`gh pr create`), com a issue no corpo (`Closes #12`).
4. Merge pelo PR (`gh pr merge --merge --delete-branch`) só com aprovação do usuário.

## Commits
Formato `<tipo>(<escopo>): <descrição>`.
- Tipo: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`.
- Escopo: `ingestao`, `transformacao`, `app`, `spec`, `agents`, …
- Descrição em português, no imperativo, até 72 caracteres, sem ponto final: `feat(ingestao): cria coletor do SGS`.
- Corpo: um item por arquivo, dizendo o que mudou e por quê.
- Commit ligado a uma issue cita o número no corpo: `Refs #12` (avança a tarefa) ou `Closes #12` (conclui e fecha a issue).
- Um assunto por commit. Mudança de modelo leva o `spec.md` junto.
- Commit e push só quando o usuário pedir.
- Commit feito por agente termina com o trailer `Co-Authored-By` do agente.
