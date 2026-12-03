# Instruções para agentes

## Contexto
Leia `prd.md` e `spec.md` antes de qualquer alteração.

`Contexto.md` é o enunciado do desafio e traz os requisitos mínimos obrigatórios (códigos de tabelas e séries, nomes das tabelas gold, modelo estrela, deploy). Se a spec ou o PRD divergirem dele, o `Contexto.md` vence: corrija a spec, não o enunciado. O mapa "requisito do desafio → onde está resolvido" fica no `spec.md` §0.3.

## Convenções
- Código de ingestão em `src/ingestao/`, transformação em `src/transformacao/`, interface em `src/app/`.
- Prompts versionados em `prompts/`.
- Segredos só em `.env` (nunca versionado); documente novas variáveis em `.env.example`.
