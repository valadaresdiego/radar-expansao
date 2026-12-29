# Radar de Expansão

**Dashboard público:** https://expansion-radar.streamlit.app/

> Se o app estiver hibernando (Streamlit Community Cloud, sem acessos recentes), clique em "Yes, get this app back up!" e aguarde cerca de um minuto. Os dados não são afetados.

O Radar de Expansão coleta dados oficiais e gratuitos do **IBGE** e do **Banco Central** e responde duas perguntas para uma rede de academias de porte médio que quer sair das capitais rumo às cidades médias do interior:

1. **Onde abrir:** um ranking de municípios com maior potencial para uma nova unidade.
2. **Quando abrir:** um termômetro do cenário econômico (Selic, IPCA e dólar) que diz se o momento é de expandir agora, com cautela ou esperar.

Os dados passam por um Lakehouse em camadas (bronze, silver e gold) num Postgres do Supabase e se atualizam sozinhos pelo GitHub Actions.

Projeto final da pós-graduação em Engenharia de Dados e IA. O enunciado está em [`Contexto.md`](Contexto.md), os requisitos em [`prd.md`](prd.md) e a especificação técnica em [`spec.md`](spec.md). O roteiro de operação (workflows, deploy, avisos) está em [`docs/operacao.md`](docs/operacao.md).

## Perguntas de negócio → onde responder no dashboard

As 11 perguntas do PRD (§6) e onde cada uma é respondida. A página **Início** já mostra, sem nenhum clique, o veredito do momento, as 5 cidades prioritárias e um resumo por IA.

| # | Pergunta | Página | O que mostra |
|---|---|---|---|
| M1 | Quais são os 10 municípios mais populosos da UF? | Mercado da UF | Barras do top 10 por população estimada mais recente |
| M2 | Quais municípios mais cresceram em população? | Mercado da UF | Top 10 da taxa de crescimento anual composta entre o Censo 2022 e a última estimativa |
| M3 | Quais municípios têm o maior PIB per capita? | Mercado da UF | Top 10 do PIB per capita do último ano disponível |
| M4 | Quais cidades médias (100 a 500 mil) têm PIB per capita acima da média da UF? | Mercado da UF | Cidades da faixa acima da média ponderada da UF, com a média como linha de referência |
| M5 | Qual região concentra mais municípios com PIB per capita alto? | Brasil por região | % e quantidade de municípios a partir do percentil 75 nacional, por região |
| E1 | A Selic subiu ou caiu nos últimos 12 meses? | Termômetro | Sinal da Selic, com o valor atual, a base e a regra, e o gráfico mensal |
| E2 | A inflação (IPCA) está acelerando ou desacelerando? | Termômetro | Sinal do IPCA em 12 meses (variação em 3 meses) e gráficos mensal e acumulado |
| E3 | O dólar subiu? | Termômetro | Sinal do câmbio livre (variação em 12 meses) e o gráfico mensal |
| C1 | Quais os 10 municípios da UF com maior potencial? | Ranking | Top 10 com a nota de cada critério, a nota final e o gráfico "De onde vem a nota" |
| C2 | Se eu fosse abrir 5 unidades, quais seriam os candidatos? | Início e Ranking | Top 5 destacado, com o principal motivo de cada cidade |
| C3 | O momento favorece expandir agora ou esperar? | Início e Termômetro | Veredito: "Expandir agora", "Expandir com cautela" ou "Esperar" |

Além das 11 perguntas:
- **Ranking:**
  - mapa da UF com os municípios coloridos pela nota;
  - ajuste dos pesos;
  - exportação do ranking em CSV;
  - lista dos municípios "sem dados suficientes";
  - o bloco "Como o ranking é calculado".
- **Municípios:** busca por nome e ficha com a série histórica de população e PIB per capita, mais a posição em cada critério.
- **Status do pipeline:** últimas execuções, linhas por camada, nulos e checagens de qualidade.

Todos os indicadores mostram a fonte e o ano de referência.

## Como o ranking funciona

1. **Quem entra:** municípios do recorte escolhido (UF, região ou Brasil; padrão MG) com população entre 100 e 500 mil habitantes e todos os dados disponíveis. Quem não tem dado aparece na lista "sem dados suficientes", com o motivo.
2. **Quatro critérios**, com os pesos do perfil intermediário (PRD §7.2):

   | Critério | Indicador | Peso |
   |---|---|---|
   | Tamanho de mercado | População estimada mais recente | 30% |
   | Poder de compra | PIB per capita do último ano | 30% |
   | Crescimento populacional | Crescimento anual composto entre o Censo 2022 e a última estimativa | 25% |
   | Dinamismo econômico | Crescimento real do PIB per capita em 3 anos, deflacionado pelo IPCA | 15% |

3. **Nota de cada critério:** o percentil (0 a 100) do município entre os elegíveis do recorte. O percentil é robusto a valores extremos, como cidades com PIB inflado por mineração.
4. **Nota final:** soma das notas multiplicadas pelos pesos, de 0 a 100. Empates são resolvidos pela população e depois pelo código do município.

A regra existe num só lugar, a função SQL `gold.fn_ranking`, e os pesos vêm da tabela `gold.pesos_ranking`. O pipeline e o dashboard usam a mesma função.

**Termômetro:** três sinais (Selic em 12 meses, IPCA acumulado em 12 meses comparado com 3 meses antes, que só conta como favorável em até 4,5%, e dólar em 12 meses), cada um favorável, neutro ou desfavorável. Com 2 ou mais favoráveis e nenhum desfavorável, o veredito é "Expandir agora". Com 2 ou mais desfavoráveis, "Esperar". Nos demais casos, "Expandir com cautela". Os limiares foram calibrados com o histórico desde 2019 (`spec.md` §5.6).

**Limitações:** PIB per capita não é renda das famílias; o PIB municipal sai com cerca de 2 anos de atraso; a concorrência não é medida. O ranking é um filtro inicial, não a decisão final.

## Arquitetura

Arquitetura **ELT** sobre um único Postgres (Supabase), em camadas medalhão. O Python só **coleta** (Requests → bronze) e **orquestra** (executa os scripts SQL em ordem). Toda transformação acontece em SQL dentro do banco.

```mermaid
flowchart LR
    subgraph FONTES["APIs públicas"]
        LOC["IBGE Localidades<br/>municípios, UF, região"]
        AGR["IBGE Agregados v3<br/>6579 · 4709 · 5938 · 7060"]
        MAL["IBGE Malhas v3<br/>geometria dos municípios"]
        SGS["BCB SGS<br/>432 · 10813"]
    end

    subgraph ORQ["GitHub Actions (cron)"]
        GHA["BCB: dias úteis<br/>IBGE: segundas"]
        PIPE["python -m src.pipeline<br/>requests · retry · lotes"]
    end

    subgraph DB["Supabase Postgres"]
        BR[("bronze<br/>JSON bruto + hash")]
        SV[("silver<br/>modelo estrela")]
        GD[("gold<br/>indicadores · ranking · termômetro")]
        OPS[("ops<br/>execuções · qualidade")]
    end

    IA["Groq<br/>resumo por IA"]
    APP["Streamlit Community Cloud<br/>role somente leitura radar_app"]

    GHA --> PIPE
    LOC & AGR & MAL & SGS --> PIPE
    PIPE -->|"INSERT append-only"| BR
    BR -->|"SQL 10_silver: achata, limpa, upsert"| SV
    SV -->|"SQL 20_gold: numa transação"| GD
    GD -->|"top 5 de cada recorte"| IA -->|"texto validado"| GD
    PIPE -.->|"log de cada etapa"| OPS
    GD & OPS --> APP
```

| Camada | O que guarda |
|---|---|
| **bronze** | A resposta inteira de cada chamada em `jsonb`, com fonte, endpoint, parâmetros, data da coleta e hash. Append-only: nada é apagado nem alterado. |
| **silver** | Modelo estrela: dimensões de região, UF, município, calendário e indicador; fatos municipais e macro em formato longo (uma linha por chave e indicador). A geografia fica normalizada (município → UF → região), para cada nome ter uma fonte só; a gold desnormaliza. Ausentes (`-`, `...`) viram `NULL`, nunca zero. |
| **gold** | Tabelas prontas para o dashboard: `indicadores_municipio`, `ranking_expansao`, `contexto_macro`, `termometro_sinal`, `termometro_veredito`, `serie_municipio`, `malha_municipio` e `resumo_ia`. |
| **ops** | Cada execução, cada etapa (linhas, nulos, duração) e cada checagem de qualidade. |

**Atualização automática** (`.github/workflows/`):
- `bcb.yml`: dias úteis, agendado para as 9h23 de Brasília. Busca só as datas novas do SGS e reconstrói a gold.
- `ibge.yml`: segundas-feiras, agendado para as 10h53 de Brasília. Compara os períodos de cada tabela do IBGE com o último salvo e busca só o que é novo; também coleta a malha das UFs que ainda não têm.
- `conferir_app.yml`: abre as 7 páginas do app publicado depois de cada push que o altera e toda quarta, e falha se alguma mostrar erro ou vier vazia.
- `avisos.yml`: abre uma issue quando um desses três falha, quando um pipeline termina parcial (alguma coleta falhou ou uma checagem bloqueante reprovou) ou quando a `main` passa 45 dias sem commit (com 60, o GitHub desativa a agenda).
- `ci.yml`: lint (`ruff`) e testes (`pytest`, com um Postgres descartável) em todo pull request e push na `main`, sem nenhum secret.

O horário é aproximado: o GitHub costuma atrasar a agenda em várias horas, e o IBGE pode rodar só na terça (`spec.md` §7).

Os dois pipelines não rodam ao mesmo tempo: o segundo espera o primeiro terminar. Uma falha numa partição não derruba as outras, e a gold anterior é preservada se uma checagem bloqueante reprovar.

## Decisões principais

Detalhes e alternativas descartadas no `spec.md` §13.1.

- **ELT com SQL no banco:** os dados são pequenos (dezenas de milhares de linhas), o Postgres achata JSON nativamente e o SQL fica versionado e legível.
- **Regra do ranking num só lugar:** `gold.fn_ranking`, lida pela tabela materializada e pelo dashboard. Filtros e pesos fora do padrão chamam a mesma função.
- **Gold atômica:** reconstruída dentro de uma transação, com checagens bloqueantes antes do `COMMIT`. O dashboard nunca lê um estado parcial.
- **Bronze imutável e idempotente:** respostas deduplicadas por hash. Rodar duas vezes com os mesmos dados produz o mesmo estado.
- **Limite de volume da API do IBGE:** a API devolve um erro 500 genérico quando a consulta passa do teto. O coletor divide as consultas em UF × períodos, abaixo de 20 mil valores, e divide ao meio a partição que falhar (`spec.md` §6).
- **Crescimento populacional entre o Censo 2022 e a última estimativa:** as duas pontas têm a mesma base metodológica.
- **App público só com leitura:** o Streamlit usa a role `radar_app`, que lê apenas `gold` e `ops` e não vê `bronze` nem `silver`. A senha do pipeline nunca vai para o app.
- **Resumo por IA com números conferidos:** o texto é gerado pelo Groq (`openai/gpt-oss-120b`) a partir do top 5 e do termômetro. Todo número do texto é checado contra a entrada e, se houver número inventado, o resumo não é publicado. Só há nova chamada quando a entrada muda (`spec.md` §11.1).

## Qualidade e reprodutibilidade

- **Checagens de qualidade** a cada execução, gravadas em `ops.checagem_qualidade` e visíveis na página Status: cobertura de municípios, meses faltando, Selic nula, coerência dos sinais, soma das contribuições igual à nota, entre outras.
- **Conferência com a fonte:** um teste monta o top 10 de população de MG pelo pipeline inteiro (fixture real do IBGE → bronze → silver → gold) e compara com o JSON do próprio IBGE. Para conferir à mão: população na [tabela 6579 do SIDRA](https://sidra.ibge.gov.br/tabela/6579) e Selic meta no [site do BCB](https://www.bcb.gov.br/controleinflacao/taxaselic).
- **Reprodutibilidade:** `tests/test_reprodutibilidade.py` compara o `md5` da `gold.ranking_expansao` inteira em três montagens com os mesmos dados de entrada: a gold de novo e a bronze recarregada em ordem inversa. As três dão o mesmo resultado. A mesma consulta serve para conferir produção (`spec.md` §12).

## Como rodar localmente

Requisitos: Python 3.12+, um projeto no Supabase (o plano gratuito basta) e Docker para os testes de integração.

```bash
# 1. Ambiente
python -m venv .venv
.venv\Scripts\activate             # Windows (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt    # pipeline, app e testes (só o pipeline: requirements-pipeline.txt)

# 2. Configuração
cp .env.example .env               # preencher SUPABASE_DB_URL (pooler do Supabase, modo session)

# 3. Schemas, tabelas, seeds e funções
python -m src.transformacao.runner --ddl

# 4. Primeira carga completa (~111 chamadas ao IBGE e 4 ao BCB)
python -m src.pipeline --fonte todas --full

# 5. Dashboard
streamlit run src/app/main.py
```

**Reprocessar sem chamar as APIs:** `python -m src.pipeline --sem-coleta` refaz silver e gold a partir da bronze, com as mesmas checagens. Use depois de mudar uma regra de transformação.

As variáveis de ambiente estão em [`.env.example`](.env.example) e no `spec.md` §10. A chave do Groq (`GROQ_API_KEY`) é opcional: sem ela o pipeline roda normalmente e pula o resumo por IA.

**Deploy:**
- O app publicado roda no Streamlit Community Cloud, com o arquivo `src/app/main.py`, Python 3.12 e só o secret `SUPABASE_DB_URL_APP` (role `radar_app`).
- Os workflows usam os secrets `SUPABASE_DB_URL` e `GROQ_API_KEY` do GitHub e instalam só o `requirements-pipeline.txt`; o app instala o `requirements.txt`. Os dois têm versões fixas e são gerados a partir dos `.in` (`spec.md` §9.1).
- Depois de um merge que mexe no app, o `conferir_app.yml` abre as 7 páginas do link público e avisa por issue se alguma falhar.
- Passo a passo em [`docs/operacao.md`](docs/operacao.md).

## Testes

Os testes rodam **sem rede**: o HTTP é simulado com `responses`, e as respostas reais das APIs ficam em `tests/fixtures/`.

```bash
docker compose up -d --wait        # Postgres 17 descartável em 127.0.0.1:5433
pytest -rs                         # TEST_DB_URL vem do .env (modelo em .env.example)
docker compose down                # apaga o banco de teste
```

- **Lint:** `python -m ruff check src tests` tem de sair com 0 erros. A versão do ruff e as regras ficam no `ruff.toml`.
- **Unitários:** `pytest -m "not integracao"` roda só eles, sem banco.
- **Integração:** os testes de SQL rodam contra `TEST_DB_URL`, cada um numa transação desfeita no fim. Nada fica no banco.
- **Sem `TEST_DB_URL`, ou com o banco fora do ar:** os testes de integração viram `skipped`, com o motivo.
- **`TEST_DB_URL` apontando para o banco de produção:** a sessão inteira é abortada. Os testes nunca rodam em produção.

## Estrutura do repositório

```
radar-expansao/
├── .github/workflows/     # bcb.yml e ibge.yml (cron), pipeline.yml (passos dos dois), avisos.yml, conferir_app.yml, ci.yml (lint e testes)
├── src/
│   ├── pipeline.py        # CLI: python -m src.pipeline --fonte bcb|ibge|todas [--full] ou --sem-coleta
│   ├── config.py, db.py   # leitura do .env e conexão
│   ├── criterios.py       # os 4 critérios do ranking (textos) e o principal motivo de cada cidade
│   ├── conferir_app.py    # confere as páginas do app publicado
│   ├── resumo_ia.py       # resumo por IA (Groq), depois da gold
│   ├── ingestao/          # Python + requests: APIs → bronze (http.py centraliza retry e timeout)
│   ├── transformacao/
│   │   ├── runner.py      # executa os .sql em ordem
│   │   └── sql/           # 00_ddl, 10_silver, 20_gold, 90_qualidade
│   └── app/               # Streamlit: main.py (Início) e paginas/1_Ranking … 6_Status
├── tests/                 # pytest; fixtures/ com respostas reais das APIs
├── prompts/               # prompt versionado do resumo por IA
├── docs/operacao.md       # roteiro de operação: workflows, deploy, avisos
├── Contexto.md            # enunciado do desafio
├── prd.md                 # requisitos do produto
├── spec.md                # especificação técnica
└── AGENTS.md              # convenções para agentes de IA que trabalham no repositório
```
