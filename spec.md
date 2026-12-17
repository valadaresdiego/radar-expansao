# Especificação técnica — Radar de Expansão

| Item | Valor |
|---|---|
| Status | v1 |
| Última atualização | 2026-12-17 |
| Documentos relacionados | `prd.md` (requisitos), `Contexto.md` (desafio), `AGENTS.md` (convenções) |
| Stack | Python 3.12 · Requests · SQL (PostgreSQL/Supabase) · Streamlit · GitHub Actions |

Este documento diz **como** o sistema é construído. O **porquê** e o **o quê** estão no `prd.md`. Toda decisão aqui deve atender a um requisito do PRD e aos mínimos obrigatórios do desafio em `Contexto.md` (ver seção 0). Em caso de conflito, o `Contexto.md` prevalece.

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
Arquitetura **ELT** sobre um único Postgres (Supabase), em camadas medalhão. O Python faz só duas coisas: **coletar** (Requests → bronze) e **orquestrar** (executar os scripts SQL em ordem). Toda transformação acontece em SQL dentro do banco.

```mermaid
flowchart LR
    subgraph FONTES["APIs públicas"]
        LOC["IBGE Localidades v1<br/>municípios, UF, região"]
        AGR["IBGE Agregados v3<br/>6579 · 4709 · 5938 · 7060"]
        SGS["BCB SGS<br/>432 · 10813"]
    end

    subgraph ORQ["Orquestração"]
        GHA["GitHub Actions cron<br/>BCB: dias úteis · IBGE: segundas"]
        PIPE["python -m src.pipeline"]
    end

    subgraph ING["src/ingestao (Python + Requests)"]
        HTTP["http.py<br/>retry · backoff · timeout"]
        PART["particionador.py<br/>UF × períodos ≤ limite"]
    end

    subgraph DB["Supabase Postgres"]
        BR[("bronze.*<br/>JSONB bruto + hash")]
        SV[("silver.*<br/>modelo estrela: dim_* e fato_*")]
        GD[("gold.*<br/>indicadores · ranking_expansao · contexto_macro")]
        FN[["gold.fn_ranking()"]]
        OPS[("ops.*<br/>execuções · etapas · qualidade")]
    end

    subgraph APP["src/app (Streamlit Community Cloud)"]
        UI["Ranking · Mercado da UF · Municípios<br/>Brasil por região · Termômetro · Status"]
    end

    GHA --> PIPE --> HTTP
    PART --> HTTP
    LOC & AGR & SGS --> HTTP
    HTTP -->|"INSERT ... ON CONFLICT DO NOTHING"| BR
    BR -->|"SQL 10_silver<br/>achata JSON, limpa, upsert"| SV
    SV -->|"SQL 20_gold<br/>indicadores, percentis, sinais"| GD
    SV --> FN
    GD --> UI
    FN -->|"filtro fora do padrão"| UI
    OPS --> UI
    PIPE -.->|"log de cada etapa"| OPS
```

### 1.2 Uma execução do pipeline
```mermaid
sequenceDiagram
    autonumber
    participant GHA as GitHub Actions
    participant P as src.pipeline
    participant API as IBGE / BCB / Groq
    participant DB as Supabase

    GHA->>P: cron ou workflow_dispatch (--fonte, --full)
    P->>DB: INSERT ops.execucao (status = 'rodando')
    P->>DB: lê watermarks (max(data), anos carregados)
    loop cada partição planejada
        P->>API: GET (com retry e backoff)
        API-->>P: JSON
        P->>DB: INSERT bronze (ON CONFLICT DO NOTHING)
    end
    P->>DB: executa sql/10_silver/*.sql (upsert)
    P->>DB: executa sql/90_qualidade/silver_*.sql
    P->>DB: BEGIN · sql/20_gold/*.sql · checagens gold (SELECT) · COMMIT (ou ROLLBACK)
    P->>DB: INSERT ops.checagem_qualidade (checagens da gold, fora da transação)
    P->>API: resumo por IA, 1 chamada por recorte cujo hash de entrada mudou (só se há GROQ_API_KEY; §11.1)
    P->>DB: valida os números e grava gold.resumo_ia (fora da transação da gold; falha não muda o status)
    P->>DB: UPDATE ops.execucao (status, fim, linhas)
```

### 1.3 Princípios
- **Bronze é imutável e append-only.** Nunca se apaga ou altera uma resposta bruta.
- **Idempotência em todas as camadas.** Rodar duas vezes com os mesmos dados produz o mesmo estado (bronze deduplica por hash, silver faz upsert, gold é reconstruída; a `gold.malha_municipio` é sincronizada, com o mesmo estado final de uma reconstrução, §3.4).
- **Uma única fonte da regra de negócio.** O ranking existe só em `gold.fn_ranking()`. A tabela `gold.ranking_expansao` e o dashboard usam essa função.
- **Gold é atômica.** É reconstruída dentro de uma transação. O dashboard nunca lê um estado parcial.

---

## 2. Fontes de dados: endpoints e parâmetros

Todos os IDs abaixo foram **confirmados em 2026-12-03** chamando os endpoints de metadados e de períodos.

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
- **6579 não tem 2007, 2010, 2022 nem 2023.** 2007 e 2010 foram anos de Contagem e Censo. 2022 vem do 4709 e 2023 é interpolado (§5.2).
- **4709** foi escolhido em vez do 9514 porque não exige fixar classificações (sexo, idade, forma de declaração) em "Total". Mesma variável 93.
- **PIB atrasado em relação à população.** O último PIB (2023) é três anos anterior à última estimativa de população (2026). Cada indicador guarda o próprio ano de referência (§3.4) e o PIB per capita usa a população do mesmo ano do PIB (§5.2), nunca a mais recente.
- **7060** é a tabela do IPCA com a estrutura de pesos de 2020 e começa em janeiro/2020. Os períodos vêm no formato `AAAAMM`. A classificação 315 tem 457 categorias (grupos, itens, subitens). O filtro `315[7169]` (índice geral) é fixado na URL para não depender do comportamento padrão da API; ele não fica em Python: é lido de `silver.dim_indicador.classificacao` (seed `05_seed_dim_indicador.sql`). O IBGE divulga o IPCA por volta do dia 10 do mês seguinte.
- A variável **2265** (acumulado em 12 meses) é um acréscimo permitido pelo desafio. Ela alimenta o termômetro (§5.6) sem precisar recalcular o acumulado a partir da variação mensal.
- Carga completa busca **todos os períodos** das quatro tabelas. O score usa só os anos recentes, mas a série completa alimenta a ficha do município (R14, P1) e custa pouco.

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

O IPCA **não** vem do BCB: a fonte obrigatória é o IBGE (agregado 7060, §2.2). Assim, cada indicador tem uma única fonte, sem duas séries de IPCA para conciliar. As duas séries superam os 36 meses exigidos no R2.

### 2.4 IBGE Malhas v3 (geometria dos municípios, mapa R13)
Conferido em **2026-12-09** chamando a API.

| Item | Valor |
|---|---|
| Endpoint | `GET https://servicodados.ibge.gov.br/api/v3/malhas/estados/{uf_id}?formato=application/vnd.geo+json&qualidade=minima&intrarregiao=municipio` |
| Resposta | GeoJSON `FeatureCollection` (`Content-Type: application/vnd.geo+json`) com uma `Feature` por município; `properties` só traz `codarea` (código de 7 dígitos, string) e `geometry` é `Polygon` (ou `MultiPolygon`) em graus (lon/lat, 4 casas) |
| `formato` | `application/vnd.geo+json` entrega GeoJSON direto. `application/json` entrega TopoJSON (`Topology`, com `arcs`); o coletor usa o GeoJSON. `HTTP 405` com outros formatos; UF inexistente: `HTTP 400` |
| `qualidade` | `minima` (usada), `intermediaria` e `maxima`. Mínima = geometria simplificada, que é o que o limite de 500 MB do Supabase free pede (§13.3) |
| `intrarregiao` | `municipio` divide a UF em municípios; sem ele a resposta é o contorno da UF |
| Versão/ano da malha | A API **não informa** a versão nem o ano da malha na resposta nem em cabeçalho (o `/metadados` só traz centroide e área). A referência é a data da coleta (`coletado_em`, na bronze) e o hash do corpo: se o IBGE republicar a malha, o hash muda e a versão nova entra ao lado da antiga |
| Volume | 27 chamadas (uma por UF), 5.570 polígonos, **3,6 MB** de JSON no total (maior: MG, 853 municípios, 500 KB; menor: DF, 1 KB). Cabeçalho `Cache-Control: max-age=604800` |
| Periodicidade | A malha muda raramente: carga só no `--full` ou quando a UF ainda não tem malha (§7) |

> O município **5101837 (Boa Esperança do Norte, MT)** não vem na malha de MT (instalado depois da malha do IBGE; 5.570 polígonos contra 5.571 municípios na Localidades). Ele não aparece no mapa: o app só desenha quem está em `gold.malha_municipio`. A checagem `malha_cobre_municipios` (§11) tolera essa ausência pelos dados, sem o código no SQL, e avisa se faltar malha de município antigo ou de uma UF inteira.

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
Nomes em português, `snake_case`, sem acento, no banco, nos arquivos e no código Python.

**Banco**
- Schema = camada: `bronze`, `silver`, `gold`, `ops`.
- Bronze: `<fonte>_<api>` (`ibge_agregados`, `bcb_sgs`).
- Silver: `dim_<entidade>` e `fato_<assunto>`.
- Gold: o nome diz o que a tabela responde (`ranking_expansao`); views com prefixo `vw_`, funções com `fn_`.
- Chaves `<entidade>_id`. `municipio_id` é sempre `char(7)` (código IBGE de 7 dígitos), inclusive em gold.
- Datas em `date`, instantes em `timestamptz` (UTC). Colunas de instante terminam em `_em` (`coletado_em`, `atualizado_em`).
- Unidade no nome quando não é óbvia: `pib_mil_reais`, `cagr_pop_pct`.
- Ano de referência em `ano_<indicador>`, fonte em `fonte_<indicador>`.
- Valores monetários em `numeric`, nunca `float`.
- Toda tabela tem chave primária. Toda DDL é idempotente (`CREATE ... IF NOT EXISTS`, `CREATE OR REPLACE`).

**Arquivos**
- SQL: `NN_<tabela>.sql` dentro de cada pasta de `src/transformacao/sql/`, porque o runner executa em ordem alfabética (`01_dim_calendario.sql`).
- Páginas Streamlit: `N_Nome.py` (`1_Ranking.py`, §8).
- Testes: `tests/test_<modulo>.py`.
- Fixtures: `tests/fixtures/<fonte>_<codigo>_<recorte>.json` (`ibge_6579_mg.json`, `bcb_432.json`).

**Python**
- Módulos e funções em `snake_case`; funções começam com verbo (`coletar_agregado`, `montar_url`).
- Constantes e variáveis de ambiente em `MAIUSCULAS`, com prefixo da fonte quando houver (`IBGE_LIMITE_VALORES`).

### 3.2 Bronze (resposta bruta)
Append-only. A resposta é gravada **exatamente como veio**, sem nenhuma transformação. A unicidade inclui `payload_hash` (SHA-256 do corpo da resposta): se a mesma partição retornar o mesmo conteúdo, o `INSERT ... ON CONFLICT DO NOTHING` não cria linha nova. Se o IBGE revisar um número, o hash muda e a nova versão é guardada ao lado da antiga.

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

Detalhes da DDL (`03_bronze.sql`): todas as colunas comuns e as colunas de partição são `NOT NULL` (só `uf_id` e `mesorregiao_id` aceitam NULL), porque NULL nunca conflita num `UNIQUE` e deixaria passar duplicata. As constraints têm nome fixo para o `ON CONFLICT ON CONSTRAINT` ficar legível: `ibge_localidades_payload_hash_uk`, `ibge_agregados_particao_hash_uk`, `bcb_sgs_particao_hash_uk`, `ibge_malhas_particao_hash_uk`. A DDL da malha (bronze, silver e gold) fica num arquivo só, `00_ddl/12_malha.sql`. Cada tabela tem um índice `*_coletado_em_idx` com a chave da partição seguida de `coletado_em DESC`, para a consulta "versão mais recente" do §4 item 1.

### 3.3 Silver (modelo estrela, limpa e tipada)
A silver segue o modelo estrela pedido no desafio (Etapa 4): **dimensões** de região, estado, município e calendário (mais um catálogo de indicadores) e **dois fatos**: indicadores municipais e indicadores macroeconômicos.

**A geografia fica normalizada de propósito.** O fato municipal aponta para `dim_municipio`, que aponta para `dim_uf`, que aponta para `dim_regiao`: nesse eixo o modelo é um floco de neve, e não uma estrela pura. Assim o nome e a sigla de cada UF e região existem numa linha só, com FK, e o enunciado pede as três dimensões. Quem consome não paga os joins: a gold desnormaliza (`uf_sigla`, `regiao_sigla` e `regiao_nome` em `gold.indicadores_municipio`).

```mermaid
erDiagram
    DIM_REGIAO ||--o{ DIM_UF : ""
    DIM_UF ||--o{ DIM_MUNICIPIO : ""
    DIM_MUNICIPIO ||--o{ FATO_INDICADOR_MUNICIPAL : ""
    DIM_CALENDARIO ||--o{ FATO_INDICADOR_MUNICIPAL : ""
    DIM_INDICADOR ||--o{ FATO_INDICADOR_MUNICIPAL : ""
    DIM_CALENDARIO ||--o{ FATO_INDICADOR_MACRO : ""
    DIM_INDICADOR ||--o{ FATO_INDICADOR_MACRO : ""
```

#### Dimensões
**`silver.dim_regiao`** — 5 linhas, vindas da API Localidades
| Coluna | Tipo | Nota |
|---|---|---|
| regiao_id | smallint PK | 1 a 5 (1º dígito do código do município) |
| sigla | varchar(2) | `N`, `NE`, `SE`, `S`, `CO` |
| nome | text | |

**`silver.dim_uf`** — 27 linhas
| Coluna | Tipo | Nota |
|---|---|---|
| uf_id | smallint PK | 2 primeiros dígitos do código do município |
| sigla | char(2) UNIQUE | |
| nome | text | |
| regiao_id | smallint FK → dim_regiao | |

**`silver.dim_municipio`** — uma linha por município
| Coluna | Tipo | Nota |
|---|---|---|
| municipio_id | char(7) PK | código IBGE de 7 dígitos |
| nome | text | |
| uf_id | smallint FK → dim_uf | |
| mesorregiao_id | int | usado no fallback do §6 |
| atualizado_em | timestamptz | |

**`silver.dim_malha_municipio`** — uma linha por município **com geometria** (§2.4; R13)
| Coluna | Tipo | Nota |
|---|---|---|
| municipio_id | char(7) PK | FK → dim_municipio; vem de `properties.codarea` da Feature |
| geometria | jsonb | objeto `geometry` do GeoJSON (`Polygon`/`MultiPolygon`), sem o envelope da Feature |
| atualizado_em | timestamptz | |

**`silver.dim_calendario`** — uma linha por dia, gerada em SQL (`generate_series`) de 2001-01-01 até 31/12 do ano seguinte ao atual (o ano de `radar.data_referencia`, §4)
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

Feriados nacionais (os dias em que o BCB não publica cotação), calculados em `10_silver/01_dim_calendario.sql`, sem lista fixa de anos: 1º/jan, Carnaval (segunda e terça, Páscoa −48 e −47), Sexta-feira Santa (Páscoa −2), Tiradentes (21/abr), Dia do Trabalho (1º/mai), Corpus Christi (Páscoa +60), Independência (7/set), Aparecida (12/out), Finados (2/nov), Proclamação da República (15/nov), Consciência Negra (20/nov, só de 2024 em diante, Lei 14.759/2023) e Natal (25/dez). A Páscoa vem do algoritmo de Meeus/Jones/Butcher em SQL. Não entram feriados estaduais, municipais nem pontos facultativos (24 e 31/dez, quarta-feira de cinzas). O upsert atualiza linhas já existentes (calendário antigo sem feriados) e conta como atualizada só a linha que mudou.

**`silver.dim_indicador`** — seed fixo, um registro por indicador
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
**`gold.indicadores_municipio`** — uma linha por município (inclusive os sem dados)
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

Notas de `gold.indicadores_municipio` (`20_gold/01_indicadores_municipio.sql`): uma linha por município de `silver.dim_municipio`. `ano_*`, `janela_*` e `fonte_*` trazem o ano de referência (§5.1) mesmo quando o valor do município é NULL; o número da tabela em `fonte_*` vem de `silver.dim_indicador.agregado`. `motivo_exclusao` junta, separadas por `; ` e nesta ordem, as causas que faltam: `sem estimativa de população <ano>`, `sem Censo <ano>`, `sem PIB <N>`, `sem PIB <N−3>`, `sem população <ano>` (denominador ausente por outro motivo que não o Censo), `sem estimativa posterior ao Censo` e `IPCA incompleto entre <N−3> e <N>`; é NULL quando `dados_suficientes`. Grava a etapa `gold / indicadores_municipio` com `linhas_inseridas` e `nulos` de `populacao`, `pib_per_capita`, `cagr_pop_pct` e `cresc_real_pib_pc_pct`.

**`gold.malha_municipio`** — geometria dos municípios para o mapa (R13; `00_ddl/12_malha.sql`, preenchida por `20_gold/06_malha_municipio.sql`)
| Coluna | Tipo | Nota |
|---|---|---|
| municipio_id | char(7) PK | |
| nome | text | |
| uf_sigla | char(2) | |
| regiao_sigla | varchar(2) | |
| geometria | jsonb | GeoJSON `geometry` (qualidade mínima) |
| atualizado_em | timestamptz | |

Notas de `gold.malha_municipio`: só entram municípios que têm geometria (um município sem polígono, como o 5101837, fica de fora e o mapa não o desenha); sem malha carregada a tabela fica vazia e a página avisa. **Sincronizada, e não reconstruída** (issue #93), na transação da gold (§1.3), com índices em `uf_sigla` e `regiao_sigla`: um único comando apaga a linha que saiu da silver, atualiza a que tem nome, UF, região ou geometria diferente (`IS DISTINCT FROM`) e insere a nova. O estado final é o mesmo de `TRUNCATE` + `INSERT`, mas a execução do BCB, em que a malha não muda, não escreve nenhuma linha (antes regravava ~4,7 MB por dia, com tupla morta e WAL). `atualizado_em` passa a dizer quando a linha mudou pela última vez. Não se usa `INSERT ... ON CONFLICT DO UPDATE WHERE`: ele trava cada linha em conflito antes de testar o `WHERE`, e a trava grava WAL nas ~5.570 linhas mesmo sem mudança. Também não se compara só o `atualizado_em` da silver: um município renomeado em `dim_municipio` não mexe na malha da silver e ficaria com o nome antigo. Não tem notas nem posição: o app junta, em pandas, a geometria com o DataFrame de ranking que já está na tela (assim o mapa segue filtros e pesos sem duplicar a regra do ranking, AGENTS.md regra 8). A etapa `gold / malha_municipio` registra `linhas_inseridas` e `linhas_atualizadas` (as duas 0 numa execução sem mudança) e, se alguma linha saiu, `detalhe` = `<n> removida(s): sem geometria na silver`. Tamanho medido (2026-12-09, malha completa): JSON bruto 3,6 MB; na bronze, ~1,5 MB (o Postgres comprime o `jsonb` grande em TOAST); silver e gold, ~4,7 MB cada (geometrias por município, sem compressão); **~11 MB no total por carga**, cerca de 2% do limite de 500 MB. Cada versão nova da malha acrescenta ~1,5 MB à bronze.

**`gold.resumo_ia`** — resumo em linguagem natural por IA, um por recorte (PRD R15; `00_ddl/14_resumo_ia.sql`). Detalhes de geração e validação em §11.1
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

Diferente das outras tabelas gold, **não é truncada** pelas `20_gold/*.sql`: é escrita pelo pipeline **depois** do `COMMIT` da gold e guarda o último resumo válido de cada recorte (uma falha da IA mantém o anterior). Só o pipeline escreve (role `postgres`); a `radar_app` só lê (`GRANT SELECT` explícito no arquivo, além do `ALTER DEFAULT PRIVILEGES`). Recorte sem elegíveis (ex.: DF) não tem linha: o pipeline apaga um resumo antigo desse recorte, que ficaria desatualizado.

**`gold.pesos_ranking`** — pesos por vertical (prepara P2 multivertical e R11)
| Coluna | Tipo | Nota |
|---|---|---|
| vertical | text | |
| criterio | text | `populacao`, `pib_per_capita`, `crescimento_pop`, `dinamismo` |
| peso | numeric(5,4) | soma = 1 por vertical (checagem §11) |
| | | `PRIMARY KEY (vertical, criterio)` |

Seed: `academia` → 0,30 / 0,30 / 0,25 / 0,15 (`07_seed_pesos_ranking.sql`, `ON CONFLICT DO NOTHING`: reexecutar a DDL não sobrescreve um peso ajustado no banco). `criterio` tem `CHECK` nos quatro valores acima e `peso` tem `CHECK (peso BETWEEN 0 AND 1)`; a soma = 1 não é constraint, fica na checagem §11.

**`gold.faixa_ranking`** — faixa de população padrão do ranking, por vertical (issue #143; `00_ddl/07_faixa_ranking.sql`; prepara o P2 multivertical)
| Coluna | Tipo | Nota |
|---|---|---|
| vertical | text PK | |
| pop_min, pop_max | integer | em habitantes; `CHECK (pop_min <= pop_max)` |

Seed: `academia` → 100.000 a 500.000 (`ON CONFLICT DO NOTHING`, como nos pesos). É o lugar único da faixa: `gold.fn_ranking`, o app, o resumo por IA e a checagem `ranking_recortes_elegiveis` leem daqui. Mudou a faixa no banco? O ranking materializado acompanha na próxima execução do pipeline.

**`gold.fn_ranking(p_uf text DEFAULT NULL, p_regiao text DEFAULT NULL, p_pop_min int DEFAULT NULL, p_pop_max int DEFAULT NULL, p_vertical text DEFAULT 'academia', p_pesos jsonb DEFAULT NULL)`**
Função SQL `STABLE` que retorna a tabela abaixo. `p_uf` é a sigla da UF e `p_regiao` a sigla da região (`N`, `NE`, `SE`, `S`, `CO`). Os dois nulos significam Brasil. São dois parâmetros, e não um só, porque `SE` é ao mesmo tempo a sigla de Sergipe e a do Sudeste.

Arquivo `00_ddl/09_fn_ranking.sql` (`CREATE OR REPLACE`, que não troca a lista de argumentos: para mudá-la, apague antes a assinatura antiga; o `GRANT EXECUTE` para `radar_app` está em `10_role_radar_app.sql`). Lê `gold.indicadores_municipio`, a faixa padrão de `gold.faixa_ranking` (para `p_pop_min` ou `p_pop_max` não informado) e os pesos de `gold.pesos_ranking`. Devolve as colunas de `gold.ranking_expansao` menos `recorte_tipo` e `recorte`, ordenadas por `posicao`. Se a vertical não tiver os quatro critérios em `gold.pesos_ranking`, ou não tiver faixa padrão e faltar um limite, a função devolve 0 linhas: não há score sem peso, e o ausente não vira zero. Nenhum peso fica escrito no SQL.

**Pesos personalizados (`p_pesos`, R11).** `p_pesos` é um `jsonb` opcional, por exemplo `{"populacao":0.4,"pib_per_capita":0.3,"crescimento_pop":0.2,"dinamismo":0.1}`, que **substitui** os pesos da tabela (`p_vertical` deixa de importar para os pesos). Os pesos efetivos vêm de `gold.fn_pesos_ranking(p_vertical, p_pesos)` (plpgsql, `STABLE`, também com `EXECUTE` para `radar_app`), que valida `p_pesos`: objeto com exatamente os 4 critérios (`populacao`, `pib_per_capita`, `crescimento_pop`, `dinamismo`), cada valor numérico entre 0 e 1 e `abs(soma - 1) <= 0,0001` (uma casa de `numeric(5,4)`). Qualquer falha faz `RAISE EXCEPTION` (SQLSTATE `22023`, `invalid_parameter_value`), e não devolve 0 linhas: um erro explícito não se confunde com "recorte sem elegíveis". Os pesos valem como enviados (a função não normaliza). Com `p_pesos` igual aos da tabela o resultado é idêntico ao padrão. Sem `p_pesos` o comportamento é o de antes.

**`gold.ranking_expansao`** — o ranking do cliente (nome exigido pelo desafio). Materialização de `fn_ranking` com a faixa padrão para 33 recortes: Brasil, 5 regiões e 27 UFs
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

Notas de `gold.ranking_expansao`: sem coluna `vertical` (na v1 só existe `academia`); `recorte_tipo` tem `CHECK` em `brasil`/`regiao`/`uf`.

**`gold.serie_municipio`** — uma linha por município × ano com população ou PIB (R14; `00_ddl/13_serie_municipio.sql`, `20_gold/05_serie_municipio.sql`). Volume esperado: cerca de 25 anos × 5.570 municípios ≈ 140 mil linhas (população 2001–2026 e PIB 2002–2023, só anos com algum dado; ordem de grandeza, a medição real vem da etapa `gold / serie_municipio` de `ops.execucao_etapa`).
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

Notas de `gold.serie_municipio`: a regra da população do ano N mora na view `silver.vw_populacao_municipio_ano` (`00_ddl/13_serie_municipio.sql`), lida por `20_gold/01_indicadores_municipio.sql` (denominador do PIB per capita) e por `20_gold/05_serie_municipio.sql`: uma só versão da regra, e o PIB per capita do último ano da série é idêntico ao de `indicadores_municipio` (testado). A view fica na silver e a `radar_app` não a lê; o app lê só a tabela. Grava a etapa `gold / serie_municipio` com `linhas_inseridas` e `nulos` de `populacao`, `pib_mil_reais` e `pib_per_capita`. O `SELECT` da `radar_app` vem do `ALTER DEFAULT PRIVILEGES` do arquivo da role (roda antes, ordem alfabética).

**`gold.vw_regiao_pib_alto`** (view, M5; `00_ddl/08_vw_regiao_pib_alto.sql`): `regiao_nome`, `municipios`, `municipios_pib_pc_alto`, `pct_pib_pc_alto`. `municipios` conta os municípios da região **com PIB per capita calculado** (o mesmo universo do P75) e é o denominador de `pct_pib_pc_alto` (0–100, 2 casas). Município sem PIB per capita (ex.: 5101837) fica fora da conta.

**`gold.vw_fonte_indicador_macro`** (view, fonte dos indicadores macro para a legenda do Termômetro, PRD R7; `00_ddl/11_vw_fonte_indicador_macro.sql`): `indicador`, `fonte`, `codigo`, `rotulo`, uma linha por indicador de `silver.dim_indicador` com `escopo = 'macro'` (`selic_meta`, `dolar`, `ipca_mensal`, `ipca_12m`). `codigo` é a série do SGS (BCB) ou o agregado (IBGE); `rotulo` é o texto pronto: `BCB/SGS 432`, `BCB/SGS 10813`, `IBGE 7060`. Os códigos moram só em `dim_indicador` (§13.3): o app não guarda nenhum. Escolhida a view (e não coluna `fonte_*` em `contexto_macro`/`termometro_sinal`) porque a fonte é atributo do indicador, não do mês, e assim não muda o schema das tabelas reconstruídas. A view pertence a quem roda a DDL e executa com os direitos do dono (sem `security_invoker`): a `radar_app` lê a view e continua sem acesso à `silver` (§13.2). O `SELECT` vem do `ALTER DEFAULT PRIVILEGES` do arquivo da role, que roda antes (ordem alfabética).

**`gold.contexto_macro`** — uma linha por mês, com a evolução de Selic, câmbio e IPCA (nome exigido pelo desafio; base dos gráficos de 24 meses)
| Coluna | Tipo | Nota |
|---|---|---|
| mes | date PK | dia 1 (`dim_calendario.inicio_mes`) |
| selic_meta | numeric | último valor não nulo do mês |
| dolar_fim_mes | numeric | último dia útil (sem feriados, §3.3) do mês com cotação (série 10813) |
| dolar_media | numeric | média das cotações não nulas do mês |
| ipca_mensal | numeric | IBGE 7060/63 |
| ipca_12m | numeric | IBGE 7060/2265 |

Notas gerais da gold (`06_gold.sql`): as tabelas não têm FK para a silver (são truncadas e reconstruídas, §1.3); os campos de domínio fechado têm `CHECK` com os textos exatos listados (`indicador`, `unidade_variacao`, `sinal`, `veredito`); as colunas de `contexto_macro` e do termômetro são `numeric` sem precisão; fora as PKs, as colunas de valor são nuláveis.

**`gold.termometro_sinal`** — um registro por indicador
| Coluna | Tipo |
|---|---|
| indicador | text PK (`selic`, `ipca_12m`, `dolar`) |
| data_referencia | date |
| valor_atual | numeric |
| data_base | date |
| valor_base | numeric |
| variacao | numeric |
| unidade_variacao | text (`p.p.` ou `%`) |
| sinal | text (`favoravel` / `neutro` / `desfavoravel`) |
| regra | text (texto exibido na tela) |

**`gold.termometro_veredito`** — uma linha
| Coluna | Tipo |
|---|---|
| data_referencia | date PK |
| favoraveis | smallint |
| desfavoraveis | smallint |
| veredito | text (`Expandir agora` / `Expandir com cautela` / `Esperar`) |
| calculado_em | timestamptz |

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

Os domínios (`gatilho`, `escopo`, `modo`, `status`, `camada`) são `CHECK` no banco. Coluna nova numa tabela que já existe entra com `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, porque o `CREATE TABLE IF NOT EXISTS` não altera tabela existente.

---

## 4. Regras de transformação: bronze → silver

Arquivos em `src/transformacao/sql/10_silver/`, executados em ordem alfabética.

**Como o runner executa (vale para todas as pastas de `sql/`).** `src/transformacao/runner.py` roda os `.sql` de uma pasta em ordem alfabética do nome, dentro de uma transação: ou a pasta inteira entra, ou nada entra, e o primeiro erro interrompe tudo com o nome do arquivo. Se quem chama já abriu uma transação, a pasta vira um savepoint dentro dela (é o que permite à gold e às checagens bloqueantes ficarem numa transação só, §5 e §11). CLI: `python -m src.transformacao.runner --ddl` ou `--pasta <nome>` (ex.: `10_silver`), com `--param chave=valor` repetível. `executar_pasta(conn, pasta, params, prefixo="")` aceita um prefixo de nome de arquivo; é assim que o pipeline roda só as checagens de uma camada em `90_qualidade/` (`silver_*`, depois `gold_*`).

**Etapas (issue #152).** Cada comando de `10_silver/` e `20_gold/` que carrega uma tabela termina com um `SELECT` das próprias métricas: `tabela` na primeira coluna e, quando se aplicam, `linhas_inseridas`, `linhas_atualizadas`, `linhas_descartadas`, `nulos` (jsonb) e `detalhe`. Com `execucao_id` nos parâmetros, o runner grava cada uma em `ops.execucao_etapa` (a camada vem da pasta, e a duração é a do arquivo), na mesma transação da pasta. Nenhum `.sql` escreve em `ops.execucao_etapa`; coluna fora dessa lista é erro, e um teste exige as métricas em todo arquivo novo.

**Parâmetros do SQL.** O runner faz `SELECT set_config('radar.<chave>', valor, true)` antes do primeiro arquivo; o valor vale até o fim da transação. No SQL, leia com `current_setting('radar.<chave>', true)`, que devolve NULL quando o parâmetro não foi definido. Há dois parâmetros. `radar.execucao_id` (uuid de `ops.execucao`) é usado nas checagens da silver: `nullif(current_setting('radar.execucao_id', true), '')::uuid`. `radar.data_referencia` (data `AAAA-MM-DD`) é o "hoje" do SQL: `coalesce(nullif(current_setting('radar.data_referencia', true), '')::date, current_date)`. Sem o parâmetro (ou com string vazia) vale `current_date`, e é isso que o pipeline faz em produção: ele não passa o parâmetro. Quem o define são os testes e a depuração (`--param data_referencia=2026-12-03`), para o resultado não mudar com o dia em que rodam. Usam o parâmetro: `01_dim_calendario.sql` (fim do calendário), `03_contexto_macro.sql` (mês corrente), `04_termometro.sql` (data do veredito sem sinais) e `silver_02_alertas.sql` (janela de `serie_bcb_sem_lacuna`). Todo SQL novo que precisar da data de hoje lê o parâmetro com essa expressão, nunca `current_date` direto. O valor vale até o fim da transação externa, mesmo depois de a pasta (savepoint) terminar; quem quiser o fallback no mesmo `conn` passa `data_referencia=''`. Nomes de parâmetro são `snake_case` sem acento.

Ordem de carga: dimensões (`dim_calendario`, `dim_indicador`, `dim_regiao`, `dim_uf`, `dim_municipio`) e depois fatos, para as FKs sempre encontrarem a dimensão.

1. **Versão mais recente por partição.** De cada tabela bronze, usar só a resposta mais nova por chave de partição:
   `SELECT DISTINCT ON (agregado, variavel, localidades, periodos) ... ORDER BY ..., coletado_em DESC, id DESC` (o `id` desempata respostas gravadas no mesmo instante).
2. **Dimensões.** Arquivos `01_dim_calendario.sql` a `04_dim_municipio.sql`; a faixa `1x_` fica para os fatos.
   - **Geográficas.** A resposta mais recente da API Localidades (`view=nivelado`), `ORDER BY coletado_em DESC, id DESC LIMIT 1` (o mesmo critério do coletor), alimenta `dim_regiao` (`regiao-id`, `regiao-sigla`, `regiao-nome`), `dim_uf` e `dim_municipio`, com `SELECT DISTINCT ON (<id>)` em cada nível. Linha que some da API **não** é apagada (os fatos dependem dela pela FK); a contagem do §11 detecta a divergência. Bronze vazia → nada a fazer.
   - **Calendário.** `generate_series` de 2001-01-01 até 31/12 do ano seguinte ao atual; `nome_mes` vem de um array em português (não de `to_char(..., 'TMMonth')`, que depende do locale do servidor).
   - **Etapa.** Cada arquivo faz o upsert do item 9 num CTE com `RETURNING (xmax = 0) AS inserida`, de onde saem `linhas_inseridas` e `linhas_atualizadas` da etapa `silver / <tabela>`.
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
4. **Limpar valores.** `silver.fn_valor_numerico(text)` (`00_ddl/04_silver.sql`, `IMMUTABLE`, issue #147) é o único lugar da regra: qualquer texto que não case com `^-?[0-9]+(\.[0-9]+)?$` vira **NULL, nunca zero**. Isso cobre os símbolos do IBGE: `-`, `..`, `...`, `X` e vazio. No IBGE, `-` significa "zero absoluto", mas população ou PIB municipal iguais a zero não existem, então NULL é o tratamento correto para estes indicadores. Caso real hoje: Boa Esperança do Norte (MT) vem com `"2024": "..."` na tabela 6579. O IPCA pode ser negativo (ex.: `-0.32` em 2026-08); a regex aceita o sinal.
   - **PIB negativo vira NULL** (issue #67). O IBGE publica PIB municipal negativo em casos raros: Guamaré (RN, 2404507) tem −19.046 mil reais em 2012 na tabela 5938. Silver e gold não aceitam PIB negativo, então `pib < 0` vira NULL no `11_fato_indicador_municipal.sql` e entra na contagem de nulos (item 10). A bronze guarda o valor original. Só o PIB tem essa regra; o IPCA negativo é legítimo e a população nunca vem negativa.
5. **Códigos padronizados.** Município: `lpad(id, 7, '0')::char(7)`. UF e região: `smallint` com os mesmos IDs do IBGE em todas as tabelas. Linhas cujo município não existe em `dim_municipio` são descartadas, contadas e registradas em `ops.execucao_etapa.linhas_descartadas` (não quebram a FK). A contagem é feita depois da deduplicação do item 8, ou seja, uma por chave `(municipio_id, ano, indicador)`.
6. **Indicador de cada linha.** (agregado, variável) → `indicador` pelo seed de `dim_indicador`: 6579/9324 → `populacao_estimada`; 4709/93 → `populacao_censo`; 5938/37 → `pib`; 7060/63 → `ipca_mensal`; 7060/2265 → `ipca_12m`.
7. **BCB.** `to_date(data, 'DD/MM/YYYY')`; `valor` passa pela mesma regra do item 4 e vira `numeric`. Série 432 → `selic_meta`; 10813 → `dolar`.
8. **Remover duplicados.** As janelas do BCB se sobrepõem (§7) e a mesma partição do IBGE pode ter várias versões na bronze. Antes do upsert, `DISTINCT ON` pela chave do fato, ficando com a resposta mais recente. A PK impede duplicado residual.
9. **Upsert sem ruído.**
   ```sql
   INSERT INTO silver.fato_indicador_municipal (municipio_id, ano, indicador, valor) VALUES (...)
   ON CONFLICT (municipio_id, ano, indicador) DO UPDATE
     SET valor = EXCLUDED.valor, atualizado_em = now()
   WHERE silver.fato_indicador_municipal.valor IS DISTINCT FROM EXCLUDED.valor;
   ```
   Assim, `linhas_atualizadas` conta só mudanças reais (revisões da fonte).
10. **Contagem de nulos.** As métricas de cada fato levam em `nulos` a quantidade de nulos por indicador (R3). A contagem considera as linhas válidas processadas na execução (depois da deduplicação e dos descartes) e traz todos os indicadores do escopo, inclusive os que têm 0. Ex.: `{"pib": 0, "populacao_censo": 0, "populacao_estimada": 1}`.
11. **Estatísticas no fim da carga (issue #106).** O último arquivo da pasta, `90_estatisticas.sql`, roda `ANALYZE` em todas as tabelas da silver, na mesma transação. O `ANALYZE` conta como vivas as linhas que a própria transação inseriu, então a `20_gold` planeja com o tamanho real das tabelas. Sem ele, quando o autovacuum grava `reltuples = 0` (tabela vazia na hora, como nos testes, que são sempre desfeitos), o planejador estima 1 linha, escolhe laços aninhados e a consulta de `01_indicadores_municipio.sql` não termina. Em produção, vale depois de um upsert grande, antes de o autovacuum alcançar. Tabela nova na silver entra na lista do arquivo; `tests/test_silver_fatos.py` confere que todas as tabelas do schema saem da carga com `reltuples` igual à contagem.

Arquivo do fato municipal: `11_fato_indicador_municipal.sql` (itens 1 e 3 a 10, num único statement com CTEs). O `(agregado, variavel)` vem do join com `dim_indicador` filtrado por `escopo = 'municipal'`; por isso o 7060 fica de fora sem nenhum código fixo no SQL.

Arquivo da malha: `05_dim_malha_municipio.sql` (dimensão, depois de `04_dim_municipio.sql` por causa da FK). Lê a resposta mais recente de cada (`uf_id`, `qualidade`, `intrarregiao`) em `bronze.ibge_malhas` (item 1), acha as Features com `jsonb_array_elements(payload -> 'features')`, usa `lpad(properties.codarea, 7, '0')::char(7)` como `municipio_id` e `geometry` como `geometria`, ignorando Feature sem geometria (objeto). Código fora de `dim_municipio` é descartado e contado em `linhas_descartadas`. Upsert com `IS DISTINCT FROM` na geometria (item 9); etapa `silver / dim_malha_municipio`. Bronze vazia → nada a fazer.

Arquivo do fato macro: `12_fato_indicador_macro.sql` (itens 1, 3, 4 e 6 a 10, num único statement com CTEs; roda depois do 11_). Lê duas bronzes: `bronze.ibge_agregados` (IPCA) e `bronze.bcb_sgs` (Selic e dólar). Os códigos vêm do join com `dim_indicador` filtrado por `escopo = 'macro'` (`agregado`/`variavel` no IBGE, `serie_sgs` no BCB), sem nenhum código de fonte fixo no SQL.
- **Dedup em dois níveis.** Primeiro a resposta mais recente de cada partição (IBGE: `agregado, variavel, localidades, periodos`; BCB: `serie_codigo, data_inicial, data_final`). Depois `DISTINCT ON (indicador, data)` pela coleta mais recente (`coletado_em DESC`, `id DESC`), o que resolve a sobreposição de janelas do BCB (§7): uma linha por data, com o valor da última coleta.
- **Data fora de `dim_calendario`** é descartada e contada em `linhas_descartadas` (não quebra a FK).
- **Valor ausente** (`-`, `...`, vazio) vira NULL, nunca zero; entra na contagem de nulos (item 10) por indicador macro (`dolar`, `ipca_12m`, `ipca_mensal`, `selic_meta`).
- **Classificação do IPCA.** O filtro `315[7169]` (índice geral) é responsabilidade da coleta (§2.2); a silver não o reaplica.

---

## 5. Regras de transformação: silver → gold

Arquivos em `src/transformacao/sql/20_gold/`, todos na **mesma transação** (`TRUNCATE` + `INSERT`; a malha, `06_malha_municipio.sql`, é sincronizada, §3.4).

### 5.1 População
- `populacao` = valor de `indicador = 'populacao_estimada'` no **maior ano disponível** (hoje 2026).
- `pib_mil_reais` = valor de `indicador = 'pib'` no **maior ano disponível** (hoje 2023), com `ano_pib` = esse ano.
- `ano_populacao` = esse ano.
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

**Mês ausente no meio da série.** A base do número-índice se cancela na razão `I(N)/I(N−3)`, então o SQL acumula o índice a partir de janeiro de N − 3 (resultado idêntico ao da base 2020-01). Consequência: um mês ausente **antes** de N − 3 não afeta nada; um mês ausente **dentro** da janela N − 3 … N (inclusive em N − 2 ou N − 1, que quebram a cadeia) deixa o deflator NULL e o dinamismo NULL para todos os municípios, com o motivo `IPCA incompleto entre <N−3> e <N>`.

**Série anual (`gold.serie_municipio`, R14).** Para cada ano com população ou PIB, `populacao` segue a regra "População do ano N" acima (estimativa → Censo → interpolação; a regra vive só em `silver.vw_populacao_municipio_ano`), `pib_per_capita` = `PIB × 1000 / pop(ano)` e `pib_pc_uf` = `Σ PIB / Σ pop` da UF no ano. `base_populacao` separa os anos anteriores ao Censo (estimativas que partiam de projeções do Censo 2010) dos anos a partir dele (ADR-4); o app desenha a quebra de base no gráfico e recomenda comparar a tendência dentro de cada base. Ausente vira NULL.

Por que a janela da população é Censo 2022 → última estimativa: as estimativas de 2024 em diante partem do Censo 2022; as anteriores partiam de projeções do Censo 2010 e superestimaram muitas cidades. Misturar as duas bases distorce a taxa. Ver ADR-4 (§13).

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
- Arredondamento: `pctl_x = round(·, 2)`, `contrib_x = round(peso_x × pctl_x, 2)` e `score` = soma das contribuições já arredondadas. Assim o score é exatamente a soma do que a tela mostra. Se cada contribuição e o score fossem arredondados separadamente, a diferença poderia chegar a 0,025 e passar do limite de 0,01 da checagem (§11).

### 5.5 Posição
`row_number() OVER (ORDER BY score DESC, populacao DESC, municipio_id)`. O desempate fixo garante que a mesma entrada produza sempre a mesma ordem (R5).

`gold.ranking_expansao` = `fn_ranking()` (Brasil) ∪ `fn_ranking(p_regiao => r)` para as 5 regiões ∪ `fn_ranking(p_uf => uf)` para as 27 UFs, com a faixa 100–500 mil.

Arquivo `20_gold/02_ranking_expansao.sql` (`TRUNCATE` + `INSERT`, depois de `01_indicadores_municipio.sql`). Os recortes vêm de `silver.dim_regiao` e `silver.dim_uf`. Um recorte sem município elegível fica sem linhas, e isso não é erro. Exemplo real: o DF tem um único município, Brasília, com cerca de 2,9 milhões de habitantes, acima da faixa. Grava a etapa `gold / ranking_expansao` em `ops.execucao_etapa`, com `linhas_inseridas` e, em `detalhe`, `<n> de <m> recortes com municípios elegíveis; sem elegíveis: <tipo>:<recorte>, …`.

### 5.6 Termômetro
Base: `silver.fato_indicador_macro`. "Valor base" = último valor com `data ≤ data_atual − intervalo`.

| Indicador | Origem | Comparação | Favorável | Desfavorável | Neutro |
|---|---|---|---|---|---|
| `selic` | BCB 432 | atual − 12 meses antes (p.p.) | ≤ −0,50 | ≥ +0,50 | entre os dois |
| `ipca_12m` | IBGE 7060/2265 | atual − 3 meses antes (p.p.) | ≤ −0,25 **e** valor atual ≤ 4,5% | ≥ +0,25 | demais casos |
| `dolar` | BCB 10813 | (atual / 12 meses antes − 1) × 100 | ≤ −5% | ≥ +10% | entre os dois |

A zona neutra de ±0,25 p.p. no IPCA evita que oscilações mínimas troquem o sinal. O teto de 4,5% evita que inflação alta, mesmo em queda, conte como favorável (issue #61, abaixo).

**Calibração (issue #23, `analise/calibracao_termometro.sql`, silver de 2026-12-04: Selic e dólar desde 2019-01, IPCA desde 2020-01).** Recalculando os 3 sinais e o veredito no fim de cada mês, com a regra acima:
- **Selic ±0,5 p.p.: mantido.** Em 84 meses de sinal, 46% favorável, 51% desfavorável e só 2% neutro; a Selic se move em passos de 0,25 p.p. e o comparativo é de 12 meses, então a faixa quase nunca decide (±0,25 daria 0% neutro, ±1,0 daria 12%). Os episódios saem certos: favorável de 2020-01 a 2021-04 (queda até a mínima de 2%, de 2020-08 a 2021-02, e ainda favorável nos dois meses seguintes à primeira alta, por causa da base de 12 meses), desfavorável de 2021-05 a 2023-07 (ciclo de alta de 2% para 13,75%) e de 2024-12 a 2026-03 (alta até 15%). A defasagem é de 12 meses por construção: a Selic parada num patamar alto continua desfavorável até a base sair do ciclo de alta.
- **Dólar −5%/+10%: mantido.** 29% favorável, 44% neutro, 27% desfavorável. O choque de 2020 (+17% a +44% em 12 meses, até +43,6% em 2020-10) e o de 2024-25 (+14% a +28%, de 2024-06 a 2025-03, exceto 2024-09) saem desfavoráveis; a valorização do real de 2022 (−16,8% em 2022-03) e a de 2025-26 (de −6,8% a −11,9%) saem favoráveis. A assimetria é intencional (equipamento importado: a alta pesa mais que a queda ajuda). Alternativas pioram: −10% deixaria só 8% dos meses favoráveis; +5% deixaria 38% desfavoráveis.
- **IPCA ±0,10 p.p. → ±0,25 p.p.: ajustado.** Com ±0,10, só 6% dos meses ficavam neutros (a mediana de |variação| em 3 meses é 0,64 p.p. e o 10º percentil é 0,18), ou seja, a faixa não filtrava ruído e o sinal virava "subiu ou caiu"; o sinal trocava direto de favorável para desfavorável (ou o inverso) 8 vezes, contra 2 com ±0,25 (27% neutro). O efeito no veredito é pequeno: de 2020-12 a 2026-12, "Expandir agora" vai de 9 para 8 meses e "Esperar" fica em 22. ±0,25 também deixa neutros meses em que a inflação estava alta e só oscilou para baixo (por exemplo 2021-12 e 2022-02, com IPCA entre 10,1% e 10,5%).
- **Limitações conhecidas, fora do escopo desta calibração.** O sinal olhava só a variação do IPCA, não o nível (resolvido na issue #61, abaixo). A janela de 12 meses da Selic atrasa a virada do ciclo. O IPCA do mês só existe depois do dia 10 do mês seguinte, então a leitura de fim de mês na análise é um pouco otimista quanto à disponibilidade.

**Nível do IPCA (issue #61, decidido em 2026-12-16).** Só pela variação, o IPCA de 10,38% em 2022-01 (−0,29 p.p. em 3 meses) saía favorável. Regra adotada, a **B**: acima de 4,5% a queda vale neutro. Vereditos no fim de cada mês, de 2020-12 a 2026-12 (73 meses; séries públicas do BCB e do IBGE coletadas em 2026-12-16; Parte 3 de `analise/calibracao_termometro.sql`):

| Regra | IPCA em 2022-01 | Sinais do IPCA que mudam | Expandir agora | Com cautela | Esperar | Vereditos que mudam |
|---|---|---|---|---|---|---|
| A. Só a variação (até a #61) | favorável | – | 8 | 43 | 22 | – |
| **B. Acima de 4,5%, nunca favorável (adotada)** | neutro | 14 | 7 | 44 | 22 | 1 (2024-01) |
| C. Acima do teto da meta do ano, sempre desfavorável | desfavorável | 21 | 7 | 28 | 38 | 17 |

- A C foi descartada porque trata inflação em queda como ruim: de 2022-07 a 2023-02, com o IPCA caindo de 10,1% para 5,6%, o veredito seria `Esperar` em todos os meses.
- 4,5% é o teto da meta de inflação vigente (3% ± 1,5 p.p., meta contínua desde 2025). É um valor fixo: se o CMN mudar a meta, ajuste `teto_favoravel` no `VALUES`. Com o teto de cada ano na B, o único veredito que muda é o mesmo.

Regras de cálculo (`20_gold/04_termometro.sql`):
- Data atual = maior data com valor não nulo; valor base = último valor não nulo com `data ≤ data_atual − intervalo` (a base que cai num fim de semana pega a sexta anterior). Selic usa o indicador `selic_meta`.
- A comparação usa a variação em `numeric` exato, sem arredondar, com limites inclusivos. `variacao` guarda o valor exato; o texto da `regra` mostra a variação truncada (em direção a zero) em 2 casas, para o número exibido nunca atingir um limite que o sinal não atingiu.
- `regra` é texto pronto para a tela, em pt-BR com vírgula decimal: `Caiu 0,75 p.p. em 12 meses (favorável se cair ≥ 0,5 p.p.; desfavorável se subir ≥ 0,5 p.p.)`. No IPCA, o teto entra no texto: `(favorável se cair ≥ 0,25 p.p. e estiver em até 4,5%; …)`. Verbos `Caiu`/`Subiu`; variação exatamente zero: `Ficou estável (0,00 p.p.) em 12 meses (…)`.
- Sem dado (indicador sem valor, ou sem valor na data base): a linha continua existindo (sempre 3 sinais), com `sinal` NULL e `regra` = `Sem dado: …`; `variacao` e `unidade_variacao` ficam NULL. Esse sinal não conta como favorável nem desfavorável.
- O teto do IPCA é inclusivo (em 4,50% a queda ainda é favorável) e não mexe no desfavorável.
- Os limiares e o teto (`teto_favoravel`, `NULL` em quem não tem) ficam num `VALUES` no topo do SQL (único lugar da calibração).

**Veredito** (PRD §8): ≥ 2 favoráveis e 0 desfavoráveis → `Expandir agora`; ≥ 2 desfavoráveis → `Esperar`; demais → `Expandir com cautela`. A `data_referencia` do veredito é a maior `data_referencia` dos sinais (`radar.data_referencia`, ou `current_date` sem o parâmetro, se nenhum sinal tem dado, pois é PK). Sempre 1 linha.

### 5.7 Contexto macro mensal
`gold.contexto_macro` agrega `silver.fato_indicador_macro` por `dim_calendario.inicio_mes`: Selic = último valor do mês, dólar = último dia útil e média do mês, IPCA mensal e 12 meses = valor do mês. Mantém todo o histórico carregado (desde 2019 para Selic e dólar, desde 2020 para IPCA); o dashboard mostra os últimos 24 meses. O mês corrente aparece com o IPCA nulo até o IBGE divulgar o índice (por volta do dia 10 do mês seguinte). A tabela tem uma linha por mês, sem buracos, do primeiro mês com dado macro até o mês corrente (`date_trunc('month', radar.data_referencia)`, que sem o parâmetro é `current_date`; nenhum ano fixo); mês sem valor numa coluna fica `NULL`, nunca zero; sem fatos macro, fica vazia. Arquivo: `20_gold/03_contexto_macro.sql` (`TRUNCATE` + `INSERT`); grava `gold / contexto_macro` em `ops.execucao_etapa`, com `linhas_inseridas` e `nulos` por coluna.

---

## 6. Ingestão e limite de volume da API do IBGE

### 6.1 O limite, medido em 2026-12-03
| Chamada | Valores | Resultado |
|---|---|---|
| 6579, todos os municípios, 1 período | ~5,6 mil | 200 em 0,3 s |
| 6579, todos os municípios, 5 períodos | ~28 mil | 200 em 2,5 s |
| 6579, todos os municípios, 10 períodos | ~56 mil | 200 em **19 s** |
| 6579, todos os municípios, 18 períodos | ~100 mil | **500** `Internal server error` |
| 6579, MG (853 municípios), 22 períodos | ~18,8 mil | 200 em 1,8 s |
| 5938, MG, 22 períodos | ~18,8 mil | 200 em **24 s** |

O teto fica entre ~56 mil e ~100 mil valores, e a API **não diz que estourou**: devolve um 500 genérico. Por isso o coletor trabalha bem abaixo do teto e trata o 500 como "partição grande demais". O 500 **não é repetido** (§6.3): para uma partição grande ele é determinístico, e cada nova tentativa custaria até ~20 s.

### 6.2 Estratégia de divisão (`src/ingestao/particionador.py`)
O particionador não guarda códigos do IBGE: quem chama (o coletor) lê agregado, variável, `escopo` (`municipal` ou `macro`) e `classificacao` de `silver.dim_indicador` e os passa a `planejar_particoes(..., escopo=..., classificacao=...)`; a `classificacao` (ex.: `315[7169]`) vai para a partição macro e `montar_url` só acrescenta `&classificacao=` quando a partição a traz. O `escopo` é obrigatório e é ele que distingue o IPCA (N1, sem UF) dos agregados municipais; escopo desconhecido levanta `ValueError`.

1. **Uma chamada por (agregado, variável, UF)** com `localidades=N6[N3[{uf_id}]]`.
2. **Agrupar períodos** de modo que `municípios_da_UF × nº_períodos ≤ IBGE_LIMITE_VALORES` (padrão **20.000**). Hoje todas as UFs cabem numa chamada com todos os anos (MG, a maior, dá 18,8 mil com 22 períodos). Com 23 períodos (o 6579 em 2027) MG ainda cabe: 853 × 23 = 19.619. Só com 24 períodos (20.472) passa de 20 mil e o particionador divide em dois grupos sozinho.
3. **IPCA (7060)** não é particionado por UF: é uma localidade (Brasil) × ~82 meses, então **uma chamada por variável** (63 e 2265) com todos os meses.
4. **Carga completa** = 1 (Localidades) + 27 × 3 tabelas municipais + 2 (IPCA) = **84 chamadas**, mais as **27** da malha (§2.4, `src/ingestao/malha.py`, que não passa pelo particionador: a resposta é pequena) = **111**.

### 6.3 Resiliência (`src/ingestao/http.py`)
- `requests.Session` com `urllib3.Retry`: 3 tentativas, backoff exponencial (`backoff_factor=1`; no urllib3 2.x a primeira repetição é imediata e as seguintes esperam 2 s e 4 s), só em `GET`, só para 429, 502, 503, 504 e os erros de CDN 520, 522 e 524 (a origem do IBGE não responde; visto em 17/12/2026, issue #180). Uma queda de minutos não cabe nas três tentativas: a partição falha, e a execução seguinte a busca de novo. O **500 não entra na lista e não é repetido**: ele vira `ErroColeta(status=500)` na hora e a bisseção abaixo cuida da partição.
- Cada chamada fica dentro de `try/except` (`requests.Timeout`, `requests.ConnectionError`, `requests.HTTPError`). O erro é registrado em `ops.execucao_etapa` com a URL e a mensagem, e nunca derruba o pipeline inteiro.
- Timeout de `HTTP_TIMEOUT` segundos (padrão **120**, porque o PIB de MG leva ~24 s).
- Pausa de `IBGE_PAUSA_SEGUNDOS` (padrão 0,5 s) entre chamadas; execução sequencial.
- **`ErroColeta` com status 500 ou timeout → bisseção** (feita por quem chama, o coletor do IBGE com o particionador): divide a lista de períodos ao meio e tenta cada metade. Se um único período ainda falhar, divide a UF por mesorregião (`N6[N7[{mesorregiao_id}]]`). Os IDs de mesorregião e a contagem de municípios por UF vêm da resposta mais recente em `bronze.ibge_localidades`, e não da silver, para a coleta não depender da transformação. Outros erros (4xx, 502/503/504/52x esgotados, conexão) não dividem: a partição falha direto.
- Partição que falha mesmo assim: `coletar_agregado` a devolve em `ResultadoColeta.falhas` (partição, URL, status e mensagem) e segue com as demais; o pipeline registra cada uma em `ops.execucao_etapa` e a execução termina como `parcial`.
- **Carga completa** (`coletar_agregado` sem `periodos`): antes dos dados, consulta `/metadados` e `/periodos`. `/metadados` só gera aviso (log e `ResultadoColeta.avisos`), sem interromper a carga, quando a variável some do agregado, quando a unidade difere de `dim_indicador.unidade` (comparação que ignora maiúsculas e minúsculas) ou quando o nome ou a unidade mudam em relação ao último payload na bronze. Campo vazio no payload de dados conta como não informado e não é comparado: a 7060 começa em 2020-01, o acumulado em 12 meses (2265) de 2020 vem `...` e, com o recorte começando nesses meses, a API devolve `unidade: ""` (issue #44).
- A URL dos agregados é montada à mão para manter os colchetes literais, como no §2.2. O `requests` só codifica o `|` do caminho como `%7C`, o que a API aceita. A URL gravada em `url` é a que foi de fato enviada.

### 6.4 Validação por partição
Checagem `particao_municipios_completos` (`silver_02_alertas.sql`, camada `bronze`, não bloqueante). Para cada (agregado municipal, UF), os municípios retornados nas respostas mais recentes da bronze (a mesma regra do §4 item 1, união de todas as partições do agregado; a UF vem dos 2 primeiros dígitos do código) devem ser exatamente os de `silver.dim_municipio` naquela UF. Divergência (município faltando ou sobrando) reprova a checagem; o `detalhe` lista até 5 códigos por (agregado, UF).

**Tolerância, derivada dos dados (sem código de município no SQL).** Um município ausente do agregado A é aceito quando não tem nenhum **valor não nulo** em `silver.fato_indicador_municipal` com `ano` até o último ano de A, ou seja, ainda não existia no período que A cobre. Linha com valor NULL não conta como dado: a 6579 devolve anos antigos com `...` para municípios que ainda não existiam (issue #98). Hoje isso vale só para 5101837 (Boa Esperança do Norte, MT), que tem valor só a partir de 2024 na 6579 (de 2001 a 2021 vem `...`) e falta na 4709 (Censo 2022) e na 5938 (PIB até 2023). Município que já tinha dado até aquele ano e não veio, ou UF inteira sem partição, é divergência. Agregado sem nenhum fato na silver não tolera nada. O `detalhe` informa quantas ausências foram toleradas. Sem agregado municipal em `dim_indicador` ou sem município em `dim_municipio`, a checagem falha (nada a validar não é prova de integridade).

---

## 7. Carga de dados novos (incremental e idempotente)

O desafio pede um workflow agendado que compare com o último período salvo, busque só o novo e atualize as três camadas. São dois workflows porque as fontes têm ritmos diferentes. O do IBGE é agendado para **toda segunda-feira**, como no exemplo do enunciado.

**O horário da agenda é aproximado (issue #140).** O GitHub atrasa o `schedule`, mais ainda no minuto 0 de cada hora. Nos 10 disparos de 07 a 16/12/2026, com os crons no minuto 0, o atraso foi de 8h46 a 21h36 (mediana de 15h45), e o IBGE rodou na terça. Por isso os crons saíram do minuto 0. O atraso não afeta o resultado: a coleta parte do último período salvo, e o alerta de frescor só dispara com mais de 7 dias.

| Fonte | Agenda (UTC) | O que busca |
|---|---|---|
| **BCB** | `23 12 * * 1-5` (dias úteis, 09:23 de Brasília) | Para cada série: de `max(data)` em `silver.fato_indicador_macro` **menos 10 dias** até hoje. A sobreposição cobre feriados e eventuais correções. Sem watermark, busca desde `data_inicio_carga` de `dim_indicador`, em janelas de 5 anos. |
| **IBGE** | `53 13 * * 1` (toda segunda, 10:53 de Brasília) | 1) Localidades completo (1 chamada; se nada mudou, o hash descarta). 2) Para cada agregado (6579, 4709, 5938, 7060), `GET /periodos` comparado com o último período já salvo na silver (`max(ano)` em `fato_indicador_municipal`; `max(data)` do IPCA em `fato_indicador_macro`): busca só os **períodos novos + o último período já carregado** (pega revisões do IBGE). Sem período novo, nenhuma chamada de dados é feita (nem `/metadados`). Sem watermark na silver, o indicador cai na carga completa. |
| **Malha** (parte do IBGE) | junto do workflow do IBGE | Depois dos agregados, `GET /api/v3/malhas/estados/{uf_id}` (§2.4) uma vez por UF da Localidades mais recente na bronze. Com `--full`: as 27 UFs (o hash descarta as iguais). Sem `--full`: **só as UFs que ainda não têm nenhuma malha** em `bronze.ibge_malhas`. Ou seja, a malha é carregada na primeira execução e depois só no `--full`; uma UF que falhou é tentada de novo na execução seguinte. Etapa `bronze / ibge_malhas`; UF com erro vira etapa `falha` com a URL e a execução fica `parcial`. |
| **Manual** | `workflow_dispatch` | Parâmetros `fonte` (`bcb`/`ibge`/`todas`), `full` e `sem_coleta` (true/false; com `sem_coleta`, os outros dois são ignorados). Existe **nos dois arquivos**, com o mesmo contrato: `gh workflow run ibge.yml -f full=false` roda o IBGE incremental sem precisar passar `fonte`, cujo padrão é a fonte do próprio workflow. Na execução agendada não há inputs, então vale a fonte do arquivo e `full=false`. O gatilho gravado é `manual` (`GITHUB_EVENT_NAME=workflow_dispatch`). |

Em qualquer execução com dado novo, o pipeline segue bronze → silver → gold (§1.2). Sem dado novo, a gold é reconstruída do mesmo jeito (é barata) e a execução fica registrada em `ops.execucao` com 0 linhas novas, o que serve de prova de que o agendamento está vivo.

Garantias:
- **Bronze:** `ON CONFLICT DO NOTHING` pelo hash. Reexecutar no mesmo dia não duplica nada.
- **Silver:** upsert com `IS DISTINCT FROM`. Valor igual não é reescrito.
- **Gold:** sempre reconstruída inteira após qualquer carga (são ~5,6 mil municípios e algumas centenas de meses, leva segundos), dentro de uma transação.
- **`--full`:** ignora watermarks e busca tudo de novo nas APIs. Serve para pegar uma revisão antiga da fonte ou refazer a bronze. **Não é preciso depois de mudar uma regra de limpeza:** a silver relê toda a bronze a cada execução.
- **`--sem-coleta` (issue #142):** refaz silver e gold a partir da bronze, sem chamar o IBGE nem o BCB, com as mesmas checagens, o mesmo `ROLLBACK` e o mesmo registro em `ops`. É o caminho depois de mudar uma regra ou de um problema nas camadas de cima (Contexto, Etapa 3). Não combina com `--fonte` nem `--full`; o `escopo` gravado é `todas`. Como não traz dado novo, fica fora do banner de frescor (§11). O resumo por IA roda como sempre: só chama o Groq se a entrada mudou.
- **`modo`:** `ops.execucao.modo` guarda `incremental` (padrão), `full` ou `sem_coleta`. Série ou agregado sem watermark (silver vazia) cai na carga completa daquele indicador.
- **Concorrência:** os dois workflows usam o mesmo `concurrency: group: pipeline` do GitHub Actions, então nunca rodam ao mesmo tempo.

---

## 8. Aplicação (Streamlit)

App multipágina em `src/app/`. Lê **só a gold** (e `ops` na página de Status), com `psycopg` e `st.cache_data(ttl=3600)`. Publicado no Streamlit Community Cloud (§9.5).

Teste dos 30 segundos (Contexto, Etapa 7): o diretor de expansão abre o link e a página inicial já mostra, sem clicar em nada, o veredito do momento, as 5 cidades prioritárias com a nota final e uma frase do porquê de cada uma (o critério com maior contribuição).

| Página | Arquivo | Responde | Conteúdo |
|---|---|---|---|
| Início | `main.py` | C2, C3, R15 | Veredito do termômetro, resumo por IA do recorte (com selo "Gerado por IA" e data), top 5 do recorte padrão com nota final e principal motivo, frescor dos dados |
| Ranking | `paginas/1_Ranking.py` | C1, C2, R13 | Tabela top 10 com nota de cada critério e nota final, barras empilhadas das 4 contribuições, destaque do top 5, **mapa dos municípios coloridos pela nota**, lista "sem dados suficientes", **"Como o ranking é calculado"** |
| Mercado da UF | `paginas/2_Mercado_da_UF.py` | M1–M4 | Top 10 populosos, top crescimento, top PIB pc, cidades médias acima da média da UF |
| Municípios | `paginas/3_Municipios.py` | Etapa 7 | Tabela pesquisável de `gold.indicadores_municipio` (população, PIB, PIB per capita, crescimento, cada um com o ano) e cartão do município selecionado |
| Brasil por região | `paginas/4_Brasil_por_Regiao.py` | M5 | Barras por região com contagem e % de municípios de PIB pc alto |
| Termômetro | `paginas/5_Termometro.py` | E1–E3, C3 | Veredito, 3 cartões de sinal (valor atual, base, regra) e gráficos mensais de Selic, dólar e IPCA a partir de `gold.contexto_macro` |
| Status do pipeline | `paginas/6_Status.py` | R9 | Últimas execuções, linhas por camada, nulos, checagens, tamanho do banco |

Comportamentos:
- **Filtros globais:** região (padrão "Todas"), UF (padrão MG, ou "Todas"; a lista mostra só as UFs da região escolhida) e faixa de população (padrão 100–500 mil). Com a faixa padrão a tela lê `gold.ranking_expansao` filtrando `recorte_tipo`/`recorte`. Com outra faixa, chama `gold.fn_ranking(p_uf, p_regiao, p_pop_min, p_pop_max)`. Com pesos personalizados (página Ranking), chama sempre `gold.fn_ranking(..., p_pesos)`, também na faixa padrão, pois a tabela materializada só vale para os pesos da tabela.
- **"Como o ranking é calculado":** bloco em linguagem simples, montado a partir de `gold.pesos_ranking` (nunca com pesos fixos no código): (1) quem entra (faixa de população e dados completos); (2) os 4 critérios e o peso de cada um; (3) cada critério vira uma nota de 0 a 100 pela posição do município entre os elegíveis (percentil); (4) nota final = soma das notas × pesos; (5) limitações (sem dado de concorrência, PIB com ~2 anos de atraso).
- **Fonte e ano** abaixo de cada indicador (colunas `fonte_*`, `ano_*`), conforme R7.
- **Frescor:** banner em todas as páginas com a data da última execução `sucesso`. Se tiver mais de 7 dias, alerta amarelo; se a última execução foi `falha`, aviso com a data dos dados exibidos.
- **Filtro vazio:** mensagem "Nenhum município nesta faixa" e sugestão de ampliar a faixa.
- **Formatação:** números no padrão brasileiro (`1.234,5`), percentuais com 1 casa.
- **Tabelas (issue #80):** coluna numérica vai ao `st.dataframe` como **número**, para o clique no cabeçalho ordenar pelo valor, e o texto pt-BR é só exibição. `formatacao.estilizar_tabela(tabela, {coluna: formatador})` converte as colunas em `float` e aplica o formatador com `Styler.format`; `componentes.renderizar_tabela` chama o `st.dataframe` com `placeholder="—"`, porque a grade ignora o texto do `Styler` em célula vazia e escreveria "None". O `placeholder` exige Streamlit 1.52 ou mais novo (`requirements.txt`). Não se usa `st.column_config.NumberColumn(format=...)`: `"localized"` segue o idioma do navegador, o printf não tem separador de milhar, e qualquer `format` faz o Streamlit ignorar o `Styler`. Ausente é `NaN` no dado e `—` na tela, nunca zero; limitação do Streamlit: ao ordenar, a célula vazia entra como se valesse 0, o que aparece nas colunas com negativos (crescimento, dinamismo).
- Gráficos com `plotly`.
- **Menu lateral (issue #103):** `main.py` roda em todas as páginas e monta o menu com `st.navigation`. Os títulos, ícones e URLs das páginas saem só da tupla `PAGINAS`, usada também nos links da Início. As URLs (`/Ranking`, `/Mercado_da_UF`, `/Municipios`, `/Brasil_por_Regiao`, `/Termometro`, `/Status`) já foram compartilhadas e não mudam (`url_path`). Os arquivos ficam em `src/app/paginas/`, e **não** em `pages/`: com essa pasta, o Streamlit monta o menu automático ("main" e nomes sem acento) sempre que o primeiro acesso ao processo é um link direto, porque aí o `main.py` não roda.

**Página Status (issue #31).** Não usa os filtros globais (só o banner de frescor). Mostra a data da última execução `sucesso`, o tamanho do banco (`pg_database_size`) contra o limite de 500 MB do Supabase free (aviso a partir de 80%), as últimas 20 execuções (início, duração, gatilho, escopo, modo e status colorido; `rodando` que morreu no meio aparece como "Possivelmente travada", §11) e, para a execução escolhida (padrão: a mais recente), o que falhou (erro da execução, partições com erro e checagens reprovadas, bloqueantes em vermelho), as etapas por camada e tabela (linhas inseridas, atualizadas, descartadas, nulos por indicador) e todas as checagens gravadas em `ops.checagem_qualidade`, reprovadas e bloqueantes primeiro, sem lista fixa de nomes. Execução `parcial` ou travada ganha um aviso próprio. Lê só `ops` via `dados.py`; nunca bronze/silver.

**Base comum das páginas (issue #24).**
- **`src/app/dados.py`** é o único lugar com SQL no app. Toda consulta é parametrizada (`%(nome)s`, nunca f-string), lê só `gold` e `ops` e tem `st.cache_data(ttl=3600)`. A conexão vem de `config.ler_db_url_app()`, com transações `READ ONLY` e `numeric` lido como `float`. As conexões são reusadas (issue #150): `abrir_pool()` guarda em `st.cache_resource` um pool do `psycopg-pool` com até 4 conexões, para não pagar o handshake TLS com o pooler do Supabase a cada consulta. Ele nasce vazio, fecha a conexão parada há 5 minutos e testa a conexão antes de usá-la: a que caiu é trocada por uma nova, sem erro na tela. Funções: `ler_ranking(recorte_tipo, recorte)`, `ler_resumo_ia(recorte_tipo, recorte)` (a linha de `gold.resumo_ia` como dict, ou `None`; sempre no fim do módulo), `calcular_ranking(uf, regiao, pop_min, pop_max)`, `ler_sem_dados(...)`, `ler_indicadores(...)`, `ler_recortes()`, `ler_faixa_padrao()`, `ler_pesos()`, `ler_posicoes_municipio(id)`, `ler_regiao_pib_alto()`, `ler_corte_pib_pc_alto()`, `ler_contexto_macro(meses)`, `ler_termometro()`, `ler_fontes_macro()` (`{indicador: rotulo}` de `gold.vw_fonte_indicador_macro`, para a legenda de fonte do Termômetro), `ler_frescor()`, `ler_execucoes(limite)`, `ler_etapas(id)`, `ler_checagens(id)` e `ler_tamanho_banco()` e `ler_malha(uf, regiao)` (geometrias de `gold.malha_municipio`, §3.4, já na convenção do d3; filtros por UF e região, `None` = sem filtro).
- **Faixa padrão** = `gold.faixa_ranking` (§3.4), a mesma de `gold.fn_ranking`, sem repetir os números no Python. `calcular_ranking` lê `gold.ranking_expansao` quando a faixa é a padrão e chama `gold.fn_ranking` nos demais casos; os dois caminhos devolvem as mesmas colunas (o ranking mais população, PIB per capita, crescimento e dinamismo, cada um com ano e fonte).
- **Listas dos filtros** vêm de `gold.indicadores_municipio` (`ler_recortes`), porque o app não lê `silver.dim_*`: regiões na ordem do IBGE (1º dígito do código do município), UFs em ordem alfabética.
- **"Sem dados suficientes"** (`ler_sem_dados`): municípios do recorte com `dados_suficientes` falso ou nulo e população na faixa. Quem não tem população entra sempre, porque sem o número não dá para dizer que está fora da faixa.
- **Lógica fora das páginas (issue #145).** O nome de uma página começa com dígito, então ela não pode ser importada, e executá-la para testar uma função desenha a tela. Por isso as funções puras ficam em módulos de `src/app/`, e as páginas só montam a tela: `formatacao.py` (formatadores pt-BR, legenda de fonte, `estilizar_tabela`), `graficos.py`, `ranking.py` (tabela e barras), `exportacao.py` (CSV), `mapa.py`, `pesos.py` (estado e contas dos sliders), `municipios.py` (busca, tabela e gráficos da ficha) e `termometro.py` (gráficos mensais). Toda figura é desenhada por `graficos.renderizar(figura)`, o único lugar que chama `st.plotly_chart` e que define o separador pt-BR (`,.`).
- **`src/app/componentes.py`**: `iniciar_pagina()` desenha os filtros na sidebar e o banner e devolve `Filtros(regiao, uf, pop_min, pop_max, faixa_padrao)`; sem banco, mostra um erro genérico e para a página (o detalhe vai só para o log). Os filtros ficam em chaves próprias de `st.session_state` (`filtro_regiao`, `filtro_uf`, `filtro_pop_min`, `filtro_pop_max`), copiadas dos widgets por `on_change`, porque o Streamlit apaga o estado de widget ao trocar de página. Região inexistente ou UF fora da região voltam para "Todas"; mínimo maior que o máximo é invertido; a população é digitada em mil habitantes.
- **Banner de frescor** (`avaliar_frescor`): base `max(finalizado_em)` das execuções `sucesso`. Em dia → legenda discreta com data e hora de Brasília; mais de 7 dias → alerta amarelo; última execução terminada (ignora `rodando`, mas a travada conta como `falha`, §11) com `falha` → aviso com a data da falha e a dos dados exibidos; nenhum `sucesso` → alerta. `parcial` não gera aviso próprio.
- **Textos num lugar só:** os dos critérios ficam em `src/criterios.py` (issue #144), que o app e o resumo por IA importam e que por isso não importa `streamlit` nem `pandas`: `CRITERIOS` (nome, indicador, indicador curto e descrição dos 4 critérios, com as colunas de nota e contribuição; sem peso) e `identificar_criterio_principal(linha)`, a regra do "principal motivo" (maior contribuição; empate fica com o primeiro na ordem dos critérios). O indicador curto (issue #83) diz em poucas palavras qual indicador puxou a nota (`PIB per capita`, `número de habitantes`, `ritmo anual desde o último Censo`, `crescimento real do PIB per capita`); `rotular_motivo(chave)` → `Poder de compra (PIB per capita)` é o texto do "principal motivo" do Ranking. Os do termômetro ficam em `componentes.py`: `TITULOS_SINAL`, `ROTULOS_SINAL` e `CORES_VEREDITO`. Formatadores, em `src/app/formatacao.py`: `formatar_numero` (`1.234,5`), `formatar_percentual` (1 casa), `formatar_peso`, `formatar_moeda`, `formatar_data`, `formatar_data_hora`; ausente vira `—`, nunca zero. Legenda `legenda_fonte(fonte, ano)` → `Fonte: <fonte> · ano <ano>`.
- **Página Início (`main.py`, issue #25):** de cima para baixo, sem clique: título, veredito do termômetro (`:cor[veredito]`, cor de `CORES_VEREDITO`) com a contagem de sinais favoráveis/desfavoráveis e os 3 sinais resumidos; "Cidades para priorizar" com o top 5 do filtro atual (padrão MG, 100 a 500 mil; o título mostra UF, região ou Brasil), cada cidade com posição, nome, população, nota final e o principal motivo (`Destaque: <nome do critério> (<indicador curto>, nota N de 100)`, ex.: `Destaque: poder de compra (PIB per capita, nota 87 de 100)`, do critério de maior contribuição via `identificar_criterio_principal`); linha dos pesos lida de `gold.pesos_ranking`; **resumo por IA (issue #40, R15)** num quadro logo acima dos cartões, com o texto de `dados.ler_resumo_ia(recorte_tipo, recorte)` (`filtros.recorte`), o selo "Gerado por IA" (inalterado na troca de provedor da issue #97: o selo não cita o modelo) e a data de geração (horário de Brasília). **Só na faixa padrão** (o resumo é calculado para ela): com outra faixa não aparece, nem há consulta. Também **não aparece** (sem aviso: é complemento) quando não há resumo no recorte, quando a tabela ainda não existe no banco ou quando as cinco cidades que o resumo recebeu (`entrada.ranking[].nome`) não são as do top 5 atual, caso de uma gold nova cuja IA falhou, para nunca mostrar um texto sobre um ranking antigo. O `$` do texto é escapado para o Markdown não abri-lo como fórmula; links para as demais páginas (`st.page_link`, ou texto com o nome do menu se a página ainda não existe). Filtro sem município mostra a mensagem de filtro vazio; sem veredito na gold, um aviso informativo; ausente aparece como `—`.
- **Mercado da UF** (`paginas/2_Mercado_da_UF.py`, M1–M4): uma leitura só, `ler_indicadores(uf, regiao)` sem faixa, e quatro blocos com título em forma de pergunta (barras horizontais plotly com valores em pt-BR, tabela recolhida e legenda "Fonte · ano" sob cada um). M1, M2 e M3 valem para todos os municípios do recorte (sem o filtro de faixa; nulos ficam de fora, nunca viram zero) e mostram os 10 maiores por `populacao`, `cagr_pop_pct` (com `janela_pop`) e `pib_per_capita` (com `ano_pib`). M4 usa a faixa de população do filtro (padrão 100–500 mil), `acima_media_uf` verdadeiro, ordenado por `pib_per_capita` (top 10; a legenda diz quantas atendem) e traça `pib_pc_uf` como linha de referência. **UF = "Todas":** o recorte passa a ser a região escolhida ou, sem região, o Brasil; os títulos mudam ("na região Sudeste", "no Brasil"), os municípios levam a sigla da UF no rótulo e, como `pib_pc_uf` é a média da UF de cada município, a linha de referência some (a coluna "Média da UF" continua na tabela). Recorte sem município: mensagem de filtro vazio; bloco sem dado: aviso no próprio bloco.
- **Brasil por região (issue #29):** visão nacional, os filtros da sidebar não se aplicam. Um `st.radio` alterna a medida e a ordenação entre "% dos municípios" (padrão) e "Quantidade de municípios"; a frase-resposta (`st.subheader`) segue a região do topo da ordenação escolhida; barras horizontais plotly (região no topo destacada, rótulo `% (n de total)`); tabela com os mesmos números; nota do corte ("PIB per capita alto = a partir do percentil 75 nacional (R$ N em ano)", de `ler_corte_pib_pc_alto`); legenda "Fonte · ano" do PIB. Região sem município com PIB per capita mostra `—` e vai para o fim. Sem linhas na view, a página mostra um aviso próprio (não a mensagem de filtro vazio, que fala de faixa de população).
- **Imports:** `streamlit run src/app/main.py` só põe `src/app/` no `sys.path`; por isso `main.py` e cada página começam com `import raiz` e depois `from src.app import componentes, dados`. O `ruff.toml` garante essa ordem (§9.3).

**Página Ranking (issue #26, `paginas/1_Ranking.py`).**
- Dados: `dados.calcular_ranking(uf, regiao, pop_min, pop_max, pesos=None)` (`pesos` = `{criterio: peso 0–1}`; vai como parâmetro JSON `%(pesos)s::jsonb`, nunca no texto do SQL; o cache usa o conteúdo do dict), `dados.ler_sem_dados(...)` e `dados.ler_pesos()`; nenhum SQL, peso ou fórmula na página.
- Tabela top 10 (colunas: posição, município, UF, principal motivo (`rotular_motivo`: critério e indicador curto, ex.: `Poder de compra (PIB per capita)`), nota de cada critério, nota final; números pt-BR com 1 casa, ordenáveis pelo valor, inclusive a posição). Top 5 destacado com fundo e com "★" na posição, para não depender só de cor.
- Barras horizontais empilhadas (plotly) das 4 contribuições (`contrib_*`) com a nota final escrita no fim de cada barra; a soma dos segmentos é a nota final (§5.4). Uma cor fixa por critério.
- "Fonte · ano" dos indicadores (`legenda_fonte`) logo abaixo do gráfico, com as janelas de crescimento (`janela_pop`, `janela_pib`).
- **Exportar CSV (issue #37, R12):** `st.download_button` logo abaixo da "Fonte · ano" (`renderizar_exportacao`), só quando há elegíveis. `montar_csv(ranking)` usa o mesmo DataFrame da tabela (`dados.calcular_ranking`), já com os pesos em uso (padrão ou personalizados, #36) e leva o **ranking completo do filtro**, não só o top 10 da tela (R12: "exportar o ranking filtrado"), na ordem da posição. As colunas iniciais são idênticas às da tela (mesmos cabeçalhos e ordem; notas com 1 casa), exceto `Posição`, que no CSV é número puro (sem "º" nem "★"). Depois vêm as colunas de complemento (R7): população, ano e fonte; PIB per capita (R$), ano e fonte; crescimento populacional (% ao ano) e período; crescimento real do PIB per capita (% ao ano) e período; e `Top 5` (Sim/Não, no lugar da estrela). Formato para Excel pt-BR: UTF-8 com BOM, separador `;`, decimal `,`, sem separador de milhar, sem índice, linhas terminadas em CRLF; ausente vira célula vazia, nunca zero. Nome do arquivo: `ranking_<UF | sigla da região | BR>_<min>-<max>mil_<AAAA-MM-DD>.csv` (ex.: `ranking_MG_100-500mil_2026-12-03.csv`); a data é a de hoje em Brasília (injetável nos testes), pois o CSV reflete a leitura de agora.
- "Sem dados suficientes": tabela município, UF, população (`—` se ausente) e `motivo_exclusao`; sem nota. Filtro sem elegíveis: `renderizar_filtro_vazio()`, e a lista de excluídos e o bloco explicativo continuam na tela.
- "Como o ranking é calculado": os 5 itens acima, com a faixa de população do filtro e os pesos lidos de `gold.pesos_ranking` (formatados por `formatar_peso`); sem pesos no banco, aviso em vez de texto. Limitações: sem concorrência, PIB com ~2 anos de atraso, PIB per capita ≠ renda.
- **Ajuste de pesos (R11, issue #36):** `renderizar_ajuste_pesos(pesos)`, num `st.expander` "Ajustar pesos" antes da tabela, com 4 sliders em % (0 a 100, passo 1), um por critério, iniciados com os pesos de `dados.ler_pesos()` (nada fixo no código). Os pesos precisam somar 100%: soma diferente é **bloqueada** (não normaliza), com mensagem "os pesos somam X%, e precisam somar 100%", e o ranking segue com os últimos pesos que somavam 100%. Com soma 100% o ranking recalcula na hora (`calcular_ranking(..., pesos)` → `gold.fn_ranking(p_pesos)`), e a tabela, o gráfico, o "principal motivo" e o bloco "Como o ranking é calculado" refletem os pesos em uso. Quando diferem do padrão, aparece o aviso "Pesos personalizados" com os pesos padrão; o botão "Voltar ao padrão" restaura os valores de `gold.pesos_ranking`. Estado em duas chaves persistentes de `st.session_state` (`ranking_pesos_rascunho_pct`, o que os sliders mostram, e `ranking_pesos_validos_pct`, os últimos válidos), que sobrevivem à troca de página como os filtros. Pesos iguais ao padrão contam como padrão (lê a tabela materializada, sem aviso).
- Cada bloco é uma função `renderizar_*` chamada no fim do arquivo; todos leem o mesmo DataFrame do ranking.
- **Mapa (issue #38, R13).** `renderizar_mapa(ranking, filtros)`, depois das fontes e só quando há ranking. Choropleth plotly (`go.Choropleth` com o GeoJSON montado a partir de `dados.ler_malha(uf, regiao)`), **sem mapa base visível** (`geo.visible = false`, sem tiles) e com `fitbounds="locations"`. Mesmo assim, o Plotly baixa o contorno do mundo (`https://cdn.plot.ly/un/world_110m.json`) no navegador; o download foi conferido no app publicado em 2026-12-09. Na leitura, `dados.ler_malha` passa cada geometria por `mapa.orientar_geometria_d3` (issue #105), dentro do cache: uma vez por recorte, e não a cada movimento de um slider (issue #148). O motivo da inversão: o IBGE entrega GeoJSON RFC 7946, com anel externo anti-horário, e o d3-geo do Plotly quer o externo **horário** e os buracos anti-horários. Sem a inversão, cada município vira "o globo menos o município" e pinta o quadro inteiro. A gold guarda a geometria como veio do IBGE. A cor é a nota final (`score`, escala fixa 0 a 100) **do mesmo DataFrame de ranking da tela**, então o mapa segue o filtro de região/UF/faixa e qualquer peso aplicado a esse DataFrame. Município do recorte que tem polígono mas não está no ranking (população fora da faixa ou dados insuficientes) fica **cinza**; o hover mostra nome, UF, posição (`3º`) e nota em pt-BR (`78,3`), ou "Fora do ranking". Cada polígono vai ao navegador uma vez só (uma camada para quem tem nota, outra para o cinza). **Brasil inteiro** (região e UF em "Todas") **não é desenhado**: são 5,6 mil polígonos (~3,6 MB) e a página ficaria lenta, então um aviso pede para escolher região ou UF; uma região (até 1.794 municípios no Nordeste) é desenhada. Malha vazia (ainda não carregada): aviso, e o resto da página segue. Fonte abaixo do mapa: "IBGE, API de Malhas v3 (geometria simplificada)".

**Página Municípios (issue #28).** Lê `ler_indicadores(uf, regiao)` (sem faixa no SQL) e aplica a faixa de população em pandas: município **sem população** continua na tabela, com `—` e `motivo_exclusao`, porque esconder quem não tem dado esconderia justamente o caso que a página precisa explicar. A busca por nome ignora acento e caixa (`unicodedata`) e **também a faixa de população** (issue #153): quem digita um nome quer aquela cidade, então a busca vale para todo o recorte de região e UF, e a legenda diz quantos resultados estão fora da faixa. Sem texto na busca, a faixa vale. A tabela mostra população, PIB, PIB per capita, crescimento e dinamismo com o ano de cada um; o cartão do município escolhido mostra os mesmos valores com fonte e ano (R7) e a posição na UF, na região e no Brasil (`ler_posicoes_municipio`, ranking da faixa padrão). Sem posição: "Fora do ranking" com o `motivo_exclusao`, ou, se os dados estão completos, a explicação de que a população está fora da faixa padrão. **Ficha do município (issue #39, R14).** Abaixo da situação no ranking, o cartão mostra: (1) tabela de percentis `pctl_*` dos 4 critérios na UF, na região e no Brasil (`ler_percentis_municipio`, ranking da faixa padrão; `—` onde ausente, "Sem percentis" fora do ranking); (2) gráficos plotly de população (marcadores por origem: estimativa, Censo, interpolada) e de PIB per capita do município contra a média da UF ao longo dos anos (`ler_serie_municipio`, de `gold.serie_municipio`), com linha tracejada na quebra de base metodológica (ADR-4) e legenda de fonte e ano (R7); (3) comparação com a média da UF: PIB per capita do município vs `pib_pc_uf` e diferença em %. Município sem série: mensagem "Sem série histórica", sem quebrar a página.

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
| Resumo por IA (P1) | API do Groq (compatível com OpenAI, `POST /openai/v1/chat/completions`) por `requests` (via `src/ingestao/http.py`, sem o SDK `groq`/`openai`: eles usam `httpx` e escapariam do `responses` dos testes e da regra 6). Trocado da Anthropic para o Groq na issue #97, pelo plano gratuito |
| Agendamento | GitHub Actions (cron) |
| Testes | `pytest` |
| Config | `python-dotenv` |
| Dependências | Dois arquivos instaláveis (issue #81), com **toda** versão fixa, direta ou transitiva (issue #139): `requirements-pipeline.txt` tem só o que o pipeline usa (`requests`, `psycopg[binary]`, `python-dotenv`) e é o que os workflows instalam (§9.4); `requirements.txt` soma o app (`streamlit`, `pandas`, `plotly`, `psycopg-pool`), os testes (`pytest`, `responses`) e o lint (`ruff`), e é o que o Streamlit Community Cloud instala (§9.5). Os dois são gerados, não editados à mão: as dependências diretas ficam nos `.in` de mesmo nome, e o `requirements.in` parte do `requirements-pipeline.txt`, para as versões baterem. Para recompilar, nesta ordem: `uv pip compile --universal --python-version 3.12 requirements-pipeline.in -o requirements-pipeline.txt` e o mesmo com `requirements.in -o requirements.txt` (`--upgrade` sobe as versões). O Dependabot (`.github/dependabot.yml`) abre PRs semanais para as bibliotecas e para as actions, e o `ci.yml` valida cada um; o `ruff` fica fora, porque a versão também está no `ruff.toml`. Biblioteca nova usada fora de `src/app/` vai no `requirements-pipeline.in`; o pipeline não pode importar `streamlit`, `pandas` nem `plotly`. O `playwright` fica fora dos dois: só o `conferir_app.yml` o instala, com a versão fixa no próprio workflow (§9.4) |
| Gestão de tarefas | GitHub Issues no repositório do projeto; commits citam a issue (`Refs #N` / `Closes #N`) |

### 9.2 Estrutura do repositório
```
radar-expansao/
├── .github/dependabot.yml      # PRs semanais de versão das bibliotecas e das actions (§9.1)
├── .github/workflows/
│   ├── avisos.yml              # issue automática de falha, execução parcial ou inatividade (§9.4)
│   ├── bcb.yml                 # cron dias úteis
│   ├── ci.yml                  # lint e testes em todo PR e push na main, sem secrets (§9.4)
│   ├── conferir_app.yml        # abre as 7 páginas do app publicado depois do deploy e toda semana (§9.4)
│   ├── ibge.yml                # cron semanal (segunda-feira)
│   └── pipeline.yml            # passos do bcb.yml e do ibge.yml (workflow_call, §9.4)
├── src/
│   ├── pipeline.py             # CLI: python -m src.pipeline --fonte bcb|ibge|todas [--full] ou --sem-coleta
│   ├── config.py               # lê .env
│   ├── criterios.py            # os 4 critérios e a regra do "principal motivo", para o app e o pipeline (§8)
│   ├── conferir_app.py         # CLI: confere as páginas do app publicado num navegador headless (§9.4)
│   ├── resumo_ia.py            # resumo por IA: entrada da gold, hash, chamada à API, validação de números (§11.1)
│   ├── db.py                   # conexão e helpers de ops.execucao
│   ├── ingestao/
│   │   ├── http.py             # sessões, retry, timeout: GET (obter_json) e POST (postar_json, APIs de IA)
│   │   ├── particionador.py    # divisão UF × períodos e bisseção
│   │   ├── ibge.py             # Localidades + Agregados → bronze
│   │   ├── malha.py            # Malhas v3 (GeoJSON por UF) → bronze.ibge_malhas
│   │   └── bcb.py              # SGS → bronze
│   ├── transformacao/
│   │   ├── runner.py           # executa os .sql em ordem
│   │   ├── analise/            # SQL de análise, NÃO executado pelo runner (calibracao_termometro.sql, #23)
│   │   └── sql/
│   │       ├── 00_ddl/         # schemas, tabelas, seeds, função fn_ranking, role radar_app
│   │       ├── 10_silver/
│   │       ├── 20_gold/
│   │       └── 90_qualidade/
│   └── app/
│       ├── main.py             # arquivo principal no Streamlit Community Cloud
│       ├── raiz.py             # põe a raiz do repositório no sys.path (import raiz no topo de cada página)
│       ├── recarga.py          # descarta os módulos antigos de src/ depois de um deploy (§9.5)
│       ├── dados.py            # todas as consultas ao gold/ops, parametrizadas e com cache
│       ├── componentes.py      # filtros globais, banner de frescor, textos do termômetro
│       ├── formatacao.py       # formatadores pt-BR e tabelas
│       ├── graficos.py         # desenha toda figura plotly, com o separador pt-BR
│       ├── ranking.py, exportacao.py, mapa.py, pesos.py   # montagem da página Ranking (§8)
│       ├── municipios.py, termometro.py                   # montagem das páginas Municípios e Termômetro
│       └── paginas/            # 1_Ranking … 6_Status (§8)
├── tests/
│   ├── fixtures/               # respostas reais das APIs (JSON)
│   ├── apoio.py                # helpers compartilhados (gravar bronze/silver, dados sintéticos)
│   ├── conftest.py             # fixtures: banco, conn_teste, cenários de silver
│   └── test_*.py               # nenhum importa de outro test_*.py
├── prompts/
│   └── resumo_ranking.md       # prompt do resumo por IA, com `versao: N` no cabeçalho (§11.1)
├── compose.yaml                # Postgres local descartável para os testes (TEST_DB_URL)
├── pytest.ini                  # pythonpath = . e testpaths = tests
├── ruff.toml                   # lint: versão fixa do ruff, py312, linha de 120, `import raiz` primeiro
├── requirements.in             # dependências diretas do app, dos testes e do lint (§9.1)
├── requirements.txt            # gerado: tudo, com versões fixas; é o que o Streamlit Cloud instala
├── requirements-pipeline.in    # dependências diretas do pipeline
├── requirements-pipeline.txt   # gerado: só o pipeline; é o que o pipeline.yml instala
└── .env.example
```

### 9.3 Como rodar localmente
```bash
# 1. Ambiente
python -m venv .venv
.venv\Scripts\activate            # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt   # tudo: pipeline, app e testes (só o pipeline: requirements-pipeline.txt)

# 2. Configuração
cp .env.example .env              # preencher SUPABASE_DB_URL (string do pooler, modo session)

# 3. Criar schemas, tabelas, seeds e função
python -m src.transformacao.runner --ddl

# 4. Primeira carga completa (~111 chamadas ao IBGE, sendo 27 da malha, + 4 ao BCB: 2 séries × 2 janelas de 5 anos desde 2019)
python -m src.pipeline --fonte todas --full

# 5. Dashboard
streamlit run src/app/main.py

# 6. Testes (o banco de teste é um Postgres local em Docker; TEST_DB_URL já vem no .env.example)
docker compose up -d --wait
pytest -rs                        # sem TEST_DB_URL ou sem o banco, os testes de integração viram skip
docker compose down               # apaga o banco de teste

# 7. Lint (ruff.toml; tem de sair com 0 erros)
python -m ruff check src tests
```

**Lint (issue #79).** O `ruff.toml` fixa a versão do ruff (`required-version`, a mesma do `requirements.txt`) e usa as regras padrão dela, então todo mundo roda o mesmo conjunto. Também define `target-version = "py312"`, `line-length = 120` e uma seção própria do isort para o `import raiz` (§8, "Imports"), que fica antes da biblioteca padrão em `main.py` e nas páginas. Exceções: `DTZ007` nos testes, porque as datas das fixtures são datas, e não instantes; e `noqa` com o motivo na linha, nos dois `except Exception` que não podem derrubar o pipeline nem o app (`src/config.py`, `src/resumo_ia.py`).

### 9.4 Agendamento no GitHub Actions
1. Subir o repositório para o GitHub.
2. Em *Settings → Secrets and variables → Actions*, criar `SUPABASE_DB_URL` e, para o resumo por IA (opcional, §11.1), `GROQ_API_KEY`. Sem o secret o pipeline roda normalmente e pula o resumo.
3. Os workflows `bcb.yml` e `ibge.yml` têm a agenda, os inputs, o `concurrency`, o `timeout` e o nome que o `avisos.yml` observa. Os passos ficam num lugar só, o `pipeline.yml` (`on: workflow_call`, issue #151), que os dois chamam com `fonte`, `full`, `sem_coleta`, `timeout` e os dois secrets. Ele faz checkout, instalam só as dependências do pipeline (`requirements-pipeline.txt`, Python 3.12, cache de pip com `cache-dependency-path` nesse arquivo) e roda `python -m src.pipeline --fonte <fonte> [--full]`. Detalhes comuns:
   - `permissions: contents: read`; actions fixadas pelo SHA do commit, com a versão em comentário (`# v7.0.1`), em versões que rodam no Node 24 (issue #121). O job tem a `SUPABASE_DB_URL`, e uma tag pode ser movida para outro código; o SHA, não. Para atualizar: `gh api repos/actions/<action>/commits/<tag> --jq .sha`.
   - `concurrency: { group: pipeline, cancel-in-progress: false }` nos dois: o segundo espera o primeiro terminar.
   - `timeout-minutes`: 20 no `bcb.yml` e 40 no `ibge.yml` (a carga completa do IBGE faz ~111 chamadas, §6.2).
   - `SUPABASE_DB_URL` e `GROQ_API_KEY` vêm de `secrets` e entram só como variáveis de ambiente do job (secret inexistente vira string vazia, que o `config.py` trata como ausente). Os inputs do `workflow_dispatch` também passam por `env` (`FONTE`, `FULL`, `SEM_COLETA`), nunca interpolados no script. O pipeline não loga a connection string (só `host:porta/banco`, em DEBUG).
   - O passo falha quando o pipeline sai com código 1 (status `falha`). `sucesso` e `parcial` saem com 0 (§11).
   - O passo "Rodar o pipeline" tem `id: pipeline`, e o pipeline grava `status=<sucesso|parcial>` em `$GITHUB_OUTPUT` (`pipeline.registrar_status_no_actions`). Com `parcial`, roda o passo **"Marcar execução parcial"**, que deixa uma anotação `::warning` na execução e é o que o `avisos.yml` procura (item 5). O nome é o contrato entre os arquivos: um teste (`test_aviso_de_parcial_casa_com_o_passo_dos_workflows`) confere que os dois dizem o mesmo.
4. A conexão usa o **pooler Supavisor em modo session (porta 5432, IPv4)**. A conexão direta do Supabase é só IPv6, e os runners do GitHub não têm IPv6.
5. **Avisos (`avisos.yml`, issue #82).** Abre uma issue atribuída ao dono do repositório. Se a issue do mesmo título ainda está aberta, comenta nela; por isso, feche-a quando resolver. Só considera issues abertas pelo `github-actions[bot]`, porque o repositório é público.
   - **Falha:** roda no `workflow_run` dos dois pipelines e da conferência do app (item 7) e avisa em qualquer conclusão diferente de `success` (inclusive timeout e cancelamento). Fica fora dos workflows observados para só ele ter `issues: write`, e não faz checkout nem recebe secrets. O `workflow_run` usa a versão do arquivo que está na `main`. Uma execução `parcial` sai com código 0 (§11) e cai no item seguinte.
   - **Inatividade:** toda segunda, avisa se o último commit da `main` tem 45 dias ou mais, porque o GitHub desativa workflows agendados de repositório público depois de 60 dias sem atividade. A saída é um commit na `main` ou, se já desativou, `gh workflow enable <arquivo>`. Um keep-alive automático foi descartado: ele fabrica atividade para contornar a regra, e o GitHub desativou o repositório de uma action popular para isso (`gautamkrishnar/keepalive-workflow`).
   - **Execução parcial (issue #120):** quando a conclusão é `success`, consulta os passos da execução (`GET /actions/runs/{id}/jobs`, por isso `actions: read`) e avisa se o passo "Marcar execução parcial" rodou (`conclusion: success`; sem parcial ele fica `skipped`). Título próprio, `Execução parcial no <workflow>`, separado do de falha. **Toda** `parcial` avisa, inclusive a primeira: é rara (nenhuma entre 08/12 e 16/12/2026), e uma checagem bloqueante reprovada já é séria na primeira vez. Esperar duas seguidas foi descartado porque, no IBGE semanal, atrasaria o aviso em até duas semanas. Uma partição isolada costuma voltar na execução seguinte: aí basta fechar a issue.
   - **Para testar:** inatividade, `gh workflow run avisos.yml -f dias=0`; falha, `gh workflow run conferir_app.yml -f url=https://radar-expansao-nao-existe.streamlit.app` (ou disparar `bcb.yml` numa branch descartável em que o pipeline termina com `exit 1` antes de tocar no banco); parcial, o mesmo com um passo "Rodar o pipeline" que só faz `echo "status=parcial" >> "$GITHUB_OUTPUT"`. O `avisos.yml` que roda é sempre o da `main`.
6. **CI (`ci.yml`, issue #135).** Roda em todo pull request para a `main`, em todo push na `main` e pelo `workflow_dispatch`. Um job só: Python 3.12, `pip install -r requirements.txt` (com o `ruff` na versão do `ruff.toml`), `python -m ruff check src tests`, um teste de conexão com o banco e `python -m pytest -rs`. O banco é um Postgres 17 de serviço do próprio job (`postgres:17-alpine`, o mesmo do `compose.yaml`, com dados em tmpfs, baixado do espelho `public.ecr.aws/docker/library` porque o pull anônimo do Docker Hub responde 429 nos runners do GitHub), e a `TEST_DB_URL` aponta para ele. Não recebe secret nenhum: nem `SUPABASE_DB_URL`, nem `GROQ_API_KEY` (os testes não chamam a IA, §12). O teste de conexão existe porque, sem banco, os testes de integração viram `skip` e o pytest sairia verde. Mesmo padrão dos pipelines: `permissions: contents: read` e actions fixadas pelo SHA. `concurrency` por ref, com `cancel-in-progress: true`: um push novo no PR cancela a rodada anterior. Fica fora do `avisos.yml`: no PR, o próprio check vermelho é o aviso.
7. **Conferência do app publicado (`conferir_app.yml`, issue #138).** Roda `python -m src.conferir_app` depois de push na `main` que mexa em `src/app/**`, `src/config.py`, `src/criterios.py`, `src/db.py`, `requirements*.txt` ou no próprio verificador, toda quarta e pelo `workflow_dispatch`. Não recebe secret nenhum.
   - **O que faz:** abre a raiz num Chromium headless (Playwright), clica em "get this app back up" se o app estiver hibernado e visita as 7 páginas pela URL pública. Uma página passa quando o script do Streamlit terminou, não há `stException` e o título (`st.title`) é o dela; isso também pega página em branco, fora do menu ou sem banco. Cada página tem 60 s e uma segunda tentativa. Se o app não responder em 5 minutos, a conferência para ali. Um teste confere que as URLs e os títulos de `conferir_app.PAGINAS` são os do app.
   - **Espera do deploy:** 5 minutos fixos depois do push, porque o Streamlit Cloud não informa o commit que está no ar. Se o deploy demorar mais que isso, a conferência vê a versão anterior e pode passar; a rodada semanal é a segunda chance.
   - **Falha:** check vermelho no commit e issue pelo `avisos.yml`. O que fazer está no §9.5, item 6.
   - **Sem `concurrency`:** uma execução cancelada abriria uma issue falsa.

### 9.5 Deploy no Streamlit Community Cloud (obrigatório)
1. Em https://share.streamlit.io, criar o app apontando para o repositório no GitHub, branch `main`, arquivo principal `src/app/main.py`, Python 3.12. As dependências saem do `requirements.txt` da raiz (§9.1).
2. Em *App settings → Secrets*, colar `SUPABASE_DB_URL_APP` (role somente leitura `radar_app`, §13.2), no formato TOML: `SUPABASE_DB_URL_APP = "postgresql://..."`. O `src/config.py` lê primeiro as variáveis de ambiente e, se não achar, `st.secrets`.
3. A conexão usa o mesmo **pooler em modo session (IPv4)** do §9.4.
4. O app é **público** (exigência do desafio). Por isso ele só tem a role `radar_app`, sem acesso a `bronze` e `silver`, e nunca a `SUPABASE_DB_URL` do pipeline.
5. O link público vai no topo do `README.md` e no material de entrega.
6. O deploy é contínuo: todo push na `main` republica o app. **O Streamlit sozinho não troca os módulos importados** (issue #108): ele relê o script da página a cada execução, mas só recarrega um módulo se houver sessão aberta quando o arquivo muda. Sem sessão, a página nova rodava com o `src/app/componentes.py` antigo e quebrava com `AttributeError` (reproduzido localmente com o Streamlit 1.68.0).

   **Correção (issue #158).** O `main.py`, que roda em todas as páginas, chama `recarga.descartar_modulos_antigos()` antes de importar o resto do app. O `src/app/recarga.py` guarda a impressão digital (SHA-256 do caminho e do conteúdo de cada `.py` de `src/`) do código que está na memória e a compara com a do disco a cada execução (~3 ms). Se mudou, tira **todos** os módulos de `src` de `sys.modules` e limpa o `st.cache_data`, que guarda objetos das classes antigas. Uma trava impede que duas sessões descartem ao mesmo tempo; quem está no meio de uma execução segue com os módulos que já importou. Quem roda logo depois do deploy é a versão antiga do `recarga.py`, chamada pelo `main.py` novo: o nome da função não muda.

   O `conferir_app.yml` (§9.4, item 7) confere o link sozinho depois de todo merge que mexa em `src/app/`, `src/config.py`, `src/criterios.py`, `src/db.py`, `requirements.txt` ou `requirements-pipeline.txt`, e abre uma issue se alguma página falhar:
   1. Abrir a execução pelo link da issue e ver a página e o erro no passo "Conferir as páginas".
   2. Se ainda assim for `AttributeError` ou `ImportError` de um módulo de `src/`, apagar o app em https://share.streamlit.io e recriá-lo com a mesma URL, como nos itens 1 e 2 desta seção (o secret precisa ser colado de novo). **Reboot app não resolveu** em 09/12.
   3. Rodar de novo (`gh workflow run conferir_app.yml`) e, com tudo verde, fechar a issue.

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

No Streamlit Community Cloud, o segredo vai em *App settings → Secrets* (§9.5). Localmente, quem preferir pode usar `.streamlit/secrets.toml`, que já está no `.gitignore`.

---

## 11. Qualidade de dados e observabilidade

Cada execução cria um registro em `ops.execucao` e um por tabela em `ops.execucao_etapa` (início, fim, status, linhas por camada, nulos), conforme R9.

**Registro de uma execução (`src/pipeline.py`).** A conexão do pipeline é aberta em `autocommit`: o `INSERT` em `ops.execucao` (`rodando`) e cada etapa são confirmados na hora, e cada indicador coletado fica na sua própria transação. Na bronze, o Python grava uma etapa por tabela (`ibge_localidades`, `ibge_agregados`, `bcb_sgs`) com as linhas inseridas, a duração e, em `detalhe`, as chamadas, os indicadores e os avisos de `/metadados`; e uma etapa `falha` por partição ou série que falhou, com `detalhe` = `<indicador>: <URL> (status=<n>): <mensagem>`. As etapas da silver e da gold (linhas, nulos, descartes) são gravadas pelo runner, com as métricas que os `.sql` devolvem (§4).

| Status final | Quando | Código de saída |
|---|---|---|
| `sucesso` | nenhuma falha de coleta e nenhuma checagem bloqueante falhou | 0 |
| `parcial` | alguma partição ou série falhou na coleta, ou alguma checagem bloqueante falhou | 0 (aviso no log; no Actions, anotação e issue pelo `avisos.yml`, §9.4) |
| `falha` | exceção não tratada: grava `erro` (`<Tipo>: <mensagem>`, até 1.000 caracteres) e relança. Se a conexão caiu, tenta gravar numa conexão nova | 1 (o Actions fica vermelho) |

**Execução travada (issue #84).** Se o processo morre no meio (timeout do Actions, queda de conexão), ninguém grava o fim e a linha fica `rodando`. Passados 60 minutos (`db.MINUTOS_EXECUCAO_TRAVADA`, acima do maior `timeout-minutes` dos workflows, 40), ela é tratada como travada:
- **No app:** a página Status a mostra como "Possivelmente travada", e o banner de frescor a trata como `falha`. O status `travada` só existe na consulta (`dados.py`), nunca em `ops.execucao`. A idade é medida na consulta, e não na tela, para o cache de 1 h não acusar uma execução que já terminou.
- **No pipeline:** a execução seguinte, ao começar, a fecha como `falha` (`db.encerrar_execucoes_travadas`), com o motivo em `erro` e `finalizado_em` NULL, porque a hora do fim não é conhecida.

O resumo por IA (§11.1) roda depois do `COMMIT` da gold e **nunca** muda esse status: sem chave é pulado, o teto de tempo só adia recortes, e falha da API ou número reprovado só viram etapa `gold / resumo_ia` com status `falha` e a checagem `resumo_ia_numeros`, sem tirar a execução de `sucesso`. Só vale quando a gold foi reconstruída (nenhuma checagem bloqueante falhou).

Checagem bloqueante da **silver** que falha → a gold **não** é reconstruída (não se monta a gold sobre uma silver ruim) e a execução fica `parcial`. O pipeline roda `90_qualidade/silver_*` logo depois da silver e consulta `ops.checagem_qualidade` (`bloqueante AND NOT passou`, camada `silver`) antes de abrir a transação da gold; a gold anterior segue no ar e a página Status mostra a checagem que reprovou. Banco fora do ar antes de abrir o registro → código 1, sem linha em `ops` (não há onde gravar).

Checagens em `src/transformacao/sql/90_qualidade/`, registradas em `ops.checagem_qualidade`:

| Checagem | Camada | Bloqueante? |
|---|---|---|
| Nº de municípios em `silver.dim_municipio` = retorno da API Localidades; 27 UFs; 5 regiões | silver | sim |
| Códigos coerentes: `left(municipio_id, 2)::smallint = uf_id` e `left(municipio_id, 1)::smallint = regiao_id` da UF | silver | sim |
| Nenhuma PK duplicada (garantida pela PK, conferida por contagem) | silver | sim |
| `valor > 0` para `populacao_*` e `pib` quando não nulo | silver | sim |
| `dim_calendario` cobre de 2001-01-01 até a maior data dos fatos (garantido pela FK) | silver | sim |
| Cobertura: municípios com população no último ano ≥ 99,9% | silver | não |
| Série BCB diária sem lacuna > 5 dias úteis no último ano | silver | não |
| IPCA sem mês faltando desde 2020-01 até o último mês divulgado | silver | não |
| Soma dos pesos por vertical = 1 | gold | sim |
| Para cada linha do ranking, `abs(Σ contrib − score) ≤ 0,01` | gold | sim |
| `ranking_expansao` confere os 33 recortes (linhas = elegíveis em cada um; recorte vazio passa) e só tem municípios com `dados_suficientes` e dentro da faixa | gold | sim |
| Termômetro tem exatamente 3 sinais e 1 veredito | gold | sim |
| `gold.indicadores_municipio` com uma linha por município e `dados_suficientes` em ≥ 99,9% | gold | não |
| `gold.contexto_macro` sem mês faltando, com o mês corrente e com Selic no último mês | gold | não |
| Termômetro com sinal coerente com a variação e datas dos sinais a no máximo 80 dias uma da outra | gold | não |
| Todo número do resumo por IA existe nos dados de entrada (`resumo_ia_numeros`, §11.1) | gold | não |
| `gold.malha_municipio` cobre os municípios de `gold.indicadores_municipio`, tolerando o município recente | gold | não |

**Detalhes das checagens da silver** (`silver_01_bloqueantes.sql` e `silver_02_alertas.sql`, uma linha em `ops.checagem_qualidade` por checagem e execução; `detalhe` com os números ou códigos que falharam, até 500 caracteres):

| Nome (`checagem`) | Bloqueante | Regra |
|---|---|---|
| `municipios_igual_api` | sim | `count(dim_municipio)` = municípios distintos da resposta mais recente de `bronze.ibge_localidades` (`ORDER BY coletado_em DESC, id DESC LIMIT 1`); sem número fixo |
| `ufs_27`, `regioes_5` | sim | `count(dim_uf) = 27`, `count(dim_regiao) = 5` |
| `codigos_coerentes` | sim | os dois `left(...)` do quadro acima |
| `pk_sem_duplicata` | sim | `count(*) = count(DISTINCT chave)` nas 5 dimensões e nos 2 fatos |
| `valor_positivo` | sim | nenhum `valor <= 0` em `populacao_*` e `pib` (NULL é ignorado; PIB negativo da fonte já chega NULL, §4 item 4) |
| `calendario_cobre_fatos` | sim | `min(dim_calendario.data) <= 2001-01-01` e `max(data)` ≥ maior data dos fatos (`data_referencia` e `data`) |
| `cobertura_populacao` | não | municípios com `populacao_estimada` não nula no último ano ≥ 99,9% de `dim_municipio` |
| `serie_bcb_sem_lacuna` | não | para cada indicador diário com `serie_sgs` em `dim_indicador`: entre observações consecutivas (e entre a última e hoje) nunca mais de 5 dias úteis de `dim_calendario.dia_util` (que já exclui os feriados nacionais, §3.3) sem dado, nos últimos 12 meses até `radar.data_referencia` (sem o parâmetro, `current_date`; §4) |
| `ipca_sem_mes_faltando` | não | para cada indicador macro mensal de `dim_indicador`: todos os meses de `data_inicio_carga` até o último mês com linha (linha com valor NULL conta como presente) |
| `particao_municipios_completos` | não | §6.4; camada `bronze` |

Sem `radar.execucao_id` (ex.: `runner --pasta 90_qualidade` para depurar) os arquivos rodam e não gravam nada, porque a FK exige a execução. Dado ausente reprova a checagem que o inspeciona (sem resposta de Localidades, sem UFs, calendário vazio, série sem observação, bronze sem partições), enquanto as checagens de "nada ruim presente" (`codigos_coerentes`, `pk_sem_duplicata`, `valor_positivo`) passam numa tabela vazia. Assim, numa silver vazia nenhum SQL quebra, as bloqueantes de contagem reprovam e a gold não é montada.

Checagem **bloqueante** que falha na gold → `ROLLBACK` da transação: o dashboard continua com a gold anterior e a execução fica `parcial`. Checagem não bloqueante só gera alerta na página de Status.

**Transação da gold (`pipeline.reconstruir_gold`).** `BEGIN` → `20_gold/*.sql` → `90_qualidade/gold_*.sql` → `COMMIT`, ou `ROLLBACK` se alguma checagem bloqueante reprovar. Uma checagem gravada em `ops` dentro dessa transação seria apagada pelo próprio `ROLLBACK`. Por isso as checagens da gold seguem outro contrato que as da silver: cada `gold_*.sql` é **um único `SELECT`** com as colunas `checagem, bloqueante, passou, detalhe`, sem gravar nada. O runner (`coletar_checagens`) devolve as linhas, e o Python decide entre `COMMIT` e `ROLLBACK` (`psycopg.Rollback`). Só depois, já fora da transação e em `autocommit`, grava em `ops.checagem_qualidade`. Coluna fora do contrato ou `passou`/`bloqueante` NULL é erro: a execução vira `falha`.

O `ROLLBACK` também desfaz as etapas `gold / <tabela>`, gravadas na mesma transação. Por isso uma falha grava a etapa `gold / transacao_gold` com status `falha` e `detalhe` = `ROLLBACK: checagem bloqueante reprovada: <nomes>; a gold anterior foi mantida`.

**Detalhes das checagens da gold** (`gold_01_bloqueantes.sql`, todas bloqueantes; `detalhe` até 500 caracteres):

| Nome (`checagem`) | Regra |
|---|---|
| `pesos_soma_1` | toda vertical de `gold.pesos_ranking` tem os 4 critérios e `sum(peso) = 1`; tabela vazia reprova |
| `ranking_contrib_igual_score` | nenhuma linha de `ranking_expansao` com `abs(Σ contrib − score) > 0,01` ou score/contribuição NULL |
| `ranking_recortes_elegiveis` | Recortes esperados: Brasil, `silver.dim_regiao` e `silver.dim_uf` (33). Em cada recorte, o nº de linhas tem de ser igual ao nº de municípios de `gold.indicadores_municipio` no recorte, na faixa e com `dados_suficientes`. Nenhum recorte fora dos esperados e nenhuma linha de município fora do recorte, da faixa ou sem dados. Um recorte sem elegíveis passa (DF: Brasília, único município, está acima da faixa). A faixa vem de `gold.faixa_ranking` (§3.4). Dimensões vazias ou faixa ausente reprovam |
| `termometro_completo` | `termometro_sinal` com exatamente 3 linhas e `termometro_veredito` com exatamente 1 |

**Alertas da gold** (`gold_02_alertas.sql`, todos não bloqueantes, mesmo contrato de um único `SELECT`; reprovar só aparece na página Status: `pipeline.reconstruir_gold` só dá `ROLLBACK` por `bloqueante AND NOT passou`, então a gold é confirmada e a execução termina em `sucesso`). Tabela vazia ou sinal sem data reprova a checagem que a inspeciona. "Hoje" é `radar.data_referencia` (sem o parâmetro, `current_date`; §4).

| Nome (`checagem`) | Regra |
|---|---|
| `indicadores_linhas_igual_dim` | `count(gold.indicadores_municipio) = count(silver.dim_municipio)`; `dim_municipio` vazia reprova |
| `indicadores_cobertura_dados` | `dados_suficientes` em ≥ 99,9% das linhas. O denominador é **todas** as linhas da gold, sem excluir os municípios sem dados por motivo legítimo (ex.: 5101837, sem estimativa de população): 1 em 5.570 dá 99,98%, e excluí-los esconderia uma perda real de cobertura. A conta é `suficientes × 1000 ≥ linhas × 999`, em inteiros. O `detalhe` lista até 5 municípios sem dados |
| `contexto_macro_sem_lacuna` | todos os meses entre `min(mes)` e `max(mes)` existem; o `detalhe` lista até 12 meses faltando |
| `contexto_macro_mes_corrente` | existe a linha de `date_trunc('month', radar.data_referencia)` |
| `contexto_macro_selic_atual` | `selic_meta` não nula no último mês de `contexto_macro` |
| `termometro_sinal_coerente` | `sinal` NULL se e só se `variacao` NULL; `favoravel` exige `variacao < 0` e `desfavoravel` exige `variacao > 0`. Confere só o sinal da variação: os limiares moram em `20_gold/04_termometro.sql` (§5.6) e não são repetidos aqui; o limite exato é coberto por `tests/test_termometro.py` |
| `termometro_datas_proximas` | `max(data_referencia) − min(data_referencia)` dos sinais ≤ **80 dias**; sinal sem `data_referencia` reprova. O IPCA de um mês M (dia 1) só sai por volta do dia 10 de M+1, então no pior dia normal (dia 9) o último IPCA tem uns 70 dias de atraso frente à Selic e ao dólar do dia. 80 dias dá folga para feriado e atraso de divulgação do IBGE, e um mês de IPCA perdido (~100 dias) dispara. Alternativas descartadas: 45 dias (dispararia no atraso normal) e comparar com a data de hoje (alertaria também quando só o BCB atrasa) |
| `malha_cobre_municipios` | issue #94. Todo município de `gold.indicadores_municipio` tem linha em `gold.malha_municipio`, e a malha não tem município fora dele. **Tolerância derivada dos dados, a mesma do §6.4:** município sem malha é aceito quando não tem nenhum valor não nulo em `silver.fato_indicador_municipal` até o último ano de algum agregado municipal (basta o de último ano mais antigo, hoje o Censo 2022), ou seja, ainda não existia no período de alguma fonte. Hoje isso vale só para 5101837 (§2.4). Município antigo sem malha, UF inteira sem malha ou malha com município fora do cadastro reprovam; agregado sem fato fica fora da conta e, sem nenhum fato municipal na silver, nenhuma ausência é tolerada. O `detalhe` dá `<com malha> de <municípios> municípios com malha` e, por UF divergente, `faltam`/`sobram` com até 5 códigos; os tolerados vêm contados (e listados quando nada diverge). Qualquer das duas tabelas vazia reprova. A malha é só do mapa (R13): reprovar não mexe no ranking |

Os dois limites numéricos (999 milésimos e 80 dias) ficam num único `VALUES` no topo do arquivo; um teste confere que o SQL e esta seção dizem o mesmo.

Frescor (R9): o dashboard lê `max(finalizado_em) WHERE status = 'sucesso'` e alerta se tiver mais de 7 dias. Execuções `sem_coleta` não contam, nem como sucesso nem como falha: o banner fala da data dos dados.

### 11.1 Resumo por IA (issue #40, PRD R15)

Um parágrafo por recorte que explica o ranking e o momento econômico para o diretor. O risco é a IA inventar número; por isso o texto só é publicado se **todo número dele existir nos dados de entrada**.

**Onde roda.** No pipeline (`src/resumo_ia.py`, chamado por `pipeline.executar`), **depois do `COMMIT` da gold** e fora da transação dela: uma falha da IA nunca desfaz a gold. **Cada recorte tem as próprias transações, curtas** (issue #141): uma para ler a entrada e o hash, outra para gravar o resumo aprovado, que é confirmado na hora. Nenhuma fica aberta durante a chamada à API, então um job cancelado no meio do passo não perde os resumos já validados. Erro de SQL num recorte vira falha só dele (`erro no banco` no `detalhe` da etapa), e os outros seguem; se a conexão caiu, o passo para. A chave da API (`GROQ_API_KEY`) só existe no pipeline; o app só lê `gold.resumo_ia` (§3.4). Só roda se a gold foi reconstruída (se uma checagem bloqueante falhou, não há gold nova para resumir).

**Recortes e entrada.** Os 33 recortes da faixa padrão (Brasil, 5 regiões, 27 UFs), lidos de `gold.ranking_expansao`; nada de silver nem de bronze. A entrada de cada recorte é um JSON (`montar_entrada`): `recorte` (tipo e nome; UF pela sigla), `municipios_elegiveis`, `faixa_populacao` (em habitantes e em mil), `pesos_pct` (de `gold.pesos_ranking`, pelo nome de tela do critério; a faixa vem de `gold.faixa_ranking`), `referencia` (anos e janelas de população e PIB, de `gold.indicadores_municipio`), `ranking` (top 5: posição, nome, UF, `nota_final`, `destaque` = nome do critério de maior contribuição, pela mesma regra do "principal motivo" do app, `notas_por_criterio` e os valores de `populacao_habitantes`, `pib_per_capita_reais`, `crescimento_populacional_pct_ao_ano` e `crescimento_real_pib_per_capita_pct_ao_ano`) e `termometro` (veredito, favoráveis, desfavoráveis, total de sinais e o `sinal` de `selic`, `ipca_12m` e `dolar`). **Prompt v2 (issue #99):** os números já vão como a tela os mostra (nota e percentuais com 1 casa, reais sem centavos) e os critérios pelo nome de tela ("Tamanho de mercado", "Poder de compra", "Crescimento populacional", "Dinamismo econômico", de `src/criterios.py`, o mesmo módulo da tela); as contribuições saíram da entrada (o modelo as chamava de "%") e os nomes das chaves dizem a unidade, para o modelo não trocar rótulos. Recorte **sem elegíveis** (ex.: o DF, cujo único município, Brasília, está acima da faixa) não tem resumo: o termômetro já aparece no topo da página, e um resumo só dele seria repetição; um resumo antigo desse recorte é apagado.

**Termômetro sem valores (desvio do pedido original).** A entrada leva só a classificação de cada sinal, não o valor, a variação nem a `regra`. O dólar muda todo dia útil; com o valor na entrada o hash mudaria a cada execução do cron do BCB e os 33 resumos seriam regenerados todo dia, o que gasta mais da metade da cota diária de tokens do plano gratuito do Groq (ver *Limites*, abaixo). Com só a classificação, o hash muda quando o ranking, o veredito ou um sinal muda.

**Quando chama a IA.** `entrada_hash = sha256(JSON canônico da entrada + "\n" + prompt_versao + "\n" + modelo)` (chaves ordenadas, sem espaços). Igual ao gravado em `gold.resumo_ia` → nenhuma chamada. Mudar o texto do prompt sem subir a `versao:` **não** invalida o hash: suba a versão a cada mudança de prompt.

**Prompt.** `prompts/resumo_ranking.md`, com o cabeçalho `versao: N` (vai para `prompt_versao`). Versão 2 (issue #99): um parágrafo em pt-BR de 3 ou 4 frases curtas e até 110 palavras, para quem não é analista; detalha só as 3 primeiras cidades (nota, critério de destaque e o valor do indicador ligado a ele) e cita a 4ª e a 5ª pelo nome; dá o rótulo exato de cada indicador ("PIB per capita", nunca só "PIB"; notas como "nota X de 100", nunca "%"; sem "contribuição", "percentil" ou "pontuação"); proíbe número por extenso, cálculo, superlativos e qualidades que o JSON não mostra ("máximo", "o maior", "todas", "forte") e recomendação além do que os dados dizem. A v1 copiava valores brutos ("19,7499 %"), chamava contribuição de "%" e inventava "contribuição máxima". O corpo do arquivo é o prompt de sistema; a mensagem do usuário é a entrada em JSON.

**Provedor e chamada.** Groq (API compatível com OpenAI), escolhido na issue #97 por ter plano gratuito; antes (issue #40) era a Messages API da Anthropic. `POST https://api.groq.com/openai/v1/chat/completions` por `requests`, via `http.postar_json` (AGENTS.md regra 6), cabeçalho `Authorization: Bearer <GROQ_API_KEY>` e timeout `HTTP_TIMEOUT`. A sessão é `criar_sessao_api(repetir_429=False)`: 3 repetições com backoff em 500, 502, 503, 504 e 529; o 429 é tratado em `resumo_ia.py` (ver *Limites* abaixo). Corpo: `model` (`GROQ_MODELO`, padrão `openai/gpt-oss-120b`), `messages` (`system` = `prompts/resumo_ranking.md`; `user` = o JSON de entrada; na 2ª tentativa, o texto reprovado como `assistant` e uma correção com os números reprovados), `max_completion_tokens = 2048` (o raciocínio do `gpt-oss` também conta; o parágrafo tem ~150 tokens, o raciocínio `low` algumas centenas), `reasoning_effort = "low"` (`low`/`medium`/`high`, só nos `gpt-oss`; é um parágrafo sobre dados prontos) e `include_reasoning = false` (o raciocínio não volta na resposta; `reasoning_format` não existe nos `gpt-oss` e é exclusivo de `include_reasoning`; docs: console.groq.com/docs/reasoning). Sem `temperature`. Resposta: só `choices[0].finish_reason = "stop"` com `message.content` não vazio vale; `length` (cortado, inclusive no meio do raciocínio), `content_filter` ou conteúdo vazio são falha. Se um modelo devolver o raciocínio no conteúdo, os blocos `<think>...</think>` são descartados e só o parágrafo final é usado (`<think>` sem fechamento é falha). `usage.prompt_tokens`/`completion_tokens` vão para o log. A chave nunca entra em log, em exceção nem em `ops`. Sem o SDK do Groq/OpenAI: ele usa `httpx` e escaparia do `responses` dos testes e da regra 6.

**Limites do plano gratuito (`openai/gpt-oss-120b`).** As páginas de docs do Groq divergem: a tabela de limites diz 30 req/min, 1K req/dia, **8K tokens/min** e **200K tokens/dia**; outra página fala em 250K tokens/min. O projeto vale-se do pior caso (8K tokens/min). Conta: cada chamada gasta ~2 a 4K tokens (entrada de ~1,5 a 2K tokens com o prompt de sistema e o JSON, mais o raciocínio e o parágrafo, e o Groq pode reservar `max_completion_tokens` na estimativa); 8K tokens/min cabem 2 a 3 chamadas por minuto, daí `GROQ_PAUSA_SEGUNDOS = 20` (3 chamadas/min). Uma carga completa de 33 recortes leva ~11 minutos de pausa e ~100 a 130K tokens (abaixo dos 200K/dia). O 429 de limite por minuto é tratado por `solicitar_resumo`: espera o `Retry-After` (sem ele, 20 s) e repete, até 4 tentativas por chamada; `Retry-After` acima de 120 s não é limite por minuto e a chamada falha sem dormir. Mensagem de 429 com `per day`/`(TPD)`/`(RPD)` é **cota diária esgotada** (`ErroCotaDiaria`): interrompe o restante, como a chave recusada. **Teto de tempo** `GROQ_TETO_SEGUNDOS = 600`: o passo roda depois da coleta e dentro do `timeout-minutes` do workflow (20 no BCB, 40 no IBGE), e 600 s deixa folga nos dois. Ao atingir o teto (inclusive quando uma pausa ou espera de 429 o passaria), para; os recortes que ainda pediriam chamada ficam *adiados*: nada é gravado para eles, o hash continua diferente e a próxima execução os gera. Adiar não é falha: a etapa fica `sucesso` e o `detalhe` diz `teto de tempo atingido: N recorte(s) ficam para a próxima execução`. Na carga inicial, com 20 s de pausa, uma execução gera ~28 recortes e o restante sai na seguinte.

**Validação dos números (`validar_numeros`).**
- *Extração* (`extrair_numeros`), formato pt-BR: `1.234,5` (ponto de milhar, vírgula decimal), `12,3%`, `0,5 p.p.`, anos, ordinais (`1º`), datas `dd/mm/aaaa` (3 números); `N mil`, `N milhões` e `N bilhões` multiplicam. Sinal ignorado (`-0,75` = `0,75`). Números por extenso até `cem` valem o que representam (`cinco` = 5, e 5 tem de existir); `mil` ou `milhão` soltos, `metade`, `dobro`, `triplo` e `dezenas` nunca são aceitos; `um`/`uma` são artigos e não contam. Decimal com ponto (`12.5`) é formato inválido e sempre reprova. Nomes da entrada com número por extenso (Sete Lagoas, Três Rios) são ignorados.
- *Permitidos* (`reunir_numeros_permitidos`): todo número da entrada (valores `int`/`float`; `bool` e `null` não contam), cada um também arredondado a 0, 1 e 2 casas (meio para cima e meio para o par: a tela usa 0 casas para população, 1 para nota e contribuição, 2 para variação e peso), e os números que aparecem dentro de textos da entrada (`Censo 2022 → 2026`, datas ISO). Nada além: soma, razão, "cerca de 300 mil" e qualquer número calculado pelo modelo reprovam.
- *Reprovado*: uma segunda tentativa reenvia a conversa com o texto anterior e a lista de números reprovados. Se reprovar de novo, **não publica**: o resumo anterior do recorte (se houver) fica, e o recorte entra na checagem.
- Limites conhecidos: a validação confere que o número existe, não que está ligado ao fato certo (trocar a nota de duas cidades passa); número por extenso acima de `cem` e sinal de aumento ou queda (subiu/caiu) não são conferidos. O prompt manda usar algarismos e a tela mostra o ranking ao lado do texto.

**Registro em `ops` e status.**
- Sem `GROQ_API_KEY`: passo pulado, com log `INFO`, sem erro e sem nada em `ops` (o app apenas não mostra resumo).
- Etapa `gold / resumo_ia` em `ops.execucao_etapa`: `linhas_inseridas` = resumos gerados; `detalhe` = gerados, inalterados (hash igual) e sem elegíveis, modelo, versão do prompt, os recortes com falha da API, com erro no banco ou com números reprovados e, se o teto de tempo foi atingido, quantos recortes ficaram para a próxima execução. Status `falha` se algum recorte falhou (recorte adiado pelo teto não é falha).
- Checagem **não bloqueante** `resumo_ia_numeros` (camada `gold`) em `ops.checagem_qualidade`, gravada quando houve alguma validação na execução: `passou = false` com `detalhe` = `<recorte>: <números reprovados>`; sem reprovação, `passou = true`.
- Falha da API (HTTP, timeout, resposta inválida): o recorte fica como estava; 3 falhas seguidas, chave recusada (401/403) ou cota diária do Groq esgotada (429 com `per day`) interrompem o restante, para não gastar 33 timeouts. **Nada disso muda o status da execução** (continua `sucesso`/`parcial` conforme a coleta e a gold) nem o código de saída: o resumo é um complemento da gold já publicada.


---

## 12. Testes

**Infraestrutura (`tests/conftest.py`).** A sessão aplica `00_ddl/` em `TEST_DB_URL`; cada teste de integração (marcador `integracao`) recebe `conn_teste`, numa transação desfeita no fim (nada de `DROP`/`TRUNCATE`). `TEST_DB_URL` vazia ou banco fora do ar viram `skip` com motivo; `TEST_DB_URL` com o mesmo host, porta e banco de `SUPABASE_DB_URL` aborta a sessão. Helpers de gravação (bronze, silver sintética, `nova_execucao`) ficam em `tests/apoio.py` e os cenários prontos (`carregado`, `macro`, `silver_sintetica`) em `tests/conftest.py`; um `test_*.py` nunca importa de outro. Para não recarregar a silver a cada teste, um módulo pode montar o cenário uma vez numa fixture `scope="module"` e isolar cada teste com um savepoint (`conn.transaction(force_rollback=True)`), como `tests/test_qualidade.py`. `test_silver_*` e `test_gold_*` fazem isso com a fixture `pilha_de_cenarios` (issue #60): o módulo declara os montadores em `CENARIOS` e redefine `conn_teste`, que deixa montados só os cenários que o teste pede. O módulo usa uma conexão só, em qualquer ordem; abrir outra faria os testes esperarem as travas da transação do módulo. `mock_http` (`responses`) bloqueia qualquer requisição sem mock com `ConnectionError`; `carregar_fixture(nome)` lê `tests/fixtures/<nome>.json`. Os testes de página passam em qualquer ordem. As conexões de teste (`tests/apoio.py::conectar_teste`) saem com `statement_timeout` de 60 s (`TEMPO_MAXIMO_COMANDO`): um plano ruim vira falha rápida (`QueryCanceled`) no teste que o causou, em vez de parar a suíte (issue #106).

| Tipo | O que cobre | Como |
|---|---|---|
| Integração — limpeza | `silver.fn_valor_numerico`: `-`, `..`, `...`, `X`, vazio, `NULL` e formato inválido → `NULL`, nunca zero; `6365` e `-0.32` → número; nenhum `.sql` da silver repete a regex | pytest contra `TEST_DB_URL` (`tests/test_limpeza.py`) |
| Unitário — particionador | Nenhuma partição passa de `IBGE_LIMITE_VALORES`; MG (853 municípios) com 22 e 23 períodos cabe em 1 grupo (19.619 ≤ 20.000) e com 24 períodos vira 2 grupos; bisseção divide corretamente | pytest, sem rede |
| Unitário — coletores | Montagem de URL (inclusive `N1[all]&classificacao=315[7169]` do IPCA), janelas de 5 anos do SGS, tratamento de 406/500/timeout, `fonte`/`endpoint`/`parametros` gravados | pytest + `responses` (mock HTTP) com fixtures reais em `tests/fixtures/` |
| Integração — SQL | Achatar fixture real do IBGE (6579 e 7060) em silver; período `AAAAMM` → data; `fn_ranking` determinística (duas chamadas, mesmo resultado); soma das contribuições = score; elegibilidade; recorte por região com `SE` (Sudeste) ≠ UF `SE` (Sergipe); um elegível → percentis 100; desempate por população e `municipio_id`; pesos lidos da tabela (`tests/test_ranking.py`, com linhas sintéticas em `gold.indicadores_municipio`) | pytest contra `TEST_DB_URL` |
| Integração — carga incremental (§7) | Watermark semeado na silver: BCB pede desde `max(data)` − 10 dias, sem watermark desde `data_inicio_carga`; IBGE pede só os períodos novos + o último, e sem período novo chama só `/periodos` e a Localidades (a gold roda mesmo assim); `--full` ignora o watermark; duas execuções no mesmo dia gravam 0 linhas na segunda. Ponta a ponta (issue #62): duas execuções seguidas com a `10_silver/` real e nada semeado; a segunda acha o watermark na silver gravada pela primeira (IBGE pede só `2025\|2026`; BCB, a janela de 20/11 a 03/12/2026 depois de carregar até 30/11). A API falsa devolve a fixture real cortada nos períodos ou datas pedidos | pytest + `responses` com fixtures reais, contra `TEST_DB_URL` (`tests/test_incremental.py`) |
| Integração — transação da gold | Caminho feliz: `COMMIT` e as 4 checagens com `passou = true`. Pesos com soma ≠ 1: `ROLLBACK`, gold anterior intacta, `passou = false` persistida em `ops.checagem_qualidade`, etapa `transacao_gold` e execução `parcial`. Cada checagem reprova o que deve. Arquivo fora do contrato → `falha` | pytest contra `TEST_DB_URL` (`tests/test_gold_transacao.py`, `tests/test_pipeline.py`) |
| Integração — reprocessamento (§7) | `sem_coleta` sobre a bronze real das fixtures, sem nenhuma rota no mock: não faz requisição, desfaz um valor estragado na silver, remonta a gold e termina em `sucesso`; checagem bloqueante reprovada ainda faz `ROLLBACK`; combinações inválidas da CLI | pytest contra `TEST_DB_URL` (`tests/test_pipeline.py`) |
| Integração — alertas da gold | Caminho feliz (8 checagens, `bloqueante = false`, todas passam) e um caso de falha por checagem (linha a menos, cobertura 99,9% no limite, mês faltando, mês corrente ausente, Selic nula, sinal incoerente, IPCA atrasado, tabelas vazias). `malha_cobre_municipios` (§6.4): UF inteira sem malha, município antigo sem malha com o recente tolerado, valor antigo que tira a tolerância, valor nulo antigo que não conta, sem fatos municipais nada tolerado, malha fora do cadastro, até 5 códigos por UF no detalhe, malha ou indicadores vazios. Reprovação não bloqueante mantém o `COMMIT` e a execução termina em `sucesso` | pytest contra `TEST_DB_URL` (`tests/test_gold_alertas.py`) |
| Integração — data de referência | Nenhum teste lê o relógio: `tests/apoio.py::DATA_REFERENCIA` (2026-12-03) vai como `radar.data_referencia` para a silver, a gold e as checagens, e as séries sintéticas se ancoram nela. Na coleta do BCB, a mesma data entra por `pipeline.executar(data_final_bcb=...)`, que em produção não é passado e vale hoje. `contexto_macro` roda com três datas de referência (ago/2026, fev/2027, dez/2026) e o fim da série segue a data; com string vazia o fim é o mês de `current_date` | pytest contra `TEST_DB_URL` (`tests/test_gold_macro.py`) |
| Integração — série do município | `gold.serie_municipio`: município sintético com estimativa, Censo e ano interpolado (origem e base por ano); PIB per capita e `pib_pc_uf` do último ano iguais aos de `indicadores_municipio`; ausentes NULL; reconstrução idempotente; etapa em `ops.execucao_etapa`; `radar_app` lê | pytest contra `TEST_DB_URL` (`tests/test_gold_serie_municipio.py`) |
| Integração — termômetro | Tabela de casos: Selic −0,5 / 0 / +0,5; IPCA −0,25 / +0,25 e teto de 4,5%; dólar −5% / +10%; combinações de veredito | pytest contra `TEST_DB_URL` com séries sintéticas |
| Malha (R13) | Coletor: URL e parâmetros (`qualidade=minima`, `intrarregiao=municipio`), uma chamada por UF, gravação inteira na bronze, idempotência por hash, incremental só nas UFs sem malha, erro HTTP de uma UF registrado sem derrubar as demais. SQL: bronze → silver → gold com código de 7 dígitos, município sem geometria fora da gold, Feature sem município descartada e contada, upsert sem ruído. `radar_app` lê `gold.malha_municipio` e não lê `bronze.ibge_malhas` nem `silver.dim_malha_municipio`. `dados.ler_malha` parametrizada. Página: cor pelo `score` do ranking da tela, cinza fora do ranking, hover pt-BR, filtro, Brasil inteiro, malha vazia; anéis na convenção do d3 (externo horário, buracos anti-horários; fixture real do AC, `MultiPolygon`, idempotência) | pytest + `responses` com fixtures reais (`ibge_malhas_12_ac.json`, `ibge_malhas_14_rr.json`, `ibge_malhas_53_df.json`) e `ibge_localidades_br`; `tests/test_malha.py` (contra `TEST_DB_URL`) e `tests/test_pagina_ranking_mapa.py` (sem banco) |
| Integração — role `radar_app` | `SELECT` em `silver.dim_uf` (e em toda tabela bronze/silver) → *permission denied*; `gold.*`, `ops.*` e `gold.fn_ranking` → ok; nenhuma escrita nem `CREATE`; tabela nova em `gold`/`ops` já legível; DDL idempotente e sem senha | pytest contra `TEST_DB_URL` com `SET LOCAL ROLE radar_app` num savepoint (`tests/test_role_radar_app.py`) |
| Integração — pesos personalizados | `fn_ranking(p_pesos)` com os pesos da tabela = resultado padrão; outros pesos mudam score e contribuições e Σ contrib = score; `p_pesos` vale sem a tabela; soma ≠ 1, critério faltando ou sobrando, peso negativo ou > 1, valor não numérico e não objeto levantam `invalid_parameter_value`; assinatura e `DEFAULT`s; `radar_app` executa a nova assinatura (`tests/test_ranking.py`, `tests/test_role_radar_app.py`) | pytest contra `TEST_DB_URL` |
| App — página Ranking, pesos | `calcular_ranking(pesos)` chama a função com o JSON como parâmetro; sliders iniciam no padrão do banco e somam 100%; soma ≠ 100% bloqueia; recálculo com `p_pesos`; "Voltar ao padrão" restaura; aviso "Pesos personalizados" (`tests/test_pagina_ranking.py`, `tests/test_dados.py`) | pytest, `AppTest` |
| App — dados e componentes | Consultas parametrizadas (valor da tela fora do texto do SQL), só `gold`/`ops`, faixa padrão → tabela e outra faixa → `fn_ranking`; todas as consultas rodando como `radar_app` sobre uma gold sintética; nenhum peso nem `bronze.`/`silver.` no código do app; formatadores pt-BR, tabelas com dado numérico e texto pt-BR (`tests/apoio.py::texto_exibido` lê o que a tela mostra), legenda, regras do banner, estado dos filtros e `main.py` renderizado com `streamlit.testing.v1.AppTest` (inclui o resumo por IA da página Início: selo e data, ausência sem resumo, fora da faixa padrão e com top 5 diferente); pool de conexões: reuso, só leitura, conexão derrubada pelo servidor é refeita sem erro | pytest (`tests/test_dados.py`, `tests/test_componentes.py`, `tests/test_formatacao.py`, `tests/test_graficos.py`); a parte de banco contra `TEST_DB_URL` |
| Resumo por IA (`tests/test_resumo_ia.py`) | Extração de números pt-BR (milhar, decimal, `%`, `p.p.`, anos, ordinais, datas, `N mil`, por extenso, formato inválido) e validação contra a entrada (arredondamentos permitidos, número inventado, soma, "cerca de 300 mil"); montagem da entrada a partir de uma gold sintética; hash estável (mesma entrada → sem chamada; entrada, modelo ou versão do prompt novos → chamada); cliente com `responses` e a fixture `groq_chat_resumo.json` (sucesso, cabeçalho `Authorization: Bearer`, raciocínio fora do texto e `<think>` descartado, `finish_reason != stop`, 429 por minuto com `Retry-After`, 429 de cota diária interrompendo, teto de tempo adiando recortes, pausa entre chamadas com relógio falso (nenhum sleep real), 5xx e timeout sem derrubar, 401, chave fora de erro e log); número inventado → não publica, mantém o anterior e grava `resumo_ia_numeros`; sem chave → pula; falha da API não muda o status da execução; a gold não trunca `gold.resumo_ia`; a `radar_app` lê e não escreve. A fixture é uma **resposta real do Groq** (`openai/gpt-oss-120b`, prompt v2, 2026-12-09), gerada a partir da entrada sintética `groq_chat_resumo_entrada.json` (cidades fictícias, formato v2); o texto real passa na validação de números contra essa entrada. Também: `destaque` pela regra de `src/criterios.py`, números da entrada na precisão da tela e `gerado_em` distinto por resumo | pytest + `responses`, banco em `TEST_DB_URL` |
| Critérios do ranking | Chaves iguais ao domínio de `gold.pesos_ranking`, colunas existentes no ranking, "principal motivo" (empate, ausente), textos curtos; `src.pipeline` não importa `streamlit`, `pandas` nem `plotly` | pytest, sem banco (`tests/test_criterios.py`) |
| Dependências (§9.1) | Todo pacote dos dois `.txt` com versão fixa, pipeline e app nas mesmas versões, pipeline sem as bibliotecas do app, `ruff` igual ao `ruff.toml` | pytest, sem rede (`tests/test_requirements.py`) |
| Conferência do app publicado | Diagnóstico de cada tela (certa, vazia, outro título, exceção, ainda carregando, app fora do ar); `PAGINAS` igual às URLs e aos `st.title` do app; `avisos.yml` observa o `conferir_app.yml` pelo nome; workflow sem secret | pytest, sem rede nem navegador (`tests/test_conferir_app.py`) |
| Módulo antigo depois do deploy (issue #158) | Módulo trocado sem sessão aberta: sem o descarte a página quebra (controle), com ele abre; sem mudança no disco nada é descartado; com duas sessões, só a primeira descarta; o `main.py` chama o descarte antes de importar o app | pytest, `AppTest` num processo próprio sobre uma cópia mínima do app (`tests/test_recarga.py`) |
| Reprodutibilidade (PRD §12) | Mesmos dados de entrada → `gold.ranking_expansao` idêntica: impressão digital `md5(string_agg(linha::text, ';' ORDER BY recorte_tipo, recorte, posicao, municipio_id))` sobre recorte, posição, município, score, percentis e contribuições. Três montagens comparadas: a gold de novo sobre a mesma silver e a bronze recarregada em ordem inversa (partições e séries do JSON ao contrário). Controle: mudar uma nota muda a impressão digital. Caminho real (fixtures de MG, MT, IPCA e BCB), com população e PIB de 2020 e IPCA 2020–2023 sintéticos e determinísticos na silver, porque as fixtures não os trazem: 32 elegíveis × 3 recortes. A `10_silver` já termina com `ANALYZE` (§4 item 11); o teste repete o `ANALYZE` depois de completar a silver, porque grava linhas depois da carga (issue #106) | pytest contra `TEST_DB_URL` (`tests/test_reprodutibilidade.py`). Em produção, a mesma consulta, rodada depois de duas execuções seguidas sem dado municipal novo, deve dar o mesmo `md5` |
| Conferência manual (PRD §12) | Top 10 mais populosos de MG e Selic atual iguais aos sites do IBGE e do BCB | checklist na entrega |

---

## 13. Decisões, segurança e riscos

### 13.1 Decisões de arquitetura (ADRs curtas)
- **ADR-1 — Agendamento no GitHub Actions.** Gratuito, não depende de máquina ligada, os segredos ficam em GitHub Secrets e o histórico de execuções fica visível. Alternativas descartadas: agendador do Windows (exige PC ligado) e `pg_cron` (não roda Python/Requests).
- **ADR-2 — ELT com transformação em SQL no Supabase.** Os dados são pequenos (dezenas de milhares de linhas), o Postgres achata JSONB nativamente e o SQL fica versionado e legível. O Python não carrega DataFrames grandes e a regra do ranking existe num único lugar (`fn_ranking`), usada pelo pipeline e pelo dashboard.
- **ADR-3 — Bronze em tabelas JSONB.** A resposta bruta fica consultável por SQL e alimenta a silver direto, sem etapa extra de leitura de arquivos. O hash dá idempotência sem lógica adicional.
- **ADR-4 — Crescimento populacional entre Censo 2022 e a última estimativa.** As duas pontas têm a mesma base metodológica. A janela é curta (hoje 4 anos), mas é a leitura mais recente e consistente disponível. A taxa geométrica 2010–2022 (variável 10605 do 4709) fica como alternativa documentada.
- **ADR-5 — Séries macro obrigatórias do desafio.** IPCA vem do IBGE (7060: variável 63 mensal, mais a 2265 acumulada em 12 meses) e câmbio da série SGS 10813, como exige o `Contexto.md`. Substituem as séries 433, 13522 e 1 do SGS da versão anterior. Consequências: uma fonte por indicador; o deflator do PIB passa a começar em 2020-01 (suficiente para N − 3 ≥ 2020, §5.2); o termômetro passa a ler câmbio livre (compra) em vez de PTAX (venda). Na variação de 12 meses usada no sinal, a diferença entre as duas cotações é desprezível.
- **ADR-6 — Dashboard no Streamlit Community Cloud.** Obrigatório no desafio (link público). É gratuito, faz deploy direto do GitHub e guarda segredos fora do repositório. Como o link é público, o app usa só a role somente leitura `radar_app` (§13.2).
- **ADR-7 — Silver em modelo estrela com fato "longo".** Os fatos guardam uma linha por (chave, indicador) em vez de uma coluna por indicador. Novos indicadores (permitidos pelo desafio) entram como linha no seed de `dim_indicador`, sem `ALTER TABLE`. A gold faz o pivot.

### 13.2 Segurança
- Schemas fora da lista de schemas expostos do PostgREST. Nada é acessível pela chave `anon` do Supabase.
- Role `radar_app` com `USAGE` em `gold` e `ops` e `SELECT` nas tabelas, mais `EXECUTE` em `gold.fn_ranking` e `gold.fn_pesos_ranking`. Sem acesso a `bronze` e `silver`.
  - DDL em `00_ddl/10_role_radar_app.sql`, idempotente: `CREATE ROLE radar_app LOGIN` dentro de um bloco `DO` que consulta `pg_roles` (role é do cluster); `GRANT SELECT ON ALL TABLES` em `gold` e `ops` (inclui as views `vw_regiao_pib_alto` e `vw_fonte_indicador_macro`; esta lê `silver.dim_indicador` com os direitos do dono da view, sem dar acesso à `silver` à role); `ALTER DEFAULT PRIVILEGES IN SCHEMA gold/ops GRANT SELECT ON TABLES`, para tabela nova criada pela role da DDL já nascer legível (é o caso de `gold.malha_municipio`; `bronze.ibge_malhas` e `silver.dim_malha_municipio` continuam fechadas); `REVOKE ALL` em `bronze` e `silver` (desfaz GRANT manual por engano); `ALTER ROLE radar_app SET default_transaction_read_only = on`.
  - **Sem senha no SQL.** No deploy (issue #32) a senha é definida à mão no SQL Editor do Supabase (`ALTER ROLE radar_app PASSWORD '...'`) e a string de conexão vai só para os Secrets do Streamlit (`SUPABASE_DB_URL_APP`).
- O pipeline usa a role `postgres` só no GitHub Actions e na máquina do engenheiro.
- `.env` e `.streamlit/secrets.toml` no `.gitignore` (já estão).

### 13.3 Riscos
| Risco | Impacto | Mitigação |
|---|---|---|
| API do IBGE devolve 500 sem explicar | Carga incompleta | Teto conservador (20 mil), bisseção, execução `parcial` com gold anterior preservada |
| IBGE muda ID de tabela/variável ou cria tabela nova de estimativas | Ingestão quebra ou fica desatualizada | Conferir `/metadados` a cada carga completa; IDs só em `silver.dim_indicador` (seed `05_seed_dim_indicador.sql`) |
| Malha do IBGE sem versão/ano na API (§2.4) | Não dá para dizer de que ano é o desenho dos municípios | Data da coleta e hash na bronze; município novo sem polígono (5101837) simplesmente não aparece no mapa |
| Defasagem do PIB (~2 anos) | Ranking usa PIB de 2023 | Ano de referência visível na tela (R7) |
| Denominador do PIB pc em anos ≤ 2021 vem de estimativas da base 2010 | Dinamismo enviesado para cidades superestimadas | Uso em percentil e peso de 15%; limitação documentada; revisitar quando houver 2024+ de PIB |
| Projeto free do Supabase é pausado após 7 dias sem atividade | Dashboard sem banco | O cron diário do BCB mantém o projeto ativo |
| GitHub desativa cron após 60 dias sem atividade no repositório | Pipeline para | Aviso por issue aos 45 dias sem commit (`avisos.yml`, §9.4); alerta de frescor > 7 dias no dashboard; reativar o workflow |
| App do Streamlit Community Cloud hiberna sem acessos | Primeiro acesso demora e mostra a tela de "acordar o app" | Abrir o link antes de qualquer apresentação; a hibernação não afeta os dados |
| Streamlit Cloud mantém módulo antigo depois de um push (issue #108) | Página quebra com `AttributeError` no app publicado | `src/app/recarga.py` descarta os módulos antigos (§9.5); `conferir_app.yml` confere as 7 páginas depois do merge e abre uma issue (§9.4); se quebrar, apagar e recriar o app (§9.5) |
| IBGE muda a tabela do IPCA (nova estrutura de pesos, como a 7060 substituiu a anterior em 2020) | IPCA para de atualizar | Checagem não bloqueante de mês faltando (§11); conferir `/metadados` na carga completa |
| IA inventa número no resumo (R15) | Diretor decide com dado falso | Validação automática de todo número contra a entrada; reprovado não é publicado (§11.1); a tela mostra o ranking ao lado do texto |
| Limite de 500 MB do Supabase free | Bronze cresce | Dedup por hash; carga completa do IBGE ≈ 10 MB; a malha (qualidade mínima) soma ~11 MB nas três camadas (§3.4); monitorar o tamanho na página de Status |

---

## 14. Questões em aberto
| Questão | Quem responde | Bloqueia? |
|---|---|---|
| A faixa 100–500 mil é a certa? Capitais devem ser excluídas mesmo dentro da faixa? | Cliente | Não |
| Os pesos 30/30/25/15 refletem a estratégia da rede? | Cliente + consultoria | Não |

Resolvidas por calibração (issue #23, §5.6): os limiares do termômetro foram conferidos no histórico desde 2019; Selic ±0,5 p.p. e dólar −5%/+10% mantidos, IPCA ajustado de ±0,10 para ±0,25 p.p. Depois, o IPCA ganhou o teto de 4,5% para o sinal favorável (issue #61, §5.6).

Resolvidas por esta spec (eram bloqueantes no PRD §13): tabelas e séries exatas (§2, ADR-5), método do crescimento populacional (§5.2, ADR-4), onde o pipeline roda (§9.4, ADR-1) e onde o dashboard é hospedado (§9.5, ADR-6, exigência do desafio).
