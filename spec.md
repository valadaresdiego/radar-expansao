# Especificação técnica — Radar de Expansão

| Item | Valor |
|---|---|
| Status | v1 |
| Última atualização | 2026-12-17 |
| Documentos relacionados | `prd.md` (requisitos), `Contexto.md` (desafio), `AGENTS.md` (convenções), [`docs/operacao.md`](docs/operacao.md) (operação: workflows, deploy, avisos) |
| Stack | Python 3.12 · Requests · SQL (PostgreSQL/Supabase) · Streamlit · GitHub Actions |

Este documento diz **como** o sistema é construído **hoje**: modelo, regras e contratos vigentes. O **porquê** e o **o quê** estão no `prd.md`. Toda decisão aqui deve atender a um requisito do PRD e aos mínimos obrigatórios do desafio em `Contexto.md` (ver seção 0). Em caso de conflito, o `Contexto.md` prevalece.

O histórico de cada decisão fica na issue citada (`#N`, no GitHub) e nas ADRs (§13.1). O código cita as seções pelo número: não renumere.

---

## 0. Rastreabilidade

### 0.1 Requisitos do PRD → seções desta spec
| Req. | Resumo | Onde está resolvido |
|---|---|---|
| R1 | Ingestão IBGE | §2.1, §2.2, §6, §7 |
| R2 | Ingestão BCB | §2.3, §7 |
| R3 | Silver limpa e tipada | §3.3, §4 |
| R4 | Gold pronta para o dashboard | §3.4, §5 |
| R5 | Ranking de potencial | §5.3 a §5.5 |
| R6 | Termômetro de expansão | §5.6 |
| R7 | Dashboard Streamlit | §8 |
| R8 | Atualização automática | §7, §9.4 |
| R9 | Observabilidade mínima | §3.5, §11 |
| R10 | Segredos e configuração | §10 |
| R11 | Ajuste de pesos do ranking (P1) | §3.4 (`p_pesos` de `gold.fn_ranking`), §8 (página Ranking) |
| R12 | Exportar o ranking em CSV (P1) | §8 (página Ranking) |
| R13 | Mapa da UF com municípios coloridos pelo score (P1) | §2.4, §3.2 a §3.4, §4, §7, §8 (página Ranking) |
| R14 | Ficha do município (P1) | §3.4 (`gold.serie_municipio`), §5.2, §8 (página Municípios) |
| R15 | Resumo em linguagem natural por IA (P1) | §3.4 (`gold.resumo_ia`), §8 (Início), §11.1 |

### 0.2 Perguntas de negócio → dado gold → tela
| # | Pergunta (resumo) | Objeto gold | Página |
|---|---|---|---|
| M1 | 10 mais populosos da UF | `gold.indicadores_municipio.populacao` | Mercado da UF |
| M2 | Quem mais cresceu em população | `gold.indicadores_municipio.cagr_pop_pct` | Mercado da UF |
| M3 | Maior PIB per capita | `gold.indicadores_municipio.pib_per_capita` | Mercado da UF |
| M4 | Cidades médias com PIB pc acima da média da UF | `gold.indicadores_municipio.acima_media_uf` | Mercado da UF |
| M5 | Região com mais municípios de PIB pc alto | `gold.vw_regiao_pib_alto` | Brasil por região |
| E1 | Selic subiu ou caiu em 12 meses | `gold.contexto_macro`, `gold.termometro_sinal`, `gold.vw_fonte_indicador_macro` (fonte, R7) | Termômetro |
| E2 | IPCA acelerando ou desacelerando | `gold.contexto_macro`, `gold.termometro_sinal`, `gold.vw_fonte_indicador_macro` (fonte, R7) | Termômetro |
| E3 | Dólar subiu | `gold.contexto_macro`, `gold.termometro_sinal`, `gold.vw_fonte_indicador_macro` (fonte, R7) | Termômetro |
| C1 | Top 10 de potencial na UF | `gold.ranking_expansao` / `gold.fn_ranking()`, com `gold.pesos_ranking` e `gold.faixa_ranking` | Ranking |
| C2 | Top 5 para abrir no próximo ano | `gold.ranking_expansao` / `gold.fn_ranking()`, com `gold.pesos_ranking` e `gold.faixa_ranking` | Ranking |
| C3 | Expandir agora ou esperar | `gold.termometro_veredito` | Termômetro |
| R13 | Onde ficam, no mapa, as cidades com mais potencial (mesmos filtros do ranking) | `gold.malha_municipio` + o ranking da tela (`gold.ranking_expansao` / `gold.fn_ranking()`) | Ranking |
| R14 | Trajetória do município (população e PIB ao longo dos anos), posição em cada critério e comparação com a média da UF (PRD §9, R14) | `gold.serie_municipio`, `gold.ranking_expansao` (percentis `pctl_*`), `gold.indicadores_municipio.pib_pc_uf` | Municípios (ficha) |
| R15 | Resumo em linguagem natural do ranking e do momento econômico (P1; não é pergunta de negócio, é o texto que explica C1–C3) | `gold.resumo_ia` | Início |

### 0.3 Mínimos obrigatórios do desafio (`Contexto.md`) → onde estão resolvidos
| Etapa | Exigência | Onde está resolvido |
|---|---|---|
| 2 | IBGE Localidades como base das dimensões | §2.1, §3.3 (`silver.dim_*`) |
| 2 | População estimada: agregado **6579**, variável **9324** | §2.2 |
| 2 | PIB dos Municípios: agregado **5938**, variável **37** (mil reais) | §2.2 |
| 2 | IPCA mensal do Brasil: agregado **7060**, variável **63** | §2.2 |
| 2 | Selic meta: série SGS **432** | §2.3 |
| 2 | Câmbio do dólar: série SGS **10813** | §2.3 |
| 2 | Anos de população com lacunas; PIB com ~2 anos de atraso | §2.2 (notas), §5.2 |
| 2 | BCB: datas obrigatórias e no máximo 10 anos por chamada | §2.3 (janelas de 5 anos) |
| 3 | Ingestão em Python com `requests`, em lotes, com try/except | §6.2, §6.3 |
| 3 | Bronze com JSON inteiro em `jsonb`, fonte, endpoint, parâmetros e data/hora | §3.2 |
| 4 | Silver: JSON achatado, tipos convertidos, `-`/`...` → nulo, códigos padronizados, sem duplicados | §4 |
| 4 | Modelo estrela: dimensões região, estado, município, calendário; fatos municipais e macro | §3.3 |
| 5 | `gold.indicadores_municipio` (população, PIB, PIB pc, crescimento da população) | §3.4, §5.1, §5.2 |
| 5 | `gold.ranking_expansao` (nota de cada critério e nota final) | §3.4, §5.3 a §5.5 |
| 5 | `gold.contexto_macro` (evolução mensal de Selic, câmbio e IPCA) | §3.4, §5.7 |
| 6 | Workflow agendado, que compara com o último período salvo e busca só o novo nas três camadas | §7, §9.4 |
| 7 | Ranking com filtros por estado e região | §8 |
| 7 | Indicadores de cada município (população, PIB, PIB pc) | §8 (página Municípios) |
| 7 | Contexto macro ao longo do tempo | §8 (página Termômetro) |
| 7 | Explicação simples de como o ranking foi calculado | §8 |
| 7 | Deploy gratuito no Streamlit Community Cloud com link público | §9.5, ADR-6 |

---

## 1. Arquitetura

### 1.1 Visão geral
Arquitetura **ELT** sobre um único Postgres (Supabase), em camadas medalhão. O Python faz só duas coisas: **coletar** (Requests → bronze) e **orquestrar** (executar os scripts SQL em ordem). Toda transformação acontece em SQL dentro do banco. O diagrama está no [`README.md`](README.md#arquitetura).

### 1.2 Uma execução do pipeline
1. O cron, o `workflow_dispatch` ou a CLI chama `python -m src.pipeline` (§7), que insere a linha de `ops.execucao` com `status = 'rodando'`.
2. Lê os watermarks na silver (`max(data)`, anos carregados) e planeja as partições.
3. Para cada partição: `GET` com retry e backoff, e `INSERT` na bronze com `ON CONFLICT DO NOTHING`.
4. Executa `10_silver/*.sql` (upsert) e depois `90_qualidade/silver_*.sql`.
5. Numa transação só: `20_gold/*.sql`, checagens da gold (`SELECT`) e `COMMIT`, ou `ROLLBACK` se uma bloqueante reprovar (§11).
6. Fora da transação, grava as checagens da gold em `ops.checagem_qualidade`.
7. Resumo por IA: uma chamada por recorte cuja entrada mudou, só com `GROQ_API_KEY`. Uma falha aqui não muda o status (§11.1).
8. Atualiza `ops.execucao` (status e fim).

### 1.3 Princípios
- **Bronze é imutável e append-only.** Nunca se apaga ou altera uma resposta bruta.
- **Idempotência em todas as camadas.** Rodar duas vezes com os mesmos dados produz o mesmo estado (bronze deduplica por hash, silver faz upsert, gold é reconstruída; a `gold.malha_municipio` é sincronizada, com o mesmo estado final de uma reconstrução, §3.4).
- **Uma única fonte da regra de negócio.** O ranking existe só em `gold.fn_ranking()`. A tabela `gold.ranking_expansao` e o dashboard usam essa função.
- **Gold é atômica.** É reconstruída dentro de uma transação. O dashboard nunca lê um estado parcial.

---

## 2. Fontes de dados: endpoints e parâmetros

IDs conferidos em 2026-12-03 nos endpoints de metadados e de períodos.

### 2.1 IBGE Localidades (cadastro de municípios)
| Item | Valor |
|---|---|
| Endpoint | `GET https://servicodados.ibge.gov.br/api/v1/localidades/municipios?view=nivelado` |
| Campos usados | `municipio-id`, `municipio-nome`, `UF-id`, `UF-sigla`, `UF-nome`, `regiao-id`, `regiao-sigla`, `regiao-nome`, `mesorregiao-id` (só para o fallback do §6) |
| Volume | 5.571 municípios numa única chamada (~1 MB) |
| Periodicidade | Semanal (junto com o workflow do IBGE), carga completa |

> O número de municípios **não é fixado no código**. A referência é o que esta API retorna. Hoje são **5.571**: o município **5101837 — Boa Esperança do Norte (MT)** foi instalado depois do Censo 2022 e não tem Censo nem PIB (ver §5.3).

### 2.2 IBGE Agregados v3 (população, PIB e IPCA)
Base: `https://servicodados.ibge.gov.br/api/v3/agregados`

| Endpoint | Uso |
|---|---|
| `GET /{agregado}/periodos/{p1\|p2\|...}/variaveis/{variavel}?localidades=N6[N3[{uf_id}]]` | Dados de todos os municípios de uma UF |
| `GET /7060/periodos/{p1\|p2\|...}/variaveis/{variavel}?localidades=N1[all]&classificacao=315[7169]` | IPCA do Brasil, índice geral |
| `GET /{agregado}/periodos` | Descobrir períodos novos (carga incremental) |
| `GET /{agregado}/metadados` | Conferir IDs e unidade antes de cada carga completa |

| Uso | Agregado | Variável | Unidade | Nível | Períodos disponíveis (2026-12-03) |
|---|---|---|---|---|---|
| População estimada | **6579** | **9324** | Pessoas | Município (N6) | 2001–2006, 2008, 2009, 2011–2021, **2024, 2025, 2026** |
| População do Censo 2022 | **4709** | **93** | Pessoas | Município (N6) | 2022 |
| PIB municipal a preços correntes | **5938** | **37** | Mil reais | Município (N6) | 2002–**2023** |
| IPCA, variação mensal | **7060** | **63** | % | Brasil (N1) | **2020-01** a **2026-10** (mensal) |
| IPCA, variação acumulada em 12 meses | **7060** | **2265** | % | Brasil (N1) | 2020-01 a 2026-10 (mensal) |

Notas:
- **6579 não tem 2007, 2010, 2022 nem 2023.** 2022 vem do 4709 e 2023 é interpolado (§5.2).
- **4709** foi escolhido em vez do 9514 porque não exige fixar classificações (sexo, idade, forma de declaração) em "Total".
- **PIB atrasado em relação à população.** Cada indicador guarda o próprio ano de referência (§3.4), e o PIB per capita usa a população do mesmo ano do PIB (§5.2), nunca a mais recente.
- **7060** começa em janeiro/2020, com períodos no formato `AAAAMM`. O filtro `315[7169]` (índice geral, entre 457 categorias) vai sempre na URL, para não depender do padrão da API, e é lido de `silver.dim_indicador.classificacao`, não do Python. O IBGE divulga o IPCA por volta do dia 10 do mês seguinte.
- A variável **2265** é um acréscimo permitido pelo desafio e alimenta o termômetro (§5.6).
- A carga completa busca **todos os períodos** das quatro tabelas: o score usa só os anos recentes, e a ficha do município (R14) usa a série inteira.

Formato da resposta (achatado no §4):
```json
[{"id":"9324","variavel":"População residente estimada","unidade":"Pessoas",
  "resultados":[{"classificacoes":[],
    "series":[{"localidade":{"id":"3100104","nivel":{"id":"N6"},"nome":"Abadia dos Dourados - MG"},
               "serie":{"2024":"6365","2025":"6345","2026":"6326"}}]}]}]
```

### 2.3 BCB SGS (cenário econômico)
| Item | Valor |
|---|---|
| Endpoint | `GET https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados?formato=json&dataInicial=dd/MM/aaaa&dataFinal=dd/MM/aaaa` |
| Resposta | `[{"data":"03/12/2026","valor":"13.75"}, ...]` (data `dd/MM/aaaa`, valor string com ponto decimal) |
| Restrição | Séries diárias: **janela máxima de 10 anos** por chamada, e `dataInicial` é obrigatória. Fora disso a API responde **HTTP 406** (confirmado em 2026-12-03 para a 10813 sem datas). O coletor usa janelas de no máximo 5 anos. |

| Código | Série | Periodicidade | Unidade | Histórico carregado | Uso |
|---|---|---|---|---|---|
| **432** | Selic meta | Diária | % a.a. | desde 2019-01-01 | E1, termômetro |
| **10813** | Taxa de câmbio livre, dólar americano (compra) | Diária (dias úteis) | R$/US$ | desde 2019-01-01 | E3, termômetro |

O IPCA **não** vem do BCB: a fonte obrigatória é o IBGE (7060, §2.2). Cada indicador tem uma única fonte.

### 2.4 IBGE Malhas v3 (geometria dos municípios, mapa R13)
| Item | Valor |
|---|---|
| Endpoint | `GET https://servicodados.ibge.gov.br/api/v3/malhas/estados/{uf_id}?formato=application/vnd.geo+json&qualidade=minima&intrarregiao=municipio` |
| Resposta | GeoJSON `FeatureCollection` (`Content-Type: application/vnd.geo+json`) com uma `Feature` por município; `properties` só traz `codarea` (código de 7 dígitos, string) e `geometry` é `Polygon` (ou `MultiPolygon`) em graus (lon/lat, 4 casas) |
| `formato` | `application/vnd.geo+json` (GeoJSON). Com `application/json` a API devolve TopoJSON, que o coletor não usa; outro formato dá `HTTP 405`, e UF inexistente, `HTTP 400` |
| `qualidade` | `minima`: geometria simplificada, por causa do limite de 500 MB do Supabase free (§13.3) |
| `intrarregiao` | `municipio` divide a UF em municípios; sem ele a resposta é o contorno da UF |
| Versão/ano da malha | A API **não informa**. A referência é a data da coleta (`coletado_em`, na bronze) e o hash do corpo |
| Volume | 27 chamadas (uma por UF), 5.570 polígonos, **3,6 MB** de JSON no total |
| Periodicidade | Carga só no `--full` ou quando a UF ainda não tem malha (§7) |

> O município **5101837 (Boa Esperança do Norte, MT)** não vem na malha de MT e por isso não aparece no mapa: o app só desenha quem está em `gold.malha_municipio`. A checagem `malha_cobre_municipios` (§11) tolera essa ausência pelos dados, sem o código no SQL.

---

## 3. Modelo de dados

Quatro schemas: `bronze`, `silver`, `gold`, `ops`. Nenhum deles é exposto na API REST (PostgREST) do Supabase. O acesso é só por conexão Postgres (§10).

```mermaid
erDiagram
    SILVER_DIM_REGIAO ||--o{ SILVER_DIM_UF : "agrupa"
    SILVER_DIM_UF ||--o{ SILVER_DIM_MUNICIPIO : "agrupa"
    SILVER_DIM_MUNICIPIO ||--o{ SILVER_FATO_INDICADOR_MUNICIPAL : "tem"
    SILVER_DIM_INDICADOR ||--o{ SILVER_FATO_INDICADOR_MUNICIPAL : "descreve"
    SILVER_DIM_CALENDARIO ||--o{ SILVER_FATO_INDICADOR_MUNICIPAL : "data de referência"
    SILVER_DIM_INDICADOR ||--o{ SILVER_FATO_INDICADOR_MACRO : "descreve"
    SILVER_DIM_CALENDARIO ||--o{ SILVER_FATO_INDICADOR_MACRO : "data"
    SILVER_DIM_MUNICIPIO ||--|| GOLD_INDICADORES_MUNICIPIO : "resume"
    GOLD_INDICADORES_MUNICIPIO ||--o{ GOLD_RANKING_EXPANSAO : "ranqueado em"
    GOLD_PESOS_RANKING ||--o{ GOLD_RANKING_EXPANSAO : "pondera"
    GOLD_FAIXA_RANKING ||--o{ GOLD_RANKING_EXPANSAO : "delimita"
    SILVER_FATO_INDICADOR_MACRO ||--o{ GOLD_CONTEXTO_MACRO : "agrega por mês"
    GOLD_TERMOMETRO_SINAL }o--|| GOLD_TERMOMETRO_VEREDITO : "compõe"
    OPS_EXECUCAO ||--o{ OPS_EXECUCAO_ETAPA : "registra"
    OPS_EXECUCAO ||--o{ OPS_CHECAGEM_QUALIDADE : "valida"
    OPS_EXECUCAO ||--o{ BRONZE_IBGE_AGREGADOS : "coleta"
    OPS_EXECUCAO ||--o{ BRONZE_BCB_SGS : "coleta"
```

### 3.1 Convenções
Os nomes de schemas, tabelas, colunas, arquivos e funções seguem as "Convenções de nomes" do `AGENTS.md`. Os tipos:
- `municipio_id` é sempre `char(7)` (código IBGE de 7 dígitos), inclusive em gold.
- Datas em `date`; instantes em `timestamptz` (UTC), com nome terminado em `_em`.
- Valores monetários em `numeric`, nunca `float`.
- Toda tabela tem chave primária. Toda DDL é idempotente (`CREATE ... IF NOT EXISTS`, `CREATE OR REPLACE`). Coluna nova em tabela que já existe entra com `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, porque o `CREATE TABLE IF NOT EXISTS` não altera a tabela.

### 3.2 Bronze (resposta bruta)
Append-only. A resposta é gravada **exatamente como veio**. A unicidade inclui `payload_hash` (SHA-256 do corpo): conteúdo igual na mesma partição não cria linha nova (`ON CONFLICT DO NOTHING`); se o IBGE revisar um número, o hash muda e a versão nova entra ao lado da antiga.

As quatro tabelas têm as colunas exigidas pelo desafio (Etapa 3):

| Coluna comum | Tipo | Nota |
|---|---|---|
| id | bigserial PK | |
| execucao_id | uuid FK → ops.execucao | |
| fonte | text | `CHECK (fonte IN ('IBGE','BCB'))` |
| endpoint | text | caminho sem query string, ex.: `/api/v3/agregados/6579/periodos/2024\|2025\|2026/variaveis/9324` |
| parametros | jsonb | query string como objeto, ex.: `{"localidades":"N6[N3[31]]"}` ou `{"formato":"json","dataInicial":"01/01/2024","dataFinal":"03/12/2026"}` |
| url | text | URL completa chamada (reproduz a requisição) |
| coletado_em | timestamptz | data e hora da ingestão, default `now()` |
| http_status | smallint | |
| payload | jsonb | resposta inteira |
| payload_hash | text | SHA-256 do corpo |

Colunas de partição e unicidade de cada tabela:

| Tabela | Colunas próprias | Unicidade |
|---|---|---|
| **`bronze.ibge_localidades`** | — | `UNIQUE(payload_hash)` |
| **`bronze.ibge_agregados`** | `agregado int` (6579, 4709, 5938, 7060) · `variavel int` (9324, 93, 37, 63, 2265) · `localidades text` (`N6[N3[31]]`, `N6[N7[3101]]` no fallback do §6, `N1[all]` no IPCA) · `uf_id smallint NULL` (NULL no IPCA) · `mesorregiao_id int NULL` (só no fallback) · `periodos text` (ex.: `2024\|2025\|2026` ou `202609\|202610`) | `UNIQUE(agregado, variavel, localidades, periodos, payload_hash)` |
| **`bronze.bcb_sgs`** | `serie_codigo int` (432, 10813) · `data_inicial date` · `data_final date` | `UNIQUE(serie_codigo, data_inicial, data_final, payload_hash)` |
| **`bronze.ibge_malhas`** (§2.4) | `uf_id smallint` · `qualidade text` (`minima`) · `intrarregiao text` (`municipio`) | `UNIQUE(uf_id, qualidade, intrarregiao, payload_hash)` |

Detalhes da DDL (`03_bronze.sql`; a malha, nas três camadas, fica em `12_malha.sql`):
- Todas as colunas são `NOT NULL`, menos `uf_id` e `mesorregiao_id` de `ibge_agregados`, porque NULL nunca conflita num `UNIQUE` e deixaria passar duplicata.
- As constraints têm nome fixo, para o `ON CONFLICT ON CONSTRAINT`: `ibge_localidades_payload_hash_uk`, `ibge_agregados_particao_hash_uk`, `bcb_sgs_particao_hash_uk`, `ibge_malhas_particao_hash_uk`.
- Cada tabela tem um índice `*_coletado_em_idx` (chave da partição + `coletado_em DESC`), para a consulta "versão mais recente" do §4 item 1.

### 3.3 Silver (modelo estrela, limpa e tipada)
Modelo estrela do desafio (Etapa 4): **dimensões** de região, estado, município e calendário (mais o catálogo de indicadores e a malha) e **dois fatos**, municipal e macro.

**A geografia fica normalizada de propósito** (município → UF → região, um floco de neve nesse eixo): o nome e a sigla de cada UF e região existem numa linha só, com FK. A gold desnormaliza.

#### Dimensões
**`silver.dim_regiao`** (5 linhas, da API Localidades): `regiao_id smallint PK` (1 a 5, o 1º dígito do código do município), `sigla varchar(2)` (`N`, `NE`, `SE`, `S`, `CO`), `nome text`.

**`silver.dim_uf`** (27 linhas): `uf_id smallint PK` (2 primeiros dígitos do código do município), `sigla char(2) UNIQUE`, `nome text`, `regiao_id smallint FK → dim_regiao`.

**`silver.dim_municipio`** (uma linha por município): `municipio_id char(7) PK`, `nome text`, `uf_id smallint FK → dim_uf`, `mesorregiao_id int`, `atualizado_em timestamptz`.

**`silver.dim_malha_municipio`** (uma linha por município **com geometria**, §2.4): `municipio_id char(7) PK, FK → dim_municipio` (de `properties.codarea`), `geometria jsonb` (o objeto `geometry` do GeoJSON, sem o envelope da Feature), `atualizado_em timestamptz`.

**`silver.dim_calendario`** — uma linha por dia, de 2001-01-01 até 31/12 do ano seguinte ao atual (o ano de `radar.data_referencia`, §4)
| Coluna | Tipo | Nota |
|---|---|---|
| data | date PK | |
| ano | smallint | |
| trimestre | smallint | |
| mes | smallint | |
| nome_mes | text | `janeiro` … `dezembro` |
| inicio_mes | date | dia 1 do mês (chave de agregação mensal) |
| dia_semana | smallint | ISO, 1 = segunda |
| dia_util | boolean | segunda a sexta **e** `feriado IS NULL` |
| feriado | text NULL | nome do feriado nacional (também quando cai no fim de semana); `NULL` em dia comum. |

Feriados nacionais (os dias em que o BCB não publica cotação), calculados em `10_silver/01_dim_calendario.sql` sem lista fixa de anos: 1º/jan, Carnaval (segunda e terça, Páscoa −48 e −47), Sexta-feira Santa (Páscoa −2), Tiradentes (21/abr), Dia do Trabalho (1º/mai), Corpus Christi (Páscoa +60), Independência (7/set), Aparecida (12/out), Finados (2/nov), Proclamação da República (15/nov), Consciência Negra (20/nov, só de 2024 em diante, Lei 14.759/2023) e Natal (25/dez). A Páscoa vem do algoritmo de Meeus/Jones/Butcher em SQL. Não entram feriados estaduais, municipais nem pontos facultativos (24 e 31/dez, quarta-feira de cinzas).

**`silver.dim_indicador`** — seed fixo (`05_seed_dim_indicador.sql`), um registro por indicador. É o lugar único dos códigos das fontes
| Coluna | Tipo | Nota |
|---|---|---|
| indicador | text PK | ver tabela abaixo |
| nome | text | |
| unidade | text | |
| periodicidade | text | `anual` / `mensal` / `diaria` |
| escopo | text | `municipal` / `macro` |
| fonte | text | `IBGE` / `BCB` |
| agregado, variavel | int NULL | origem no IBGE |
| classificacao | text NULL | filtro `classificacao=` da API Agregados (`315[7169]` nos dois IPCAs); NULL = sem filtro |
| serie_sgs | int NULL | origem no BCB |
| data_inicio_carga | date NULL | início do histórico na carga completa |

| indicador | escopo | Origem |
|---|---|---|
| `populacao_estimada` | municipal | IBGE 6579 / 9324 |
| `populacao_censo` | municipal | IBGE 4709 / 93 |
| `pib` | municipal | IBGE 5938 / 37 (mil reais) |
| `ipca_mensal` | macro | IBGE 7060 / 63, `classificacao` `315[7169]` |
| `ipca_12m` | macro | IBGE 7060 / 2265, `classificacao` `315[7169]` |
| `selic_meta` | macro | BCB 432 |
| `dolar` | macro | BCB 10813 |

#### Fatos
**`silver.fato_indicador_municipal`** — uma linha por município, ano e indicador
| Coluna | Tipo | Nota |
|---|---|---|
| municipio_id | char(7) FK → dim_municipio | |
| ano | smallint | |
| indicador | text FK → dim_indicador | `populacao_estimada`, `populacao_censo`, `pib` |
| valor | numeric(18,2) NULL | NULL quando a fonte traz `-`, `...` etc. |
| data_referencia | date FK → dim_calendario | `GENERATED ALWAYS AS (make_date(ano, 1, 1)) STORED` |
| atualizado_em | timestamptz | |
| | | `PRIMARY KEY (municipio_id, ano, indicador)` |

**`silver.fato_indicador_macro`** — uma linha por indicador e data
| Coluna | Tipo | Nota |
|---|---|---|
| indicador | text FK → dim_indicador | `selic_meta`, `dolar`, `ipca_mensal`, `ipca_12m` |
| data | date FK → dim_calendario | indicadores mensais usam o dia 1 |
| valor | numeric(18,6) NULL | |
| atualizado_em | timestamptz | |
| | | `PRIMARY KEY (indicador, data)` |

### 3.4 Gold (pronta para o dashboard)
Regras gerais (`06_gold.sql`): sem FK para a silver (as tabelas são truncadas e reconstruídas, §1.3); campos de domínio fechado têm `CHECK` com os textos exatos listados aqui; fora as PKs, as colunas de valor são nuláveis; `SELECT` para a `radar_app` vem do `ALTER DEFAULT PRIVILEGES` (§13.2). O app só lê a gold.

**`gold.indicadores_municipio`** — uma linha por município de `silver.dim_municipio`, inclusive os sem dados (`20_gold/01_indicadores_municipio.sql`)
| Coluna | Tipo | Nota |
|---|---|---|
| municipio_id | char(7) PK | |
| nome, uf_sigla, regiao_sigla, regiao_nome | text | desnormalizados das dimensões |
| populacao | integer | estimativa mais recente |
| ano_populacao | smallint | |
| cagr_pop_pct | numeric(8,4) | crescimento da população, §5.2 |
| janela_pop | text | ex.: `Censo 2022 → 2026` |
| pib_mil_reais | numeric(18,2) | PIB do último ano disponível |
| pib_per_capita | numeric(14,2) | R$ do último ano de PIB |
| ano_pib | smallint | ano de `pib_mil_reais` e `pib_per_capita` |
| cresc_real_pib_pc_pct | numeric(8,4) | §5.2 |
| janela_pib | text | ex.: `2020 → 2023` |
| pib_pc_uf | numeric(14,2) | média ponderada da UF |
| acima_media_uf | boolean | |
| pib_pc_alto | boolean | ≥ P75 nacional |
| dados_suficientes | boolean | os 4 indicadores não nulos |
| motivo_exclusao | text NULL | ex.: `sem Censo 2022; sem PIB 2023` |
| fonte_populacao | text | ex.: `IBGE, tabela 6579, estimativa 2026` |
| fonte_pib | text | ex.: `IBGE, tabela 5938, PIB 2023` |
| atualizado_em | timestamptz | |

- `ano_*`, `janela_*` e `fonte_*` trazem o ano de referência (§5.1) mesmo quando o valor do município é NULL; o número da tabela em `fonte_*` vem de `silver.dim_indicador.agregado`.
- `motivo_exclusao` junta, separadas por `; ` e nesta ordem, as causas que faltam: `sem estimativa de população <ano>`, `sem Censo <ano>`, `sem PIB <N>`, `sem PIB <N−3>`, `sem população <ano>` (denominador ausente por outro motivo que não o Censo), `sem estimativa posterior ao Censo` e `IPCA incompleto entre <N−3> e <N>`. É NULL quando `dados_suficientes`.
- `nulos` da etapa: `populacao`, `pib_per_capita`, `cagr_pop_pct` e `cresc_real_pib_pc_pct`.

**`gold.malha_municipio`** — geometria dos municípios para o mapa (R13; `20_gold/06_malha_municipio.sql`): `municipio_id char(7) PK`, `nome text`, `uf_sigla char(2)`, `regiao_sigla varchar(2)`, `geometria jsonb` (GeoJSON `geometry`, qualidade mínima), `atualizado_em timestamptz`. Índices em `uf_sigla` e `regiao_sigla`.
- Só entra município com geometria. Sem malha carregada a tabela fica vazia e a página avisa.
- **Sincronizada, e não reconstruída** (#93), na transação da gold: um comando apaga a linha que saiu da silver, atualiza a que tem nome, UF, região ou geometria diferente (`IS DISTINCT FROM`) e insere a nova. O estado final é o de um `TRUNCATE` + `INSERT`, mas sem mudança nada é escrito. Não troque por `INSERT ... ON CONFLICT DO UPDATE WHERE` (trava e grava WAL em todas as linhas) nem compare só o `atualizado_em` da silver (perderia um município renomeado). `atualizado_em` diz quando a linha mudou pela última vez.
- Não tem nota nem posição: o app junta, em pandas, a geometria com o ranking que já está na tela.
- A etapa registra `linhas_inseridas` e `linhas_atualizadas` e, se alguma linha saiu, `detalhe` = `<n> removida(s): sem geometria na silver`.

**`gold.resumo_ia`** — resumo por IA, um por recorte (R15; `00_ddl/14_resumo_ia.sql`; geração e validação em §11.1)
| Coluna | Tipo | Nota |
|---|---|---|
| recorte_tipo | text | `brasil` / `regiao` / `uf` (`CHECK`) |
| recorte | text | `BR`, sigla da região ou da UF |
| texto | text | um parágrafo, já validado: todo número dele existe em `entrada` |
| modelo | text | ex.: `openai/gpt-oss-120b` |
| prompt_versao | text | versão de `prompts/resumo_ranking.md` |
| entrada_hash | text | sha256(entrada canônica + `prompt_versao` + `modelo`); igual ao gravado = nenhuma chamada |
| entrada | jsonb | exatamente o que a IA recebeu (top 5, termômetro, pesos, anos) e a base da validação |
| gerado_em | timestamptz | `clock_timestamp()`: o instante em que o resumo foi gravado |
| | | `PRIMARY KEY (recorte_tipo, recorte)` |

**Não é truncada** pelas `20_gold/*.sql`: o pipeline a escreve **depois** do `COMMIT` da gold, e ela guarda o último resumo válido de cada recorte (uma falha da IA mantém o anterior). Só o pipeline escreve; a `radar_app` só lê.

**`gold.pesos_ranking`** — pesos por vertical (R11; prepara o P2 multivertical; seed em `07_seed_pesos_ranking.sql`): `vertical text`, `criterio text` (`CHECK`: `populacao`, `pib_per_capita`, `crescimento_pop`, `dinamismo`), `peso numeric(5,4)` (`CHECK` entre 0 e 1), `PRIMARY KEY (vertical, criterio)`. Seed `academia` → 0,30 / 0,30 / 0,25 / 0,15, com `ON CONFLICT DO NOTHING`: reexecutar a DDL não sobrescreve um peso ajustado no banco. A soma = 1 é conferida pela checagem `pesos_soma_1` (§11).

**`gold.faixa_ranking`** — faixa de população padrão, por vertical (#143; `00_ddl/07_faixa_ranking.sql`): `vertical text PK`, `pop_min` e `pop_max integer` (habitantes; `CHECK (pop_min <= pop_max)`). Seed `academia` → 100.000 a 500.000, também `ON CONFLICT DO NOTHING`. É o lugar único da faixa: `gold.fn_ranking`, o app, o resumo por IA e a checagem `ranking_recortes_elegiveis` leem daqui. Se ela mudar no banco, o ranking materializado acompanha na próxima execução do pipeline.

**`gold.fn_ranking(p_uf text DEFAULT NULL, p_regiao text DEFAULT NULL, p_pop_min int DEFAULT NULL, p_pop_max int DEFAULT NULL, p_vertical text DEFAULT 'academia', p_pesos jsonb DEFAULT NULL)`** — função SQL `STABLE` (`00_ddl/09_fn_ranking.sql`), o único lugar da regra do ranking
- `p_uf` é a sigla da UF e `p_regiao`, a da região; os dois nulos significam Brasil. São dois parâmetros porque `SE` é a sigla de Sergipe e a do Sudeste.
- Lê `gold.indicadores_municipio`, a faixa de `gold.faixa_ranking` (para o limite não informado) e os pesos de `gold.pesos_ranking`. Devolve as colunas de `gold.ranking_expansao` menos `recorte_tipo` e `recorte`, ordenadas por `posicao`.
- Vertical sem os quatro critérios, ou sem faixa padrão quando falta um limite → 0 linhas: não há score sem peso, e o ausente não vira zero.
- **Pesos personalizados (`p_pesos`, R11):** `jsonb` opcional, como `{"populacao":0.4,"pib_per_capita":0.3,"crescimento_pop":0.2,"dinamismo":0.1}`, que **substitui** os pesos da tabela. `gold.fn_pesos_ranking(p_vertical, p_pesos)` (plpgsql, `STABLE`) o valida: objeto com exatamente os 4 critérios, cada valor numérico entre 0 e 1 e `abs(soma - 1) <= 0,0001`. Qualquer falha levanta erro (SQLSTATE `22023`, `invalid_parameter_value`), e não 0 linhas, para não se confundir com "recorte sem elegíveis". Os pesos valem como enviados, sem normalização.
- `CREATE OR REPLACE` não troca a lista de argumentos: para mudá-la, apague antes a assinatura antiga. O `GRANT EXECUTE` das duas funções está em `10_role_radar_app.sql`.

**`gold.ranking_expansao`** — o ranking do cliente (nome exigido pelo desafio): `fn_ranking` com a faixa padrão, materializada para 33 recortes (Brasil, 5 regiões e 27 UFs). Sem coluna `vertical`: na v1 só existe `academia`
| Coluna | Tipo | Nota |
|---|---|---|
| recorte_tipo | text | `brasil` / `regiao` / `uf` |
| recorte | text | `BR`, sigla da região ou sigla da UF |
| municipio_id | char(7) | |
| nome, uf_sigla, regiao_sigla | text | para o dashboard não precisar de join |
| pctl_populacao, pctl_pib_pc, pctl_cresc_pop, pctl_dinamismo | numeric(6,2) | **nota de cada critério** (0–100) |
| contrib_populacao, contrib_pib_pc, contrib_cresc_pop, contrib_dinamismo | numeric(6,2) | nota × peso |
| score | numeric(6,2) | **nota final** (0–100) |
| posicao | integer | |
| | | `PRIMARY KEY (recorte_tipo, recorte, municipio_id)` |

**`gold.serie_municipio`** — uma linha por município × ano com população ou PIB (R14; `20_gold/05_serie_municipio.sql`; ~140 mil linhas)
| Coluna | Tipo | Nota |
|---|---|---|
| municipio_id | char(7) | PK com `ano` |
| ano | smallint | PK com `municipio_id` |
| populacao | integer | população do ano N, regra única do §5.2, arredondada para exibir |
| origem_populacao | text | `estimativa`, `censo` ou `interpolada` (`CHECK`); NULL sem população |
| base_populacao | text | `projeção anterior ao Censo AAAA` (ano < Censo) ou `Censo AAAA`: marca a quebra de base das estimativas (ADR-4) |
| pib_mil_reais | numeric(18,2) | PIB do ano; NULL se a fonte não trouxe |
| pib_per_capita | numeric(14,2) | `pib × 1000 / pop(N)` com a população NÃO arredondada; NULL sem PIB ou sem população |
| pib_pc_uf | numeric(14,2) | média ponderada da UF no ano (`Σ PIB / Σ pop`, só municípios com os dois, §5.2) |
| atualizado_em | timestamptz | |

A regra da população do ano N mora na view `silver.vw_populacao_municipio_ano` (`00_ddl/13_serie_municipio.sql`), lida por `01_indicadores_municipio.sql` e por `05_serie_municipio.sql`: o PIB per capita do último ano da série é idêntico ao de `indicadores_municipio`. A `radar_app` não lê a view. `nulos` da etapa: `populacao`, `pib_mil_reais` e `pib_per_capita`.

**`gold.vw_regiao_pib_alto`** (view, M5; `00_ddl/08_vw_regiao_pib_alto.sql`): `regiao_nome`, `municipios`, `municipios_pib_pc_alto`, `pct_pib_pc_alto`. `municipios` conta os municípios da região **com PIB per capita calculado** (o mesmo universo do P75) e é o denominador de `pct_pib_pc_alto` (0–100, 2 casas).

**`gold.vw_fonte_indicador_macro`** (view, R7, legenda do Termômetro; `00_ddl/11_vw_fonte_indicador_macro.sql`): `indicador`, `fonte`, `codigo`, `rotulo`, uma linha por indicador macro de `silver.dim_indicador`. `codigo` é a série do SGS ou o agregado do IBGE; `rotulo` é o texto pronto (`BCB/SGS 432`, `BCB/SGS 10813`, `IBGE 7060`). Assim o app não guarda nenhum código. Ela executa com os direitos do dono (sem `security_invoker`): a `radar_app` lê a view e continua sem acesso à `silver`.

**`gold.contexto_macro`** — uma linha por mês, com Selic, câmbio e IPCA (nome exigido pelo desafio; §5.7). Colunas `numeric` sem precisão
| Coluna | Tipo | Nota |
|---|---|---|
| mes | date PK | dia 1 (`dim_calendario.inicio_mes`) |
| selic_meta | numeric | último valor não nulo do mês |
| dolar_fim_mes | numeric | último dia útil (sem feriados, §3.3) do mês com cotação (série 10813) |
| dolar_media | numeric | média das cotações não nulas do mês |
| ipca_mensal | numeric | IBGE 7060/63 |
| ipca_12m | numeric | IBGE 7060/2265 |

**`gold.termometro_sinal`** — um registro por indicador, sempre 3 (§5.6): `indicador text PK` (`selic`, `ipca_12m`, `dolar`), `data_referencia date`, `valor_atual numeric`, `data_base date`, `valor_base numeric`, `variacao numeric`, `unidade_variacao text` (`p.p.` ou `%`), `sinal text` (`favoravel` / `neutro` / `desfavoravel`), `regra text` (texto exibido na tela).

**`gold.termometro_veredito`** — uma linha: `data_referencia date PK`, `favoraveis smallint`, `desfavoraveis smallint`, `veredito text` (`Expandir agora` / `Expandir com cautela` / `Esperar`), `calculado_em timestamptz`.

### 3.5 Ops (observabilidade)
**`ops.execucao`**
| Coluna | Tipo | Nota |
|---|---|---|
| execucao_id | uuid PK | `gen_random_uuid()` |
| iniciado_em, finalizado_em | timestamptz | |
| gatilho | text | `agenda` / `manual` |
| escopo | text | `bcb` / `ibge` / `todas` |
| modo | text | `incremental` / `full` / `sem_coleta` (§7) |
| status | text | `rodando` / `sucesso` / `parcial` / `falha` |
| erro | text NULL | |

**`ops.execucao_etapa`** — uma linha por tabela (ou por partição de coleta) processada numa execução
| Coluna | Tipo | Nota |
|---|---|---|
| id | bigserial PK | |
| execucao_id | uuid FK → ops.execucao | |
| camada | text | `bronze` / `silver` / `gold` |
| tabela | text | ex.: `ibge_agregados`, `fato_indicador_municipal` |
| status | text | `sucesso` / `falha` |
| linhas_inseridas, linhas_atualizadas | integer | default 0 |
| linhas_descartadas | integer | default 0; ex.: município fora de `dim_municipio` (§4 item 5) |
| nulos | jsonb NULL | nulos por indicador, ex.: `{"populacao_estimada": 1}` (§4 item 10) |
| duracao_ms | integer NULL | |
| detalhe | text NULL | na falha de coleta, a URL e a mensagem de erro (§6.3) |
| registrado_em | timestamptz | default `now()` |

**`ops.checagem_qualidade`** — uma linha por checagem e execução (§11)
| Coluna | Tipo | Nota |
|---|---|---|
| id | bigserial PK | |
| execucao_id | uuid FK → ops.execucao | |
| camada | text | `bronze` / `silver` / `gold` (a validação por partição do §6.4 é `bronze`) |
| checagem | text | nome curto da regra |
| bloqueante | boolean | |
| passou | boolean | |
| detalhe | text NULL | |
| registrado_em | timestamptz | default `now()` |

Os domínios (`gatilho`, `escopo`, `modo`, `status`, `camada`) são `CHECK` no banco.

---

## 4. Regras de transformação: bronze → silver

Arquivos em `src/transformacao/sql/10_silver/`.

**Como o runner executa (vale para todas as pastas de `sql/`).** `src/transformacao/runner.py` roda os `.sql` de uma pasta em ordem alfabética, dentro de uma transação: ou a pasta inteira entra, ou nada entra, e o primeiro erro interrompe tudo com o nome do arquivo. Se quem chama já abriu uma transação, a pasta vira um savepoint dentro dela. CLI: `python -m src.transformacao.runner --ddl` ou `--pasta <nome>`, com `--param chave=valor` repetível. `executar_pasta(conn, pasta, params, prefixo="")` aceita um prefixo de nome de arquivo, usado para rodar só as checagens de uma camada (`silver_*`, `gold_*`).

**Etapas (#152).** Cada comando de `10_silver/` e `20_gold/` que carrega uma tabela termina com um `SELECT` das próprias métricas: `tabela` na primeira coluna e, quando se aplicam, `linhas_inseridas`, `linhas_atualizadas`, `linhas_descartadas`, `nulos` (jsonb) e `detalhe`. Com `execucao_id` nos parâmetros, o runner grava cada uma em `ops.execucao_etapa` (a camada vem da pasta, e a duração é a do arquivo), na mesma transação. Nenhum `.sql` escreve em `ops.execucao_etapa`; coluna fora dessa lista é erro, e um teste exige as métricas em todo arquivo novo.

**Parâmetros do SQL.** O runner faz `SELECT set_config('radar.<chave>', valor, true)` antes do primeiro arquivo. O valor vale até o fim da transação externa, mesmo depois de a pasta (savepoint) terminar; para voltar ao padrão na mesma conexão, passe o parâmetro vazio (`data_referencia=''`). Nomes em `snake_case`, sem acento.

| Parâmetro | Como ler no SQL | Uso |
|---|---|---|
| `radar.execucao_id` | `nullif(current_setting('radar.execucao_id', true), '')::uuid` | Checagens da silver |
| `radar.data_referencia` (`AAAA-MM-DD`) | `coalesce(nullif(current_setting('radar.data_referencia', true), '')::date, current_date)` | O "hoje" do SQL. O pipeline não o passa (vale `current_date`); quem o define são os testes e a depuração |

Todo SQL que precisar da data de hoje usa essa expressão, nunca `current_date` direto. Usam: `01_dim_calendario.sql`, `03_contexto_macro.sql`, `04_termometro.sql`, `silver_02_alertas.sql` e `gold_02_alertas.sql`.

**Regras, na ordem de carga** (dimensões antes dos fatos, por causa das FKs; a faixa `1x_` é dos fatos; bronze vazia → nada a fazer):

1. **Versão mais recente por partição.** De cada tabela bronze, usar só a resposta mais nova por chave de partição:
   `SELECT DISTINCT ON (agregado, variavel, localidades, periodos) ... ORDER BY ..., coletado_em DESC, id DESC` (o `id` desempata respostas gravadas no mesmo instante).
2. **Dimensões** (`01_dim_calendario.sql` a `05_dim_malha_municipio.sql`).
   - **Geográficas.** A resposta mais recente da API Localidades, `ORDER BY coletado_em DESC, id DESC LIMIT 1`, alimenta `dim_regiao`, `dim_uf` e `dim_municipio`, com `SELECT DISTINCT ON (<id>)` em cada nível. Linha que some da API **não** é apagada (os fatos dependem dela); a checagem `municipios_igual_api` detecta a divergência.
   - **Calendário.** `generate_series`; `nome_mes` vem de um array em português, e não de `to_char`, que depende do locale do servidor.
   - **Malha.** A resposta mais recente de cada (`uf_id`, `qualidade`, `intrarregiao`); `lpad(properties.codarea, 7, '0')` vira `municipio_id` e `geometry`, `geometria`. Feature sem geometria é ignorada; código fora de `dim_municipio` é descartado e contado.
3. **Achatar o JSON do IBGE.** Cada linha vira uma combinação de localidade + período + valor:
   ```sql
   FROM b,
        jsonb_array_elements(b.payload)              AS v,
        jsonb_array_elements(v -> 'resultados')      AS r,
        jsonb_array_elements(r -> 'series')          AS s,
        jsonb_each_text(s -> 'serie')                AS kv(periodo, valor_txt)
   -- localidade = s -> 'localidade' ->> 'id', periodo = kv.periodo
   ```
   - Agregados municipais (6579, 4709, 5938): `ano = periodo::smallint` → `fato_indicador_municipal`.
   - IPCA (7060): `data = to_date(periodo, 'YYYYMM')` (dia 1 do mês) → `fato_indicador_macro`. A localidade é `1` (Brasil) e não vira chave.
4. **Limpar valores.** `silver.fn_valor_numerico(text)` (`00_ddl/04_silver.sql`, `IMMUTABLE`, #147) é o único lugar da regra: texto que não case com `^-?[0-9]+(\.[0-9]+)?$` vira **NULL, nunca zero**. Isso cobre `-`, `..`, `...`, `X` e vazio. No IBGE, `-` significa "zero absoluto", mas população ou PIB municipal iguais a zero não existem. O IPCA pode ser negativo, e a regex aceita o sinal.
   - **PIB negativo vira NULL** (#67), em `11_fato_indicador_municipal.sql`, e entra na contagem de nulos. O IBGE publica casos raros (Guamaré/RN em 2012), e a bronze guarda o original. Só o PIB tem essa regra.
5. **Códigos padronizados.** Município: `lpad(id, 7, '0')::char(7)`. UF e região: `smallint` com os IDs do IBGE. Linha cujo município não existe em `dim_municipio`, ou cuja data está fora de `dim_calendario`, é descartada e contada em `linhas_descartadas`, uma por chave do fato (depois da deduplicação do item 8). Nada disso quebra a FK.
6. **Indicador de cada linha.** Vem do join com `dim_indicador` (§3.3) pelo par (`agregado`, `variavel`) no IBGE ou por `serie_sgs` no BCB, filtrado por `escopo`: nenhum código de fonte fica fixo no SQL.
7. **BCB.** `to_date(data, 'DD/MM/YYYY')`; `valor` passa pela regra do item 4.
8. **Remover duplicados**, em dois níveis: a resposta mais recente de cada partição (item 1; no BCB, `serie_codigo, data_inicial, data_final`) e depois `DISTINCT ON` pela chave do fato, com a coleta mais recente (`coletado_em DESC, id DESC`). Isso resolve a sobreposição das janelas do BCB (§7).
9. **Upsert sem ruído.**
   ```sql
   INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor) VALUES (...)
   ON CONFLICT (municipio_id, ano, indicador) DO UPDATE
     SET valor = EXCLUDED.valor, atualizado_em = now()
   WHERE silver.fato_indicador_municipal.valor IS DISTINCT FROM EXCLUDED.valor;
   ```
   Assim, `linhas_atualizadas` conta só mudanças reais (revisões da fonte).
   Um CTE com `RETURNING (xmax = 0) AS inserida` separa `linhas_inseridas` de `linhas_atualizadas`.
10. **Contagem de nulos.** Cada fato leva em `nulos` a quantidade por indicador (R3), sobre as linhas válidas da execução (depois da deduplicação e dos descartes), com todos os indicadores do escopo, inclusive os zerados. Ex.: `{"pib": 0, "populacao_censo": 0, "populacao_estimada": 1}`.
11. **Estatísticas no fim da carga (#106).** `90_estatisticas.sql` roda `ANALYZE` em todas as tabelas da silver, na mesma transação, para a `20_gold` planejar com o tamanho real; sem ele, a consulta de `01_indicadores_municipio.sql` pode não terminar. **Tabela nova na silver entra na lista do arquivo** (um teste confere).

Arquivos dos fatos, cada um num único statement com CTEs: `11_fato_indicador_municipal.sql` e `12_fato_indicador_macro.sql` (lê as duas bronzes, IBGE e BCB). O filtro `315[7169]` do IPCA é da coleta (§2.2); a silver não o reaplica.

---

## 5. Regras de transformação: silver → gold

Arquivos em `src/transformacao/sql/20_gold/`, todos na **mesma transação** (`TRUNCATE` + `INSERT`; a malha é sincronizada, §3.4).

### 5.1 População
- `populacao` e `ano_populacao`: valor de `populacao_estimada` no **maior ano disponível** (hoje 2026).
- `pib_mil_reais` e `ano_pib`: valor de `pib` no **maior ano disponível** (hoje 2023).
- "Maior ano disponível" = `max(ano)` com valor não nulo na silver, **o mesmo para todos os municípios** (não é o maior ano de cada um). Município sem valor nesse ano fica com o indicador NULL e o motivo em `motivo_exclusao`; ele não cai para um ano mais antigo, porque o ranking compara municípios no mesmo ano de referência (PRD §7.1). O ano do Censo também vem de `max(ano)` de `populacao_censo`. Nenhum ano fica fixo no SQL.

### 5.2 Indicadores derivados
| Indicador | Fórmula | Hoje |
|---|---|---|
| **Crescimento populacional** (`cagr_pop_pct`) | `((pop_ult / pop_censo2022)^(1/(ano_ult − 2022)) − 1) × 100` | Censo 2022 → estimativa 2026 (4 anos) |
| **População do ano N** (denominador do PIB pc) | estimativa de N se existir; N = ano do Censo → Censo; N entre o Censo e a primeira estimativa posterior do município → interpolação geométrica `censo × (est_prox/censo)^((N − ano_censo)/(ano_prox − ano_censo))`; anos antes do Censo = estimativa da tabela 6579; fora disso, NULL | 2023 = `censo2022 × (est2024/censo2022)^(1/2)` |
| **PIB per capita** (`pib_per_capita`) | `pib_mil_reais × 1000 / pop(N)`, com N = último ano de PIB | 2023 |
| **Índice de preços anual** `I(a)` | número-índice mensal acumulado de `ipca_mensal` (IBGE 7060/63) desde 2020-01 (`Π(1 + v/100)`), médio no ano `a` | |
| **Dinamismo** (`cresc_real_pib_pc_pct`) | `((pc(N) / (pc(N−3) × I(N)/I(N−3)))^(1/3) − 1) × 100` | 2020 → 2023 |
| **Média da UF** (`pib_pc_uf`) | `Σ PIB da UF / Σ população da UF` no ano N (ponderada, é o PIB per capita real da UF), só com os municípios que têm PIB e população de N | |
| `acima_media_uf` | `pib_per_capita > pib_pc_uf` | |
| `pib_pc_alto` | `pib_per_capita ≥ P75 nacional` (`percentile_cont(0.75)` sobre os não nulos) | |

`acima_media_uf` e `pib_pc_alto` comparam o `pib_per_capita` já arredondado (o valor que a tela mostra) e ficam NULL quando ele é NULL. A população interpolada não é arredondada.

O IPCA da tabela 7060 começa em 2020-01, então o deflator cobre `N − 3 ≥ 2020`. Hoje N = 2023 e N − 3 = 2020. Como N só cresce, a cobertura não piora. Se faltar algum mês do ano `a` (sem linha ou com valor NULL), `I(a)` fica NULL e o dinamismo também, sem usar média parcial.

**Mês ausente no meio da série.** O SQL acumula o índice a partir de janeiro de N − 3 (a base se cancela na razão `I(N)/I(N−3)`). Um mês ausente **antes** de N − 3 não afeta nada; um mês ausente **dentro** da janela N − 3 … N deixa o deflator e o dinamismo NULL para todos os municípios, com o motivo `IPCA incompleto entre <N−3> e <N>`.

**Série anual (`gold.serie_municipio`, R14).** As mesmas fórmulas, para cada ano com população ou PIB. `base_populacao` separa os anos anteriores ao Censo (estimativas que partiam de projeções do Censo 2010) dos anos a partir dele, por causa da quebra de base da ADR-4. Ausente vira NULL.

A janela da população é Censo 2022 → última estimativa porque misturar as duas bases distorce a taxa (ADR-4).

### 5.3 Elegibilidade
Um município entra no ranking só se, nesta ordem:
1. pertence ao recorte (`p_uf IS NULL OR uf_sigla = p_uf`) e (`p_regiao IS NULL OR regiao_sigla = p_regiao`);
2. `populacao BETWEEN p_pop_min AND p_pop_max`;
3. `dados_suficientes = true` (os quatro indicadores não nulos).

Quem falha no item 3 aparece na lista "sem dados suficientes" com `motivo_exclusao`, nunca com nota zero. Exemplo real: 5101837 (sem Censo 2022 e sem PIB).

### 5.4 Score
Dentro do conjunto elegível:
- `pctl_x = percent_rank() OVER (ORDER BY x) × 100` para cada indicador: `populacao` → `pctl_populacao`, `pib_per_capita` → `pctl_pib_pc`, `cagr_pop_pct` → `pctl_cresc_pop`, `cresc_real_pib_pc_pct` → `pctl_dinamismo`. Com um único elegível, percentil = 100 (o `percent_rank` daria 0). Empates recebem o mesmo percentil.
- `contrib_x = peso_x × pctl_x` (pesos de `gold.pesos_ranking`, ou os de `p_pesos` quando informados; §3.4).
- `score = Σ contrib_x` (0 a 100).
- Arredondamento: `pctl_x = round(·, 2)`, `contrib_x = round(peso_x × pctl_x, 2)` e `score` = soma das contribuições já arredondadas. Assim o score é exatamente a soma do que a tela mostra.

### 5.5 Posição
`row_number() OVER (ORDER BY score DESC, populacao DESC, municipio_id)`. O desempate fixo garante que a mesma entrada produza sempre a mesma ordem (R5).

`gold.ranking_expansao` = `fn_ranking()` (Brasil) ∪ `fn_ranking(p_regiao => r)` para as 5 regiões ∪ `fn_ranking(p_uf => uf)` para as 27 UFs, com a faixa 100–500 mil.

Arquivo `20_gold/02_ranking_expansao.sql`. Os recortes vêm de `silver.dim_regiao` e `silver.dim_uf`. Um recorte sem município elegível fica sem linhas, e isso não é erro: é o caso do DF, cujo único município, Brasília, está acima da faixa. O `detalhe` da etapa é `<n> de <m> recortes com municípios elegíveis; sem elegíveis: <tipo>:<recorte>, …`.

### 5.6 Termômetro
Base: `silver.fato_indicador_macro`. "Valor base" = último valor com `data ≤ data_atual − intervalo`.

| Indicador | Origem | Comparação | Favorável | Desfavorável | Neutro |
|---|---|---|---|---|---|
| `selic` | BCB 432 | atual − 12 meses antes (p.p.) | ≤ −0,50 | ≥ +0,50 | entre os dois |
| `ipca_12m` | IBGE 7060/2265 | atual − 3 meses antes (p.p.) | ≤ −0,25 **e** valor atual ≤ 4,5% | ≥ +0,25 | demais casos |
| `dolar` | BCB 10813 | (atual / 12 meses antes − 1) × 100 | ≤ −5% | ≥ +10% | entre os dois |

O teto de 4,5% evita que inflação alta, mesmo em queda, conte como favorável. Ele é o teto da meta de inflação (3% ± 1,5 p.p.): se o CMN mudar a meta, ajuste `teto_favoravel`. Os limiares foram calibrados no histórico desde 2019 (ADR-8; #23 e #61).

Regras de cálculo (`20_gold/04_termometro.sql`):
- Data atual = maior data com valor não nulo; valor base = último valor não nulo com `data ≤ data_atual − intervalo` (a base que cai num fim de semana pega a sexta anterior). Selic usa o indicador `selic_meta`.
- A comparação usa a variação em `numeric` exato, sem arredondar, com limites inclusivos. `variacao` guarda o valor exato; o texto da `regra` mostra a variação truncada (em direção a zero) em 2 casas, para o número exibido nunca atingir um limite que o sinal não atingiu.
- `regra` é texto pronto para a tela, em pt-BR com vírgula decimal: `Caiu 0,75 p.p. em 12 meses (favorável se cair ≥ 0,5 p.p.; desfavorável se subir ≥ 0,5 p.p.)`. No IPCA, o teto entra no texto: `(favorável se cair ≥ 0,25 p.p. e estiver em até 4,5%; …)`. Verbos `Caiu`/`Subiu`; variação exatamente zero: `Ficou estável (0,00 p.p.) em 12 meses (…)`.
- Sem dado (indicador sem valor, ou sem valor na data base): a linha continua existindo (sempre 3 sinais), com `sinal` NULL e `regra` = `Sem dado: …`; `variacao` e `unidade_variacao` ficam NULL. Esse sinal não conta como favorável nem desfavorável.
- O teto do IPCA é inclusivo (em 4,50% a queda ainda é favorável) e não mexe no desfavorável.
- Os limiares e o teto (`teto_favoravel`, `NULL` em quem não tem) ficam num `VALUES` no topo do SQL (único lugar da calibração).

**Veredito** (PRD §8): ≥ 2 favoráveis e 0 desfavoráveis → `Expandir agora`; ≥ 2 desfavoráveis → `Esperar`; demais → `Expandir com cautela`. A `data_referencia` do veredito é a maior `data_referencia` dos sinais (`radar.data_referencia`, ou `current_date` sem o parâmetro, se nenhum sinal tem dado, pois é PK). Sempre 1 linha.

### 5.7 Contexto macro mensal
`gold.contexto_macro` (`20_gold/03_contexto_macro.sql`) agrega `silver.fato_indicador_macro` por `dim_calendario.inicio_mes`:
- Selic = último valor do mês; dólar = último dia útil e média do mês; IPCA mensal e 12 meses = valor do mês.
- Uma linha por mês, sem buracos, do primeiro mês com dado macro até o mês corrente (`radar.data_referencia`, §4). Todo o histórico carregado fica na tabela; o dashboard mostra os últimos 24 meses.
- Mês sem valor numa coluna fica `NULL`, nunca zero: é o caso do IPCA do mês corrente até o IBGE divulgar. Sem fatos macro, a tabela fica vazia.
- `nulos` da etapa: por coluna.

---

## 6. Ingestão e limite de volume da API do IBGE

### 6.1 O limite, medido em 2026-12-03
O teto fica entre ~56 mil valores (200, em 19 s) e ~100 mil (500), e a API **não diz que estourou**: devolve um 500 genérico. Por isso o coletor trabalha bem abaixo do teto e trata o 500 como "partição grande demais". Uma consulta de ~18,8 mil valores (MG, 22 períodos) leva 1,8 s na 6579 e 24 s na 5938.

### 6.2 Estratégia de divisão (`src/ingestao/particionador.py`)
O particionador não guarda códigos do IBGE: o coletor lê agregado, variável, `escopo` e `classificacao` de `silver.dim_indicador` e os passa a `planejar_particoes(..., escopo=..., classificacao=...)`. O `escopo` é obrigatório e distingue o IPCA (N1, sem UF) dos agregados municipais; escopo desconhecido levanta `ValueError`. `montar_url` só acrescenta `&classificacao=` quando a partição a traz.

1. **Uma chamada por (agregado, variável, UF)** com `localidades=N6[N3[{uf_id}]]`.
2. **Agrupar períodos** de modo que `municípios_da_UF × nº_períodos ≤ IBGE_LIMITE_VALORES` (padrão **20.000**). Hoje todas as UFs cabem numa chamada com todos os anos; MG (853 municípios) passa a dividir em dois grupos com 24 períodos.
3. **IPCA (7060)**: **uma chamada por variável** (63 e 2265) com todos os meses.
4. **Carga completa** = 1 (Localidades) + 27 × 3 tabelas municipais + 2 (IPCA) + 27 da malha (§2.4, `src/ingestao/malha.py`, que não passa pelo particionador) = **111 chamadas**.

### 6.3 Resiliência (`src/ingestao/http.py`)
- `requests.Session` com `urllib3.Retry`: 3 tentativas, backoff exponencial (`backoff_factor=1`), só em `GET` e só para 429, 502, 503, 504 e os erros de CDN 520, 522 e 524 (#180). O **500 não é repetido**: para uma partição grande ele é determinístico. Vira `ErroColeta(status=500)` na hora, e a bisseção cuida da partição.
- **Resposta 200 que não é JSON** (vazia ou HTML, #186): o `GET` é repetido com as mesmas tentativas e backoff. Se persistir, a mensagem do `ErroColeta` traz o `Content-Type` e o começo do corpo. O `POST` ao Groq não é repetido, porque gasta cota.
- Cada chamada fica dentro de `try/except` (`requests.Timeout`, `requests.ConnectionError`, `requests.HTTPError`). O erro é registrado em `ops.execucao_etapa` e no log (`WARNING`) com a URL e a mensagem, e nunca derruba o pipeline inteiro.
- Timeout de `HTTP_TIMEOUT` segundos (padrão **120**). Pausa de `IBGE_PAUSA_SEGUNDOS` (padrão 0,5 s) entre chamadas; execução sequencial.
- **`ErroColeta` com status 500 ou timeout → bisseção** (no coletor do IBGE, com o particionador): divide a lista de períodos ao meio e tenta cada metade. Se um único período ainda falhar, divide a UF por mesorregião (`N6[N7[{mesorregiao_id}]]`). Os IDs de mesorregião e a contagem de municípios por UF vêm da resposta mais recente em `bronze.ibge_localidades`, para a coleta não depender da transformação. Outros erros (4xx, 502/503/504/52x esgotados, conexão) não dividem: a partição falha direto, e a execução seguinte a busca de novo.
- Partição que falha mesmo assim: `coletar_agregado` a devolve em `ResultadoColeta.falhas` (partição, URL, status e mensagem) e segue com as demais; o pipeline registra cada uma em `ops.execucao_etapa` e a execução termina como `parcial`.
- **Carga completa** (`coletar_agregado` sem `periodos`): antes dos dados, consulta `/metadados` e `/periodos`. `/metadados` só gera aviso (log e `ResultadoColeta.avisos`), sem interromper a carga, quando a variável some do agregado, quando a unidade difere de `dim_indicador.unidade` (sem distinguir maiúsculas) ou quando o nome ou a unidade mudam em relação ao último payload na bronze. Campo vazio no payload conta como não informado e não é comparado (#44).
- A URL dos agregados é montada à mão para manter os colchetes literais (§2.2). A URL gravada em `url` é a que foi de fato enviada.

### 6.4 Validação por partição
Checagem `particao_municipios_completos` (`silver_02_alertas.sql`, camada `bronze`, não bloqueante). Para cada (agregado municipal, UF), os municípios retornados nas respostas mais recentes da bronze (a mesma regra do §4 item 1, união de todas as partições do agregado; a UF vem dos 2 primeiros dígitos do código) devem ser exatamente os de `silver.dim_municipio` naquela UF. Divergência (município faltando ou sobrando) reprova a checagem; o `detalhe` lista até 5 códigos por (agregado, UF).

**Tolerância, derivada dos dados (sem código de município no SQL).** Um município ausente do agregado A é aceito quando não tem nenhum **valor não nulo** em `silver.fato_indicador_municipal` com `ano` até o último ano de A, ou seja, ainda não existia no período que A cobre (#98). Hoje isso vale só para 5101837 (Boa Esperança do Norte, MT), que falta na 4709 e na 5938. Município que já tinha dado até aquele ano e não veio, ou UF inteira sem partição, é divergência. Agregado sem nenhum fato na silver não tolera nada. O `detalhe` informa quantas ausências foram toleradas. Sem agregado municipal em `dim_indicador` ou sem município em `dim_municipio`, a checagem falha.

---

## 7. Carga de dados novos (incremental e idempotente)

O desafio pede um workflow agendado que compare com o último período salvo, busque só o novo e atualize as três camadas. São dois workflows porque as fontes têm ritmos diferentes. O horário é aproximado, porque o GitHub atrasa o `schedule` em horas (#140); os crons ficam fora do minuto 0, o mais atrasado. O atraso não afeta o resultado: a coleta parte do último período salvo.

| Fonte | Agenda (UTC) | O que busca |
|---|---|---|
| **BCB** | `23 12 * * 1-5` (dias úteis, 09:23 de Brasília) | Para cada série: de `max(data)` em `silver.fato_indicador_macro` **menos 10 dias** (feriados e correções) até hoje. Sem watermark, desde `data_inicio_carga` de `dim_indicador`, em janelas de 5 anos. |
| **IBGE** | `53 13 * * 1` (toda segunda, 10:53 de Brasília) | 1) Localidades completo. 2) Para cada agregado, `GET /periodos` comparado com o último período salvo na silver (`max(ano)` em `fato_indicador_municipal`; `max(data)` do IPCA em `fato_indicador_macro`): busca só os **períodos novos + o último já carregado** (pega revisões do IBGE). Sem período novo, nenhuma chamada de dados (nem `/metadados`). Sem watermark, o indicador cai na carga completa. |
| **Malha** (parte do IBGE) | junto do workflow do IBGE | Depois dos agregados, uma chamada por UF da Localidades mais recente na bronze. Com `--full`: as 27 UFs. Sem `--full`: **só as UFs que ainda não têm nenhuma malha** em `bronze.ibge_malhas`. Etapa `bronze / ibge_malhas`; UF com erro vira etapa `falha` com a URL, e a execução fica `parcial`. |
| **Manual** | `workflow_dispatch`, nos dois arquivos | Parâmetros `fonte` (`bcb`/`ibge`/`todas`; o padrão é a fonte do próprio workflow), `full` e `sem_coleta` (com ele, os outros dois são ignorados). O gatilho gravado é `manual`. |

Com ou sem dado novo, o pipeline segue bronze → silver → gold (§1.2) e fica registrado em `ops.execucao`.

Garantias:
- **Bronze:** `ON CONFLICT DO NOTHING` pelo hash. Reexecutar no mesmo dia não duplica nada.
- **Silver:** upsert com `IS DISTINCT FROM`. Valor igual não é reescrito.
- **Gold:** sempre reconstruída inteira após qualquer carga, dentro de uma transação.
- **`--full`:** ignora watermarks e busca tudo de novo nas APIs. Serve para pegar uma revisão antiga da fonte ou refazer a bronze. **Não é preciso depois de mudar uma regra de limpeza:** a silver relê toda a bronze a cada execução.
- **`--sem-coleta` (#142):** refaz silver e gold a partir da bronze, sem chamar o IBGE nem o BCB, com as mesmas checagens, o mesmo `ROLLBACK` e o mesmo registro em `ops`. É o caminho depois de mudar uma regra ou de um problema nas camadas de cima (Contexto, Etapa 3). Não combina com `--fonte` nem `--full`; o `escopo` gravado é `todas`. Fica fora do banner de frescor (§11), porque não traz dado novo. O resumo por IA roda como sempre.
- **`modo`:** `ops.execucao.modo` guarda `incremental` (padrão), `full` ou `sem_coleta`. Série ou agregado sem watermark (silver vazia) cai na carga completa daquele indicador.
- **Concorrência:** os dois workflows usam o mesmo `concurrency: group: pipeline` do GitHub Actions, então nunca rodam ao mesmo tempo.

---

## 8. Aplicação (Streamlit)

App multipágina em `src/app/`. Lê **só a gold** (e `ops` no banner de frescor e na página de Status), com `psycopg` e `st.cache_data(ttl=3600)`. Publicado no Streamlit Community Cloud (§9.5).

Teste dos 30 segundos (Contexto, Etapa 7): a página inicial já mostra, sem clicar em nada, o veredito do momento, as 5 cidades prioritárias com a nota final e o porquê de cada uma (o critério com maior contribuição).

| Página | Arquivo | Responde |
|---|---|---|
| Início | `main.py` | C2, C3, R15 |
| Ranking | `paginas/1_Ranking.py` | C1, C2, R13 |
| Mercado da UF | `paginas/2_Mercado_da_UF.py` | M1–M4 |
| Municípios | `paginas/3_Municipios.py` | Etapa 7 |
| Brasil por região | `paginas/4_Brasil_por_Regiao.py` | M5 |
| Termômetro | `paginas/5_Termometro.py` | E1–E3, C3 |
| Status do pipeline | `paginas/6_Status.py` | R9 |

### Regras de todas as páginas
- **Filtros globais:** região (padrão "Todas"), UF (padrão MG, ou "Todas"; a lista mostra só as UFs da região escolhida) e faixa de população (digitada em mil habitantes; padrão de `gold.faixa_ranking`). Região inexistente ou UF fora da região voltam para "Todas"; mínimo maior que o máximo é invertido.
- **Origem do ranking:** faixa e pesos padrão → `gold.ranking_expansao`; outra faixa ou pesos personalizados → `gold.fn_ranking`. Os dois caminhos devolvem as mesmas colunas.
- **Fonte e ano** abaixo de cada indicador (colunas `fonte_*`, `ano_*`), conforme R7.
- **Frescor** (`avaliar_frescor`), em todas as páginas, sobre `max(finalizado_em)` das execuções `sucesso` (§11): em dia → legenda discreta com data e hora de Brasília; mais de 7 dias → alerta amarelo; última execução terminada com `falha` (a travada conta, §11) → aviso com a data da falha e a dos dados exibidos; nenhum `sucesso` → alerta. `parcial` não gera aviso próprio.
- **Filtro vazio:** "Nenhum município nesta faixa" e a sugestão de ampliar a faixa.
- **Formatação:** padrão brasileiro (`1.234,5`), percentuais com 1 casa. Ausente é `—`, nunca zero.
- **Tabelas (#80):** coluna numérica vai ao `st.dataframe` como **número**, para ordenar pelo valor; o texto pt-BR é só exibição, por `formatacao.estilizar_tabela` (`Styler.format`) e `componentes.renderizar_tabela` (`placeholder="—"`, que exige Streamlit 1.52+). Não use `st.column_config.NumberColumn(format=...)`: ele faz o Streamlit ignorar o `Styler`. Limitação do Streamlit: ao ordenar, a célula vazia entra como 0.
- **Gráficos:** `plotly`, sempre desenhados por `graficos.renderizar(figura)`, o único lugar que chama `st.plotly_chart` e define o separador pt-BR.
- **Menu (#103):** `main.py` roda em todas as páginas e monta o menu com `st.navigation`, a partir da tupla `PAGINAS`. As URLs (`/Ranking`, `/Mercado_da_UF`, `/Municipios`, `/Brasil_por_Regiao`, `/Termometro`, `/Status`) já foram compartilhadas e não mudam (`url_path`). Os arquivos ficam em `src/app/paginas/`, **não** em `pages/`, que liga o menu automático do Streamlit.
- **Imports:** `streamlit run src/app/main.py` só põe `src/app/` no `sys.path`; por isso `main.py` e cada página começam com `import raiz` (ordem garantida pelo `ruff.toml`).

### Módulos
- **`dados.py`** é o único lugar com SQL no app. Toda consulta é parametrizada (`%(nome)s`, nunca f-string), em transação `READ ONLY`, com cache. A conexão vem de `config.ler_db_url_app()`, por um pool do `psycopg-pool` em `st.cache_resource` (#150): até 4 conexões, nasce vazio, fecha a parada há 5 minutos e testa cada uma antes de usar.
- **Listas dos filtros** (`ler_recortes`) vêm de `gold.indicadores_municipio`: regiões na ordem do IBGE, UFs em ordem alfabética.
- **"Sem dados suficientes"** (`ler_sem_dados`): municípios do recorte com `dados_suficientes` falso ou nulo e população na faixa. Quem não tem população entra sempre, porque não dá para dizer que está fora da faixa.
- **Lógica fora das páginas (#145).** Uma página não pode ser importada (o nome começa com dígito), então ela só monta a tela, e as funções puras ficam em `formatacao.py`, `graficos.py`, `ranking.py`, `exportacao.py`, `mapa.py`, `pesos.py`, `municipios.py` e `termometro.py`.
- **`componentes.py`**: `iniciar_pagina()` desenha os filtros e o banner e devolve `Filtros(regiao, uf, pop_min, pop_max, faixa_padrao)`; sem banco, mostra um erro genérico e para a página (o detalhe vai só para o log). Os filtros ficam em chaves próprias de `st.session_state` (`filtro_regiao`, `filtro_uf`, `filtro_pop_min`, `filtro_pop_max`), copiadas dos widgets por `on_change`, porque o Streamlit apaga o estado de widget ao trocar de página. Guarda também os textos do termômetro: `TITULOS_SINAL`, `ROTULOS_SINAL` e `CORES_VEREDITO`.
- **`src/criterios.py` (#144)** guarda os textos dos 4 critérios (`CRITERIOS`, sem peso) e a regra do "principal motivo" (`identificar_criterio_principal`: maior contribuição; empate fica com o primeiro na ordem dos critérios). O app e o resumo por IA importam daqui, e por isso ele não importa `streamlit` nem `pandas`. `rotular_motivo(chave)` junta critério e indicador curto: `Poder de compra (PIB per capita)`.

### Início (`main.py`)
- De cima para baixo: veredito com a contagem de sinais e os 3 sinais resumidos; resumo por IA; "Cidades para priorizar" com o top 5 do filtro atual (posição, nome, população, nota final e `Destaque: poder de compra (PIB per capita, nota 87 de 100)`); linha dos pesos, lida de `gold.pesos_ranking`; links para as demais páginas.
- **Resumo por IA (R15):** texto de `dados.ler_resumo_ia`, com o selo "Gerado por IA" e a data de geração em horário de Brasília. Não aparece, sem aviso, fora da faixa padrão, sem resumo no recorte, sem a tabela no banco ou quando as cinco cidades que ele recebeu (`entrada.ranking[].nome`) não são as do top 5 atual, para nunca mostrar texto sobre um ranking antigo. O `$` é escapado, para o Markdown não abri-lo como fórmula.

### Ranking (`1_Ranking.py`)
- **Tabela top 10:** posição, município, UF, principal motivo, nota de cada critério e nota final, com 1 casa. Top 5 com fundo e "★" na posição, para não depender só de cor.
- **Barras empilhadas** das 4 contribuições, com a nota final no fim de cada barra; uma cor fixa por critério. Fontes, anos e janelas logo abaixo.
- **Exportar CSV (R12):** só quando há elegíveis. Leva o **ranking completo do filtro**, com os pesos em uso, na ordem da posição. As colunas iniciais são as da tela (`Posição` como número puro); depois vêm população, PIB per capita, crescimento populacional e crescimento real do PIB per capita, cada um com ano e fonte ou período, e `Top 5` (Sim/Não). Formato para Excel pt-BR: UTF-8 com BOM, separador `;`, decimal `,`, sem separador de milhar, sem índice, CRLF; ausente vira célula vazia. Nome: `ranking_<UF | sigla da região | BR>_<min>-<max>mil_<AAAA-MM-DD>.csv`, com a data de hoje em Brasília.
- **Sem dados suficientes:** município, UF, população e `motivo_exclusao`, sem nota. Continua na tela mesmo com o filtro sem elegíveis, assim como o bloco explicativo.
- **"Como o ranking é calculado":** linguagem simples, com a faixa do filtro e os pesos em uso (nunca fixos no código; sem pesos no banco, aviso): (1) quem entra; (2) os 4 critérios e o peso de cada um; (3) a nota de 0 a 100 é a posição do município entre os elegíveis (percentil); (4) nota final = soma das notas × pesos; (5) limitações: sem concorrência, PIB com ~2 anos de atraso, PIB per capita ≠ renda.
- **Ajuste de pesos (R11):** 4 sliders em % (0 a 100, passo 1), iniciados com `dados.ler_pesos()`. Soma diferente de 100% é **bloqueada** (não normaliza), com mensagem, e o ranking segue com os últimos pesos válidos. Com 100%, tudo na tela recalcula na hora. Pesos diferentes do padrão mostram o aviso "Pesos personalizados"; "Voltar ao padrão" restaura os do banco. O estado fica em `ranking_pesos_rascunho_pct` e `ranking_pesos_validos_pct`, que sobrevivem à troca de página.
- **Mapa (R13):** choropleth plotly sem mapa base (mesmo assim, o Plotly baixa o contorno do mundo de `cdn.plot.ly` no navegador), com a geometria de `dados.ler_malha(uf, regiao)` e a cor do `score` (escala fixa 0 a 100) **do mesmo DataFrame da tabela**, então ele segue filtros e pesos. Município com polígono e fora do ranking fica **cinza**. O hover mostra nome, UF, posição e nota, ou "Fora do ranking". **Brasil inteiro não é desenhado** (5,6 mil polígonos deixariam a página lenta): um aviso pede região ou UF. Malha vazia: aviso, e o resto da página segue. Fonte: "IBGE, API de Malhas v3 (geometria simplificada)".
- **Orientação dos anéis (#105):** o IBGE entrega o anel externo anti-horário (RFC 7946), e o d3-geo do Plotly o quer **horário**, com os buracos anti-horários; sem a inversão, cada município pinta o quadro inteiro. `mapa.orientar_geometria_d3` roda dentro do cache de `dados.ler_malha` (#148). A gold guarda a geometria como veio.

### Mercado da UF (`2_Mercado_da_UF.py`)
- Quatro blocos com título em forma de pergunta (barras horizontais, tabela recolhida e "Fonte · ano"), de uma leitura só de `ler_indicadores(uf, regiao)`.
- M1, M2 e M3 ignoram a faixa de população e mostram os 10 maiores por `populacao`, `cagr_pop_pct` (com `janela_pop`) e `pib_per_capita` (com `ano_pib`); nulos ficam de fora.
- M4 usa a faixa do filtro e `acima_media_uf` verdadeiro, ordenado por `pib_per_capita` (top 10; a legenda diz quantas atendem), com `pib_pc_uf` como linha de referência.
- **UF = "Todas":** o recorte é a região escolhida ou o Brasil; os títulos mudam, os municípios levam a sigla da UF e a linha de referência some (a coluna "Média da UF" continua na tabela).
- Recorte sem município: mensagem de filtro vazio. Bloco sem dado: aviso no próprio bloco.

### Municípios (`3_Municipios.py`)
- Lê `ler_indicadores(uf, regiao)` e aplica a faixa em pandas: município **sem população** continua na tabela, com `—` e `motivo_exclusao`. A busca por nome ignora acento, caixa e **também a faixa** (#153); a legenda diz quantos resultados estão fora dela.
- A tabela mostra população, PIB, PIB per capita, crescimento e dinamismo, com o ano de cada um. O cartão do município escolhido mostra os mesmos valores com fonte e ano e a posição na UF, na região e no Brasil (ranking da faixa padrão). Sem posição: "Fora do ranking" com o `motivo_exclusao`, ou a explicação de que a população está fora da faixa padrão.
- **Ficha (R14):** percentis `pctl_*` na UF, na região e no Brasil ("Sem percentis" fora do ranking); gráficos de população (marcador por origem) e de PIB per capita contra a média da UF (`gold.serie_municipio`), com linha tracejada na quebra de base (ADR-4), porque a tendência só se compara dentro de cada base; diferença em % para `pib_pc_uf`. Sem série: "Sem série histórica".

### Brasil por região (`4_Brasil_por_Regiao.py`)
Visão nacional: os filtros não se aplicam. Um `st.radio` alterna a medida e a ordenação entre "% dos municípios" (padrão) e "Quantidade de municípios"; a frase-resposta segue a região do topo. Barras com rótulo `% (n de total)`, tabela, nota do corte do percentil 75 (`ler_corte_pib_pc_alto`) e fonte do PIB. Região sem dado mostra `—` e vai para o fim. View vazia: aviso próprio.

### Termômetro (`5_Termometro.py`)
Veredito, 3 cartões de sinal (valor atual, base e `regra`) e gráficos mensais dos últimos 24 meses de `gold.contexto_macro`, com a fonte de `gold.vw_fonte_indicador_macro`.

### Status (`6_Status.py`)
Não usa os filtros. Mostra a última execução `sucesso`, o tamanho do banco (`pg_database_size`) contra o limite de 500 MB (aviso a partir de 80%) e as últimas 20 execuções. Para a execução escolhida (padrão: a mais recente): o que falhou, as etapas por camada e tabela (linhas inseridas, atualizadas e descartadas, nulos por indicador) e todas as checagens, reprovadas e bloqueantes primeiro, sem lista fixa de nomes. Execução `parcial` ou travada (§11) ganha aviso próprio.

---

## 9. Stack, estrutura e como rodar

### 9.1 Stack
| Camada | Tecnologia |
|---|---|
| Linguagem | Python 3.12 |
| Coleta | `requests` + `urllib3.Retry` |
| Banco | Supabase (PostgreSQL 15+), schemas `bronze`/`silver`/`gold`/`ops` |
| Driver | `psycopg[binary]` 3 |
| Transformação | SQL puro, versionado em arquivos |
| Dashboard | `streamlit` (1.52+), `pandas`, `plotly` |
| Resumo por IA (P1) | API do Groq, por `requests` (via `src/ingestao/http.py`), sem SDK: os SDKs usam `httpx` e escapariam da regra 6 do `AGENTS.md` e do `responses` dos testes |
| Agendamento | GitHub Actions (cron) |
| Testes | `pytest` |
| Config | `python-dotenv` |
| Gestão de tarefas | GitHub Issues no repositório do projeto; commits citam a issue (`Refs #N` / `Closes #N`) |

**Dependências (#81, #139).** Dois arquivos instaláveis, com **toda** versão fixa, direta ou transitiva:
- `requirements-pipeline.txt`: só o que o pipeline usa (`requests`, `psycopg[binary]`, `python-dotenv`). É o que os workflows do pipeline instalam.
- `requirements.txt`: soma o app (`streamlit`, `pandas`, `plotly`, `psycopg-pool`), os testes (`pytest`, `responses`) e o lint (`ruff`). É o que o Streamlit Community Cloud instala.
- Os dois são gerados dos `.in` de mesmo nome, nunca editados à mão. Biblioteca nova usada fora de `src/app/` vai no `requirements-pipeline.in`; o pipeline não pode importar `streamlit`, `pandas` nem `plotly`. Como recompilar: [`docs/operacao.md`](docs/operacao.md#atualizar-dependências).
- O `playwright` fica fora dos dois: só o `conferir_app.yml` o instala, com versão fixa no workflow.

### 9.2 Estrutura do repositório
O papel de cada pasta e módulo está no `AGENTS.md` ("Estrutura de pastas"). A árvore:
```
radar-expansao/
├── .github/dependabot.yml      # PRs semanais de versão das bibliotecas e das actions
├── .github/workflows/          # bcb, ibge, pipeline, avisos, ci, conferir_app (§9.4)
├── docs/operacao.md            # roteiro de operação
├── src/
│   ├── pipeline.py, config.py, db.py, criterios.py, conferir_app.py, resumo_ia.py
│   ├── ingestao/
│   │   ├── http.py             # sessões, retry, timeout: GET (obter_json) e POST (postar_json)
│   │   ├── particionador.py    # divisão UF × períodos e bisseção
│   │   └── ibge.py, malha.py, bcb.py   # Localidades + Agregados, Malhas v3 e SGS → bronze
│   ├── transformacao/
│   │   ├── runner.py           # executa os .sql em ordem
│   │   ├── analise/            # SQL de análise, NÃO executado pelo runner
│   │   └── sql/                # 00_ddl, 10_silver, 20_gold, 90_qualidade
│   └── app/
│       ├── main.py             # arquivo principal no Streamlit Community Cloud (página Início)
│       ├── raiz.py             # põe a raiz do repositório no sys.path
│       ├── recarga.py          # descarta os módulos antigos de src/ depois de um deploy (§9.5)
│       ├── dados.py, componentes.py, formatacao.py, graficos.py          # base comum (§8)
│       ├── ranking.py, exportacao.py, mapa.py, pesos.py, municipios.py, termometro.py
│       └── paginas/            # 1_Ranking … 6_Status
├── tests/                      # test_*.py, conftest.py, apoio.py, travas.py e fixtures/ (§12)
├── prompts/resumo_ranking.md   # prompt do resumo por IA, com `versao: N` no cabeçalho (§11.1)
├── compose.yaml, pytest.ini, ruff.toml, .env.example
└── requirements.in|.txt, requirements-pipeline.in|.txt   # §9.1
```

### 9.3 Como rodar localmente
Passo a passo no [`README.md`](README.md#como-rodar-localmente): ambiente, `.env`, DDL, carga completa, dashboard e testes.

**Lint (#79).** `python -m ruff check src tests` tem de sair com 0 erros. O `ruff.toml` fixa a versão (`required-version`, a mesma do `requirements.txt`), `target-version = "py312"`, `line-length = 120` e a seção do isort para o `import raiz`. Exceções: `DTZ007` nos testes e `noqa`, com o motivo na linha, nos dois `except Exception` que não podem derrubar o pipeline nem o app (`src/config.py`, `src/resumo_ia.py`).

### 9.4 Agendamento no GitHub Actions
Configuração, disparo manual, avisos e como testá-los: [`docs/operacao.md`](docs/operacao.md). Os contratos:

| Workflow | Quando | O que faz |
|---|---|---|
| `bcb.yml`, `ibge.yml` | cron (§7) e `workflow_dispatch` | Têm a agenda, os inputs e o `concurrency`, e chamam o `pipeline.yml` |
| `pipeline.yml` | `workflow_call` (#151) | Os passos dos dois: instala o `requirements-pipeline.txt` e roda `python -m src.pipeline` |
| `avisos.yml` | `workflow_run` dos pipelines e do `conferir_app.yml`; toda segunda | Abre issue de falha, de execução parcial ou de 45 dias sem commit |
| `ci.yml` | pull request, push na `main` e `workflow_dispatch` | Lint e testes com o Postgres 17 do `compose.yaml`. Fica fora do `avisos.yml`: o check vermelho é o aviso |
| `conferir_app.yml` | push na `main` que mexe no app, toda quarta e `workflow_dispatch` | Abre as 7 páginas do app publicado (§9.5) |

- **Permissões mínimas:** `contents: read`; só o `avisos.yml` tem `issues: write` (e `actions: read`, para ver os passos da execução), e ele não faz checkout nem recebe secrets. Actions fixadas pelo SHA do commit, com a versão em comentário.
- **Secrets:** só os pipelines os recebem (`SUPABASE_DB_URL` e `GROQ_API_KEY`), como variáveis de ambiente do job. Inputs também passam por `env`, nunca interpolados no script. O `ci.yml` e o `conferir_app.yml` não recebem secret nenhum.
- **`concurrency: { group: pipeline, cancel-in-progress: false }`** nos dois pipelines: o segundo espera o primeiro. `timeout-minutes`: 20 no `bcb.yml` e 40 no `ibge.yml`. O `conferir_app.yml` não tem `concurrency`: uma execução cancelada abriria uma issue falsa. No `ci.yml` é por ref, e um push novo cancela a rodada anterior.
- **Execução parcial (#120):** o pipeline grava `status=<sucesso|parcial>` em `$GITHUB_OUTPUT`; com `parcial` roda o passo **"Marcar execução parcial"**, e é esse nome que o `avisos.yml` procura (um teste confere que os dois arquivos dizem o mesmo). Toda `parcial` avisa, inclusive a primeira: esperar duas seguidas atrasaria o aviso do IBGE, que é semanal, em até duas semanas.
- **Banco no CI:** sem banco, os testes de integração viram `skip` e o pytest sairia verde; por isso o `ci.yml` testa a conexão antes. A imagem vem do primeiro registro que responder entre ECR público, `mirror.gcr.io` e Docker Hub, porque eles limitam o download anônimo nos runners (#193).
- **Conexão:** **pooler Supavisor em modo session (porta 5432, IPv4)**. A conexão direta do Supabase é só IPv6, que os runners do GitHub não têm.

### 9.5 Deploy no Streamlit Community Cloud (obrigatório)
Criar, recriar e consertar o app: [`docs/operacao.md`](docs/operacao.md#app-publicado). Os contratos:
- App **público** (exigência do desafio), da branch `main`, arquivo `src/app/main.py`, Python 3.12. O único secret é a `SUPABASE_DB_URL_APP` (role `radar_app`, §13.2), pelo mesmo pooler do §9.4; nunca a `SUPABASE_DB_URL`. O link vai no topo do `README.md`.
- Todo push na `main` republica o app. **O Streamlit sozinho não troca os módulos já importados** (#108). Por isso o `main.py` chama `recarga.descartar_modulos_antigos()` **antes** de importar o resto do app (#158): se a impressão digital (SHA-256) dos `.py` de `src/` mudou, ele tira todos os módulos de `src` de `sys.modules` e limpa o `st.cache_data`, com uma trava para sessões simultâneas. Quem roda logo depois do deploy é a versão antiga do `recarga.py`, chamada pelo `main.py` novo: **o nome da função não muda**.
- O `conferir_app.yml` (`src/conferir_app.py`, #138) abre as 7 páginas num Chromium headless. Uma página passa quando o script terminou, não há `stException` e o `st.title` é o dela. Um teste confere que `conferir_app.PAGINAS` bate com as URLs e os títulos do app.

---

## 10. Variáveis de ambiente
Todas vão para o `.env.example` (regra do `AGENTS.md`). Nenhum segredo no código.

| Variável | Obrigatória | Padrão | Uso |
|---|---|---|---|
| `SUPABASE_DB_URL` | sim | — | Pipeline. `postgresql://postgres.<ref>:<senha>@aws-0-<regiao>.pooler.supabase.com:5432/postgres` |
| `SUPABASE_DB_URL_APP` | sim no deploy; local, opcional | usa `SUPABASE_DB_URL` (só local) | Dashboard, com a role somente leitura `radar_app`. No Streamlit Community Cloud é a única variável configurada |
| `IBGE_LIMITE_VALORES` | não | `20000` | Teto de valores por chamada (§6.2) |
| `IBGE_PAUSA_SEGUNDOS` | não | `0.5` | Pausa entre chamadas |
| `HTTP_TIMEOUT` | não | `120` | Timeout por requisição, em segundos |
| `LOG_LEVEL` | não | `INFO` | |
| `GROQ_API_KEY` | não | — | Chave da API do Groq (console.groq.com, plano gratuito) para o resumo por IA (§11.1). **Só o pipeline** (GitHub Actions Secrets ou `.env` local); nunca vai para o app público. Sem ela, o resumo é pulado sem erro. Lida por `config.ler_groq_api_key()` a cada uso e nunca logada |
| `GROQ_MODELO` | não | `openai/gpt-oss-120b` | Modelo que escreve o resumo. Entra no hash de entrada: trocar de modelo regenera todos os resumos na execução seguinte. Precisa aceitar `reasoning_effort` e `include_reasoning` (família `openai/gpt-oss-*`; outros modelos do Groq podem responder 400) |
| `GROQ_PAUSA_SEGUNDOS` | não | `20` | Pausa entre chamadas ao Groq, para respeitar o limite de tokens por minuto do plano gratuito (conta em §11.1). `0` desliga |
| `GROQ_TETO_SEGUNDOS` | não | `600` | Teto de tempo total do passo de resumo. Ao atingir, para e deixa os recortes restantes para a próxima execução. Deve caber no `timeout-minutes` dos workflows (§9.4) |
| `GITHUB_EVENT_NAME` | não (definida pelo GitHub Actions) | — | `schedule` → `ops.execucao.gatilho = 'agenda'`; qualquer outro valor ou ausente → `manual` |
| `GITHUB_OUTPUT` | não (definida pelo GitHub Actions) | — | Arquivo de saídas do passo: o pipeline grava `status=<sucesso\|parcial>` para o passo "Marcar execução parcial" (§9.4). Ausente → não grava nada |
| `TEST_DB_URL` | só testes | — | Banco descartável para testes de SQL. Local: `postgresql://postgres@127.0.0.1:5433/radar_teste`, o Postgres 17 do `compose.yaml` (sem senha, só em `127.0.0.1`, dados em `tmpfs`). Nunca o banco de produção |

`src/config.py` é o único lugar que lê essas variáveis. Ordem: variável de ambiente (o `.env` é carregado nela sem sobrescrever) → `st.secrets` (só quando o Streamlit já está carregado, ou seja, dentro do app) → padrão. Valor vazio conta como ausente. As opcionais viram constantes na importação; as obrigatórias são lidas só quando acessadas, porque cada ambiente tem só as suas, e a ausência gera `ErroConfiguracao` com o nome da variável, nunca com o valor. Logs de conexão mostram só `host:porta/banco`.

---

## 11. Qualidade de dados e observabilidade

**Registro de uma execução (`src/pipeline.py`, R9).** A conexão é aberta em `autocommit`: o `INSERT` em `ops.execucao` (`rodando`) e cada etapa são confirmados na hora, e cada indicador coletado fica na sua própria transação. Na bronze, o Python grava uma etapa por tabela, com as linhas inseridas, a duração e, em `detalhe`, as chamadas, os indicadores e os avisos de `/metadados`; e uma etapa `falha` por partição ou série que falhou, com `detalhe` = `<indicador>: <URL> (status=<n>): <mensagem>`. As etapas da silver e da gold são gravadas pelo runner (§4).

| Status final | Quando | Código de saída |
|---|---|---|
| `sucesso` | nenhuma falha de coleta e nenhuma checagem bloqueante falhou | 0 |
| `parcial` | alguma partição ou série falhou na coleta, ou alguma checagem bloqueante falhou | 0 (aviso no log; no Actions, anotação e issue pelo `avisos.yml`, §9.4) |
| `falha` | exceção não tratada: grava `erro` (`<Tipo>: <mensagem>`, até 1.000 caracteres) e relança. Se a conexão caiu, tenta gravar numa conexão nova | 1 (o Actions fica vermelho) |

Banco fora do ar antes de abrir o registro → código 1, sem linha em `ops`. O resumo por IA (§11.1) nunca muda o status.

**Execução travada (#84).** Se o processo morre no meio, a linha fica `rodando`. Passados 60 minutos (`db.MINUTOS_EXECUCAO_TRAVADA`, acima do maior `timeout-minutes`), ela é tratada como travada:
- **No app:** a página Status a mostra como "Possivelmente travada", e o banner de frescor a trata como `falha`. O status `travada` só existe na consulta (`dados.py`), nunca em `ops.execucao`; a idade é medida na consulta, e não na tela, por causa do cache de 1 h.
- **No pipeline:** a execução seguinte, ao começar, a fecha como `falha` (`db.encerrar_execucoes_travadas`), com o motivo em `erro` e `finalizado_em` NULL.

**Frescor (R9).** O dashboard lê `max(finalizado_em) WHERE status = 'sucesso'` e alerta se tiver mais de 7 dias. Execuções `sem_coleta` não contam, nem como sucesso nem como falha.

**Checagens.** Arquivos em `src/transformacao/sql/90_qualidade/`, uma linha em `ops.checagem_qualidade` por checagem e execução, com `detalhe` de até 500 caracteres. A não bloqueante que reprova só aparece na página Status: a execução segue `sucesso`.

**Silver** (`silver_01_bloqueantes.sql` e `silver_02_alertas.sql`, gravadas pelo próprio SQL). Uma bloqueante que falha impede a reconstrução da gold: a anterior segue no ar e a execução fica `parcial`.

| Nome (`checagem`) | Bloqueante | Regra |
|---|---|---|
| `municipios_igual_api` | sim | `count(dim_municipio)` = municípios distintos da resposta mais recente de `bronze.ibge_localidades` (`ORDER BY coletado_em DESC, id DESC LIMIT 1`); sem número fixo |
| `ufs_27`, `regioes_5` | sim | `count(dim_uf) = 27`, `count(dim_regiao) = 5` |
| `codigos_coerentes` | sim | `left(municipio_id, 2)::smallint = uf_id` e `left(municipio_id, 1)::smallint = regiao_id` da UF |
| `pk_sem_duplicata` | sim | `count(*) = count(DISTINCT chave)` nas 5 dimensões e nos 2 fatos |
| `valor_positivo` | sim | nenhum `valor <= 0` em `populacao_*` e `pib` (NULL é ignorado; PIB negativo da fonte já chega NULL, §4 item 4) |
| `calendario_cobre_fatos` | sim | `min(dim_calendario.data) <= 2001-01-01` e `max(data)` ≥ maior data dos fatos (`data_referencia` e `data`) |
| `cobertura_populacao` | não | municípios com `populacao_estimada` não nula no último ano ≥ 99,9% de `dim_municipio` |
| `serie_bcb_sem_lacuna` | não | para cada indicador diário com `serie_sgs` em `dim_indicador`: entre observações consecutivas (e entre a última e hoje) nunca mais de 5 dias úteis de `dim_calendario.dia_util` (que já exclui os feriados nacionais, §3.3) sem dado, nos últimos 12 meses até `radar.data_referencia` (sem o parâmetro, `current_date`; §4) |
| `ipca_sem_mes_faltando` | não | para cada indicador macro mensal de `dim_indicador`: todos os meses de `data_inicio_carga` até o último mês com linha (linha com valor NULL conta como presente) |
| `particao_municipios_completos` | não | §6.4; camada `bronze` |

Sem `radar.execucao_id` (ex.: `runner --pasta 90_qualidade`) os arquivos rodam e não gravam nada. Dado ausente reprova a checagem que o inspeciona, enquanto as de "nada ruim presente" (`codigos_coerentes`, `pk_sem_duplicata`, `valor_positivo`) passam numa tabela vazia. Assim, numa silver vazia nenhum SQL quebra, as bloqueantes de contagem reprovam e a gold não é montada.

**Gold** (`gold_01_bloqueantes.sql` e `gold_02_alertas.sql`). `pipeline.reconstruir_gold` faz `BEGIN` → `20_gold/*.sql` → checagens → `COMMIT`, ou `ROLLBACK` se alguma bloqueante reprovar: o dashboard continua com a gold anterior e a execução fica `parcial`.
- **Contrato diferente do da silver:** cada `gold_*.sql` é **um único `SELECT`** com as colunas `checagem, bloqueante, passou, detalhe`, sem gravar nada, porque o `ROLLBACK` apagaria o registro. O Python (`coletar_checagens`) decide e só depois, fora da transação, grava em `ops.checagem_qualidade`. Coluna fora do contrato ou `passou`/`bloqueante` NULL é erro: a execução vira `falha`.
- O `ROLLBACK` também desfaz as etapas `gold / <tabela>`. No lugar, entra a etapa `gold / transacao_gold` com status `falha` e `detalhe` = `ROLLBACK: checagem bloqueante reprovada: <nomes>; a gold anterior foi mantida`.

| Nome (`checagem`) | Bloqueante | Regra |
|---|---|---|
| `pesos_soma_1` | sim | toda vertical de `gold.pesos_ranking` tem os 4 critérios e `sum(peso) = 1`; tabela vazia reprova |
| `ranking_contrib_igual_score` | sim | nenhuma linha de `ranking_expansao` com `abs(Σ contrib − score) > 0,01` ou score/contribuição NULL |
| `ranking_recortes_elegiveis` | sim | em cada um dos 33 recortes (Brasil, `silver.dim_regiao` e `silver.dim_uf`), o nº de linhas é o de municípios de `gold.indicadores_municipio` no recorte, na faixa (`gold.faixa_ranking`) e com `dados_suficientes`. Nenhum recorte fora dos esperados e nenhuma linha de município fora do recorte, da faixa ou sem dados. Recorte sem elegíveis passa (DF). Dimensões vazias ou faixa ausente reprovam |
| `termometro_completo` | sim | `termometro_sinal` com exatamente 3 linhas e `termometro_veredito` com exatamente 1 |
| `indicadores_linhas_igual_dim` | não | `count(gold.indicadores_municipio) = count(silver.dim_municipio)`; `dim_municipio` vazia reprova |
| `indicadores_cobertura_dados` | não | `dados_suficientes` em ≥ 99,9% de **todas** as linhas, sem excluir os municípios sem dados por motivo legítimo. A conta é em inteiros (`suficientes × 1000 ≥ linhas × 999`). O `detalhe` lista até 5 municípios sem dados |
| `contexto_macro_sem_lacuna` | não | todos os meses entre `min(mes)` e `max(mes)` existem; o `detalhe` lista até 12 meses faltando |
| `contexto_macro_mes_corrente` | não | existe a linha do mês de `radar.data_referencia` (§4) |
| `contexto_macro_selic_atual` | não | `selic_meta` não nula no último mês de `contexto_macro` |
| `termometro_sinal_coerente` | não | `sinal` NULL se e só se `variacao` NULL; `favoravel` exige `variacao < 0` e `desfavoravel`, `variacao > 0`. Os limiares não são repetidos aqui: moram em `20_gold/04_termometro.sql` (§5.6) |
| `termometro_datas_proximas` | não | `max(data_referencia) − min(data_referencia)` dos sinais ≤ **80 dias**; sinal sem data reprova. No pior dia normal o último IPCA tem uns 70 dias de atraso frente à Selic e ao dólar; um mês de IPCA perdido (~100 dias) dispara |
| `malha_cobre_municipios` | não | #94. Todo município de `gold.indicadores_municipio` tem malha, e a malha não tem município fora dele. Tolera, como no §6.4, o município sem nenhum valor não nulo em `silver.fato_indicador_municipal` até o último ano do agregado municipal mais antigo (hoje o Censo 2022); sem nenhum fato municipal, nada é tolerado. O `detalhe` dá `<com malha> de <municípios> municípios com malha` e, por UF divergente, `faltam`/`sobram` com até 5 códigos; os tolerados vêm contados. Qualquer das duas tabelas vazia reprova |
| `resumo_ia_numeros` | não | todo número do resumo por IA existe na entrada; gravada pelo Python (§11.1) |

Tabela vazia ou sinal sem data reprova o alerta que a inspeciona. Os dois limites numéricos dos alertas (999 milésimos e 80 dias) ficam num único `VALUES` no topo do arquivo; um teste confere que o SQL e esta seção dizem o mesmo.

### 11.1 Resumo por IA (PRD R15)

Um parágrafo por recorte que explica o ranking e o momento econômico para o diretor. O risco é a IA inventar número; por isso o texto só é publicado se **todo número dele existir nos dados de entrada**.

**Onde roda.** `src/resumo_ia.py`, chamado por `pipeline.executar` **depois do `COMMIT` da gold** e só se ela foi reconstruída: uma falha da IA nunca desfaz a gold. **Cada recorte tem as próprias transações, curtas** (#141): uma lê a entrada e o hash, outra grava o resumo aprovado. Nenhuma fica aberta durante a chamada à API. Erro de SQL num recorte vira falha só dele; se a conexão caiu, o passo para.

**Entrada (`montar_entrada`).** Um JSON por recorte da faixa padrão (33), lido só da gold:
- `recorte` (tipo e nome; UF pela sigla), `municipios_elegiveis`, `faixa_populacao` (em habitantes e em mil), `pesos_pct` (pelo nome de tela do critério) e `referencia` (anos e janelas de população e PIB);
- `ranking`, o top 5: posição, nome, UF, `nota_final`, `destaque` (o "principal motivo" do app), `notas_por_criterio`, `populacao_habitantes`, `pib_per_capita_reais`, `crescimento_populacional_pct_ao_ano` e `crescimento_real_pib_per_capita_pct_ao_ano`;
- `termometro`: veredito, favoráveis, desfavoráveis, total de sinais e o `sinal` de `selic`, `ipca_12m` e `dolar`. **Só a classificação, sem valor, variação nem `regra`:** o dólar muda todo dia útil, e com o valor na entrada os 33 resumos seriam refeitos a cada execução.

Os números vão como a tela os mostra (nota e percentuais com 1 casa, reais sem centavos), os critérios pelo nome de tela (`src/criterios.py`) e as chaves dizem a unidade (#99). Recorte **sem elegíveis** (o DF) não tem resumo, e um antigo é apagado.

**Quando chama a IA.** `entrada_hash = sha256(JSON canônico da entrada + "\n" + prompt_versao + "\n" + modelo)` (chaves ordenadas, sem espaços). Igual ao gravado em `gold.resumo_ia` → nenhuma chamada.

**Prompt.** `prompts/resumo_ranking.md` é o prompt de sistema, com o cabeçalho `versao: N` (vai para `prompt_versao`); a mensagem do usuário é a entrada em JSON. As regras de texto (tamanho, rótulos, o que é proibido) ficam no arquivo. **Suba a versão a cada mudança de texto**: sem isso o hash não muda e nada é regenerado.

**Chamada ao Groq (#97).** `POST https://api.groq.com/openai/v1/chat/completions` via `http.postar_json` (AGENTS.md regra 6), com `Authorization: Bearer <GROQ_API_KEY>` e timeout `HTTP_TIMEOUT`.
- Sessão `criar_sessao_api(repetir_429=False)`: 3 repetições com backoff em 500, 502, 503, 504 e 529; o 429 é tratado em `resumo_ia.py`.
- Corpo: `model` (`GROQ_MODELO`), `messages`, `max_completion_tokens = 2048` (o raciocínio também conta), `reasoning_effort = "low"` e `include_reasoning = false`. Sem `temperature`.
- Só `choices[0].finish_reason = "stop"` com `message.content` não vazio vale; `length`, `content_filter` ou conteúdo vazio são falha. Blocos `<think>...</think>` são descartados (`<think>` sem fechamento é falha).
- A chave nunca entra em log, em exceção nem em `ops`. O consumo de tokens vai para o log.

**Limites do plano gratuito.** O projeto assume o pior caso documentado: 30 req/min, 1K req/dia, **8K tokens/min** e **200K tokens/dia**. Cada chamada gasta ~2 a 4K tokens.
- `GROQ_PAUSA_SEGUNDOS = 20` entre chamadas (3 por minuto).
- 429 por minuto (`solicitar_resumo`): espera o `Retry-After` (sem ele, 20 s) e repete, até 4 tentativas por chamada; `Retry-After` acima de 120 s falha sem esperar. 429 com `per day`/`(TPD)`/`(RPD)` é **cota diária esgotada** (`ErroCotaDiaria`) e interrompe o restante.
- **Teto de tempo** `GROQ_TETO_SEGUNDOS = 600`, para caber no `timeout-minutes` dos workflows. Ao atingi-lo, os recortes que ainda pediriam chamada ficam *adiados* para a próxima execução: o hash continua diferente. Adiar não é falha. Uma carga inicial gera ~28 dos 33 recortes na primeira execução.

**Validação dos números (`validar_numeros`).**
- *Extração* (`extrair_numeros`), formato pt-BR: `1.234,5`, `12,3%`, `0,5 p.p.`, anos, ordinais (`1º`), datas `dd/mm/aaaa` (3 números); `N mil`, `N milhões` e `N bilhões` multiplicam. Sinal ignorado. Números por extenso até `cem` valem o que representam; `mil` ou `milhão` soltos, `metade`, `dobro`, `triplo` e `dezenas` nunca são aceitos; `um`/`uma` não contam. Decimal com ponto (`12.5`) sempre reprova. Nomes da entrada com número por extenso (Sete Lagoas, Três Rios) são ignorados.
- *Permitidos* (`reunir_numeros_permitidos`): todo número da entrada (`bool` e `null` não contam), também arredondado a 0, 1 e 2 casas (meio para cima e meio para o par), e os números dentro de textos da entrada (`Censo 2022 → 2026`, datas ISO). Nada além: soma, razão e "cerca de 300 mil" reprovam.
- *Reprovado*: uma segunda tentativa reenvia a conversa com o texto anterior e os números reprovados. Se reprovar de novo, **não publica**: o resumo anterior fica, e o recorte entra na checagem.
- *Limites conhecidos*: confere que o número existe, não que está ligado ao fato certo; número por extenso acima de `cem` e o sentido (subiu/caiu) não são conferidos. Por isso a tela mostra o ranking ao lado do texto.

**Registro em `ops`.** Nada aqui muda o status da execução nem o código de saída.
- Sem `GROQ_API_KEY`: passo pulado, com log `INFO` e sem nada em `ops`.
- Etapa `gold / resumo_ia`: `linhas_inseridas` = resumos gerados; `detalhe` = gerados, inalterados, sem elegíveis, modelo, versão do prompt, recortes com falha (da API, `erro no banco` ou números reprovados) e adiados pelo teto. Status `falha` se algum recorte falhou.
- Checagem `resumo_ia_numeros`, gravada quando houve validação: `passou = false` com `detalhe` = `<recorte>: <números reprovados>`.
- Falha da API: o recorte fica como estava; 3 falhas seguidas, chave recusada (401/403) ou cota diária esgotada interrompem o restante.

---

## 12. Testes

Rodam com `pytest`, sem rede. **Infraestrutura** (`tests/conftest.py`, `tests/apoio.py`, `tests/travas.py`):
- A sessão aplica `00_ddl/` em `TEST_DB_URL`; cada teste de integração (marcador `integracao`) recebe `conn_teste`, numa transação desfeita no fim (nada de `DROP`/`TRUNCATE`).
- `TEST_DB_URL` vazia ou banco fora do ar viram `skip` com motivo; com o mesmo host, porta e banco de `SUPABASE_DB_URL`, a sessão é abortada.
- Helpers de gravação ficam em `tests/apoio.py` e os cenários prontos (`carregado`, `macro`, `silver_sintetica`) em `conftest.py`; um `test_*.py` nunca importa de outro.
- Cenário caro é montado uma vez por módulo e isolado por savepoint. `test_silver_*` e `test_gold_*` usam a fixture `pilha_de_cenarios` (#60): o módulo declara os montadores em `CENARIOS` e redefine `conn_teste`. O módulo usa uma conexão só: abrir outra faria os testes esperarem as travas da transação.
- `mock_http` (`responses`) bloqueia qualquer requisição sem mock; `carregar_fixture(nome)` lê `tests/fixtures/<nome>.json`. Nenhum teste chama a IA: a `GROQ_API_KEY` é removida do ambiente.
- Nenhum teste lê o relógio: `apoio.DATA_REFERENCIA` (2026-12-03) vai como `radar.data_referencia` no SQL e como `data_final_bcb` em `pipeline.executar`.
- As conexões de teste saem com `statement_timeout` de 60 s (`TEMPO_MAXIMO_COMANDO`, #106).

| Assunto | Arquivos (`tests/`) | O que garantem |
|---|---|---|
| Coleta | `test_http.py`, `test_particionador.py`, `test_ibge.py`, `test_bcb.py`, `test_malha.py` | URLs, divisão ≤ `IBGE_LIMITE_VALORES`, bisseção, janelas de 5 anos, erros (406, 500, timeout), bronze idempotente; a malha, até a gold |
| Silver | `test_limpeza.py`, `test_silver_*.py` | Regra de limpeza num lugar só, achatamento das fixtures reais, deduplicação, descartes, upsert sem ruído, estatísticas |
| Gold | `test_gold_*.py`, `test_ranking.py`, `test_termometro.py` | Fórmulas, elegibilidade, desempate, `SE` (Sudeste) ≠ `SE` (Sergipe), `p_pesos`, limites dos sinais, `COMMIT`/`ROLLBACK`, um caso de falha por alerta |
| Pipeline | `test_pipeline.py`, `test_incremental.py`, `test_runner.py`, `test_qualidade.py`, `test_db.py`, `test_config.py` | Status e código de saída, watermarks, segunda execução com 0 linhas, `--full`, `--sem-coleta`, contrato das métricas |
| DDL e segurança | `test_ddl_*.py`, `test_role_radar_app.py`, `test_conftest.py` | DDL idempotente, constraints, `radar_app` não lê bronze/silver nem escreve, testes nunca em produção |
| App | `test_dados.py`, `test_componentes.py`, `test_formatacao.py`, `test_graficos.py`, `test_pagina_*.py`, `test_recarga.py` | Consultas parametrizadas e só em `gold`/`ops`, nenhum peso fixo, páginas com `AppTest`, módulos trocados depois do deploy |
| Contratos do repositório | `test_requirements.py`, `test_criterios.py`, `test_conferir_app.py` | Versões fixas e iguais nos dois arquivos; pipeline sem as bibliotecas do app; `PAGINAS` igual ao app; workflow de conferência sem secret |
| Resumo por IA | `test_resumo_ia.py` | Extração e validação de números, hash, cliente do Groq (429, cota, teto, chave fora do log), falha sem mudar o status. A fixture é uma resposta real do Groq |

**Reprodutibilidade (PRD §12).** `tests/test_reprodutibilidade.py` compara a impressão digital da `gold.ranking_expansao` em três montagens com a mesma entrada (a gold de novo e a bronze recarregada em ordem inversa): `md5(string_agg(linha::text, ';' ORDER BY recorte_tipo, recorte, posicao, municipio_id))` sobre recorte, posição, município, score, percentis e contribuições. Em produção, a mesma consulta, depois de duas execuções seguidas sem dado municipal novo, deve dar o mesmo `md5`.

**Conferência manual (PRD §12).** Top 10 mais populosos de MG e Selic atual iguais aos sites do IBGE e do BCB, na entrega.

---

## 13. Decisões, segurança e riscos

### 13.1 Decisões de arquitetura (ADRs curtas)
- **ADR-1 — Agendamento no GitHub Actions.** Gratuito, não depende de máquina ligada, os segredos ficam em GitHub Secrets e o histórico de execuções fica visível. Alternativas descartadas: agendador do Windows (exige PC ligado) e `pg_cron` (não roda Python/Requests).
- **ADR-2 — ELT com transformação em SQL no Supabase.** Os dados são pequenos (dezenas de milhares de linhas), o Postgres achata JSONB nativamente e o SQL fica versionado e legível. O Python não carrega DataFrames grandes e a regra do ranking existe num único lugar (`fn_ranking`), usada pelo pipeline e pelo dashboard.
- **ADR-3 — Bronze em tabelas JSONB.** A resposta bruta fica consultável por SQL e alimenta a silver direto, sem etapa extra de leitura de arquivos. O hash dá idempotência sem lógica adicional.
- **ADR-4 — Crescimento populacional entre Censo 2022 e a última estimativa.** As duas pontas têm a mesma base metodológica. A janela é curta (hoje 4 anos), mas é a leitura mais recente e consistente disponível. A taxa geométrica 2010–2022 (variável 10605 do 4709) fica como alternativa documentada.
- **ADR-5 — Séries macro obrigatórias do desafio.** IPCA vem do IBGE (7060: variável 63 mensal, mais a 2265 acumulada em 12 meses) e câmbio da série SGS 10813, como exige o `Contexto.md`, no lugar das séries 433, 13522 e 1 do SGS. Consequências: uma fonte por indicador; o deflator do PIB começa em 2020-01 (suficiente para N − 3 ≥ 2020, §5.2); o termômetro lê câmbio livre (compra) em vez de PTAX (venda), diferença desprezível na variação de 12 meses.
- **ADR-6 — Dashboard no Streamlit Community Cloud.** Obrigatório no desafio (link público). É gratuito, faz deploy direto do GitHub e guarda segredos fora do repositório. Como o link é público, o app usa só a role somente leitura `radar_app` (§13.2).
- **ADR-7 — Silver em modelo estrela com fato "longo".** Os fatos guardam uma linha por (chave, indicador) em vez de uma coluna por indicador. Novos indicadores (permitidos pelo desafio) entram como linha no seed de `dim_indicador`, sem `ALTER TABLE`. A gold faz o pivot.
- **ADR-8 — Limiares do termômetro calibrados no histórico.** Os sinais foram recalculados no fim de cada mês desde 2019 (`src/transformacao/analise/calibracao_termometro.sql`). Selic ±0,5 p.p. e dólar −5%/+10% ficaram como na hipótese do PRD; o dólar é assimétrico de propósito, porque a alta encarece o equipamento importado mais do que a queda ajuda. O IPCA passou de ±0,10 para ±0,25 p.p., porque a faixa menor não filtrava ruído (#23), e ganhou o teto de 4,5% para o sinal favorável (#61). Tratar IPCA acima da meta como sempre desfavorável foi descartado: puniria inflação em queda. Limitação: a janela de 12 meses da Selic atrasa a virada do ciclo. Números e tabelas nas duas issues.

### 13.2 Segurança
- Schemas fora da lista de schemas expostos do PostgREST. Nada é acessível pela chave `anon` do Supabase.
- Role `radar_app` com `USAGE` em `gold` e `ops` e `SELECT` nas tabelas, mais `EXECUTE` em `gold.fn_ranking` e `gold.fn_pesos_ranking`. Sem acesso a `bronze` e `silver`.
  - DDL em `00_ddl/10_role_radar_app.sql`, idempotente: `CREATE ROLE radar_app LOGIN` dentro de um bloco `DO` que consulta `pg_roles` (role é do cluster); `GRANT SELECT ON ALL TABLES` em `gold` e `ops` (inclui as views `vw_regiao_pib_alto` e `vw_fonte_indicador_macro`; esta lê `silver.dim_indicador` com os direitos do dono da view, sem dar acesso à `silver` à role); `ALTER DEFAULT PRIVILEGES IN SCHEMA gold/ops GRANT SELECT ON TABLES`, para tabela nova criada pela role da DDL já nascer legível (é o caso de `gold.malha_municipio`; `bronze.ibge_malhas` e `silver.dim_malha_municipio` continuam fechadas); `REVOKE ALL` em `bronze` e `silver` (desfaz GRANT manual por engano); `ALTER ROLE radar_app SET default_transaction_read_only = on`.
  - **Sem senha no SQL.** No deploy (#32) a senha é definida à mão no SQL Editor do Supabase (`ALTER ROLE radar_app PASSWORD '...'`) e a string de conexão vai só para os Secrets do Streamlit (`SUPABASE_DB_URL_APP`).
- O pipeline usa a role `postgres` só no GitHub Actions e na máquina do engenheiro.
- `.env` e `.streamlit/secrets.toml` no `.gitignore` (já estão).

### 13.3 Riscos
Os riscos de operação (pausa do Supabase, cron desativado, hibernação, módulo antigo no app) e o que fazer em cada um estão em [`docs/operacao.md`](docs/operacao.md#riscos-de-operação).

| Risco | Impacto | Mitigação |
|---|---|---|
| API do IBGE devolve 500 sem explicar | Carga incompleta | Teto conservador (20 mil), bisseção, execução `parcial` com gold anterior preservada |
| IBGE muda ID de tabela/variável ou cria tabela nova de estimativas | Ingestão quebra ou fica desatualizada | Conferir `/metadados` a cada carga completa; IDs só em `silver.dim_indicador` (seed `05_seed_dim_indicador.sql`) |
| Malha do IBGE sem versão/ano na API (§2.4) | Não dá para dizer de que ano é o desenho dos municípios | Data da coleta e hash na bronze; município novo sem polígono (5101837) simplesmente não aparece no mapa |
| Defasagem do PIB (~2 anos) | Ranking usa PIB de 2023 | Ano de referência visível na tela (R7) |
| Denominador do PIB pc em anos ≤ 2021 vem de estimativas da base 2010 | Dinamismo enviesado para cidades superestimadas | Uso em percentil e peso de 15%; limitação documentada; revisitar quando houver 2024+ de PIB |
| IBGE muda a tabela do IPCA (nova estrutura de pesos, como a 7060 substituiu a anterior em 2020) | IPCA para de atualizar | Checagem não bloqueante de mês faltando (§11); conferir `/metadados` na carga completa |
| IA inventa número no resumo (R15) | Diretor decide com dado falso | Validação automática de todo número contra a entrada; reprovado não é publicado (§11.1); a tela mostra o ranking ao lado do texto |
| Limite de 500 MB do Supabase free | Bronze cresce | Dedup por hash; carga completa do IBGE ≈ 10 MB; a malha soma ~11 MB nas três camadas, e cada versão nova, ~1,5 MB na bronze; o tamanho aparece na página Status |

---

## 14. Questões em aberto
| Questão | Quem responde | Bloqueia? |
|---|---|---|
| A faixa 100–500 mil é a certa? Capitais devem ser excluídas mesmo dentro da faixa? | Cliente | Não |
| Os pesos 30/30/25/15 refletem a estratégia da rede? | Cliente + consultoria | Não |

Resolvidas: limiares do termômetro (ADR-8), tabelas e séries exatas (§2, ADR-5), método do crescimento populacional (§5.2, ADR-4), onde o pipeline roda (§9.4, ADR-1) e onde o dashboard é hospedado (§9.5, ADR-6).
