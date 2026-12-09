# Radar Expansão

**Dashboard público:** https://expansion-radar.streamlit.app/

> Se o app estiver hibernando (Streamlit Community Cloud, sem acessos recentes), clique em "Yes, get this app back up!" e aguarde cerca de um minuto. Os dados não são afetados.

Projeto da pós-graduação em Engenharia de Dados e IA.

## Estrutura

```
radar-expansao/
├── README.md            # Visão geral do projeto
├── prd.md               # Documento de requisitos do produto
├── spec.md              # Especificação técnica
├── AGENTS.md            # Instruções para agentes de IA que trabalham no repositório
├── prompts/             # Prompts usados pelo projeto
├── src/
│   ├── ingestao/        # Coleta e carga dos dados de origem
│   ├── transformacao/   # Limpeza, modelagem e enriquecimento dos dados
│   └── app/             # Aplicação Streamlit
├── requirements.txt
├── .env.example
└── .gitignore
```

## Como rodar

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env   # preencha as variáveis
streamlit run src/app/main.py
```

## Testes

Os testes rodam **sem rede**: o HTTP é mockado com `responses` (fixture `mock_http`) e as respostas reais das APIs ficam em `tests/fixtures/` (`carregar_fixture("ibge_6579_mg")`).

**Unitários** (sem banco):

```bash
pytest
```

**Integração** (SQL contra um Postgres descartável em Docker):

```bash
docker compose up -d --wait     # Postgres 17 em 127.0.0.1:5433, dados em tmpfs
# TEST_DB_URL vem do .env (modelo em .env.example):
#   postgresql://postgres@127.0.0.1:5433/radar_teste
pytest -rs
docker compose down             # apaga o banco de teste
```

- Os testes de integração têm o marcador `integracao` (`pytest -m integracao` roda só eles; `pytest -m "not integracao"` roda só os unitários).
- A sessão aplica `src/transformacao/sql/00_ddl/` em `TEST_DB_URL` (a DDL é idempotente). Cada teste recebe `conn_teste`, uma conexão dentro de uma transação desfeita no fim, então nada fica no banco e nenhum teste precisa de `DROP`/`TRUNCATE`.
- **Sem `TEST_DB_URL`**: os testes de integração são pulados (`skipped`) com o motivo exibido por `pytest -rs`; os unitários rodam normalmente.
- **`TEST_DB_URL` preenchida, mas o banco fora do ar**: também viram `skipped`, com a dica `docker compose up -d --wait`.
- **`TEST_DB_URL` igual a `SUPABASE_DB_URL`** (mesmo host, porta e banco): a sessão inteira é abortada, sem mostrar a URL. Os testes nunca rodam em produção.
