# Instruções para agentes

## Contexto
Leia `prd.md` e `spec.md` antes de qualquer alteração.

## Convenções
- Código de ingestão em `src/ingestao/`, transformação em `src/transformacao/`, interface em `src/app/`.
- Prompts versionados em `prompts/`.
- Segredos só em `.env` (nunca versionado); documente novas variáveis em `.env.example`.
