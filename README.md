# Radar Expansão

Projeto da pós-graduação em Engenharia de Dados e IA.

## Estrutura

```
radar-expansao/
├── README.md            # Visão geral do projeto
├── prd.md               # Documento de requisitos do produto
├── spec.md              # Especificação técnica
├── agents.md            # Instruções para agentes de IA que trabalham no repositório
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
