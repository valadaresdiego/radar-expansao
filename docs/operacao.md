# Operação do Radar de Expansão

Roteiro de quem mantém o Radar no ar: configurar, disparar, conferir e consertar. Os contratos (status, checagens, agenda, variáveis) estão no [`spec.md`](../spec.md); aqui fica o que fazer.

| Situação | Onde |
|---|---|
| Configurar do zero (secrets, role, app) | [Configuração inicial](#configuração-inicial) |
| Rodar o pipeline agora, refazer a gold | [Disparar o pipeline](#disparar-o-pipeline) |
| Chegou uma issue do `github-actions[bot]` | [Avisos](#avisos) |
| Uma página do app quebrou | [App publicado](#app-publicado) |
| Subir a versão de uma biblioteca ou action | [Atualizar dependências](#atualizar-dependências) |
| O que pode parar sozinho | [Riscos de operação](#riscos-de-operação) |

## Configuração inicial
1. **Banco.** Com a `SUPABASE_DB_URL` no `.env`, crie schemas, tabelas, seeds, funções e a role do app: `python -m src.transformacao.runner --ddl`. O comando é idempotente: rode de novo sempre que uma DDL mudar.
2. **Senha da role `radar_app`.** A DDL cria a role sem senha. Defina-a à mão no SQL Editor do Supabase (`ALTER ROLE radar_app PASSWORD '...'`). Ela nunca vai para o repositório.
3. **GitHub.** Em *Settings → Secrets and variables → Actions*, crie `SUPABASE_DB_URL` e, para o resumo por IA, `GROQ_API_KEY` (opcional: sem ela o pipeline pula o resumo).
4. **App.** Siga [Criar ou recriar o app](#criar-ou-recriar-o-app).

As duas connection strings usam o **pooler do Supabase em modo session** (porta 5432, IPv4). A conexão direta é só IPv6, e os runners do GitHub não têm IPv6.

## Disparar o pipeline
A agenda roda sozinha (`spec.md` §7): BCB em dias úteis, IBGE às segundas. O GitHub costuma atrasar o disparo em várias horas (#140), e isso não é falha.

| Quero | Comando |
|---|---|
| Rodar o BCB incremental | `gh workflow run bcb.yml` |
| Rodar o IBGE incremental | `gh workflow run ibge.yml` |
| Refazer a coleta inteira (revisão antiga da fonte) | `gh workflow run ibge.yml -f fonte=todas -f full=true` |
| Refazer silver e gold depois de mudar uma regra, sem chamar as APIs | `gh workflow run bcb.yml -f sem_coleta=true` |
| Ver as últimas execuções | `gh run list --workflow bcb.yml --limit 5` |

Os dois pipelines nunca rodam juntos: o segundo espera o primeiro. O resultado de cada execução (linhas, nulos, falhas e checagens) está na página **Status** do app.

## Avisos
O `avisos.yml` abre uma issue atribuída ao dono do repositório. Enquanto a issue do mesmo título estiver aberta, o aviso repetido vira comentário nela; por isso, **feche-a quando resolver**. Só contam as issues abertas pelo `github-actions[bot]`, porque o repositório é público.

| Título da issue | O que aconteceu | O que fazer |
|---|---|---|
| `Falha no Pipeline BCB` / `Pipeline IBGE` | O workflow terminou com qualquer conclusão diferente de `success`, inclusive timeout e cancelamento | Abrir o link, ver o passo que falhou, corrigir e disparar de novo. O app segue com a gold anterior |
| `Execução parcial no <workflow>` | O workflow ficou verde, mas uma partição ou série falhou na coleta, ou uma checagem bloqueante reprovou | O motivo de cada falha de coleta está no log da execução (`Falha de coleta em …`). As checagens reprovadas estão na página Status, que pode levar até 1 hora para mostrar a execução nova, por causa do cache. Partição isolada costuma voltar na execução seguinte: se ela terminar em `sucesso`, fechar a issue |
| `Falha no Conferir app publicado` | Uma das 7 páginas do link público não abriu direito | Ver [Uma página falhou](#uma-página-falhou) |
| `A agenda do pipeline pode ser desativada por inatividade` | 45 dias sem commit na `main`; com 60, o GitHub desativa os workflows agendados | Fazer um commit na `main`. Se já desativou: `gh workflow enable bcb.yml`, e o mesmo com `ibge.yml`, `conferir_app.yml` e `avisos.yml` |

Não crie um workflow de keep-alive: ele fabrica atividade para contornar a regra, e o GitHub já desativou o repositório de uma action popular para isso (`gautamkrishnar/keepalive-workflow`).

### Testar os avisos
O `avisos.yml` que roda é sempre o da `main`.
- **Inatividade:** `gh workflow run avisos.yml -f dias=0`.
- **Falha:** `gh workflow run conferir_app.yml -f url=https://radar-expansao-nao-existe.streamlit.app`. Ou dispare o `bcb.yml` numa branch descartável em que o pipeline termina com `exit 1` antes de tocar no banco.
- **Parcial:** numa branch descartável, troque o passo "Rodar o pipeline" por `echo "status=parcial" >> "$GITHUB_OUTPUT"` e dispare o `bcb.yml`.

Feche as issues de teste no fim.

## App publicado
Link: https://expansion-radar.streamlit.app. Todo push na `main` republica o app.

### Criar ou recriar o app
1. Em https://share.streamlit.io, crie o app a partir do repositório, com branch `main`, arquivo principal `src/app/main.py` e Python 3.12. Ao recriar, use a mesma URL.
2. Em *App settings → Secrets*, cole só a string da role somente leitura, em TOML: `SUPABASE_DB_URL_APP = "postgresql://..."`. O app é público: nunca ponha ali a `SUPABASE_DB_URL` do pipeline.
3. Rode `gh workflow run conferir_app.yml` e confira as 7 páginas.

### Conferência automática
O `conferir_app.yml` roda depois de push na `main` que mexa no app (`src/app/**`, `src/config.py`, `src/criterios.py`, `src/db.py`, `requirements*.txt` ou o próprio verificador), toda quarta e pelo `workflow_dispatch`.
- Espera 5 minutos depois do push, porque o Streamlit Cloud não informa o commit que está no ar. Se o deploy demorar mais, a conferência vê a versão anterior e pode passar; a rodada de quarta é a segunda chance.
- Acorda o app se ele estiver hibernado e visita as 7 páginas, com 60 s e uma segunda tentativa em cada uma. Se o app não responder em 5 minutos, para ali.

### Uma página falhou
1. Abra a execução pelo link da issue e veja a página e o erro no passo "Conferir as páginas".
2. Se for `AttributeError` ou `ImportError` de um módulo de `src/`, é o módulo antigo na memória (#108), que o `src/app/recarga.py` deveria ter descartado (#158). Apague o app e [recrie-o](#criar-ou-recriar-o-app): o *Reboot app* não resolveu quando o erro apareceu.
3. Rode de novo (`gh workflow run conferir_app.yml`) e, com tudo verde, feche a issue.

## Atualizar dependências
O Dependabot abre PRs semanais para as bibliotecas e as actions, e o `ci.yml` valida cada um. O `ruff` fica fora: a versão também está no `ruff.toml`, então suba as duas juntas.

Os `requirements*.txt` são gerados. Para mudar uma biblioteca, edite o `.in` e recompile **nesta ordem**, porque o `requirements.in` parte do `requirements-pipeline.txt`:
```bash
uv pip compile --universal --python-version 3.12 requirements-pipeline.in -o requirements-pipeline.txt
uv pip compile --universal --python-version 3.12 requirements.in -o requirements.txt
```
Com `--upgrade`, as versões sobem.

As actions são fixadas pelo SHA, com a versão em comentário, porque uma tag pode ser movida para outro código. Para achar o SHA de uma versão: `gh api repos/actions/<action>/commits/<tag> --jq .sha`.

O Postgres do `ci.yml` é o do `compose.yaml`; para mudar a versão, edite só lá. Os registros públicos às vezes recusam o download nos runners do GitHub (`429`, `Data limit exceeded`), então o passo "Subir o banco de teste" tenta o ECR público, o `mirror.gcr.io` e o Docker Hub, em três rodadas. Se todos recusarem, o job falha com "Nenhum registro entregou": espere alguns minutos e rode de novo com `gh run rerun <id> --failed`.

## Riscos de operação
| Risco | Impacto | O que protege e o que fazer |
|---|---|---|
| O projeto gratuito do Supabase é pausado após 7 dias sem atividade | Dashboard sem banco | O cron diário do BCB o mantém ativo. Se pausar, reative-o no painel do Supabase |
| O GitHub desativa o cron após 60 dias sem atividade no repositório | O pipeline para | Aviso por issue aos 45 dias e alerta de frescor (mais de 7 dias) no dashboard. Reative os workflows (ver [Avisos](#avisos)) |
| O app hiberna sem acessos | O primeiro acesso demora e mostra "get this app back up" | Abra o link antes de qualquer apresentação. Os dados não são afetados |
| O Streamlit Cloud mantém um módulo antigo depois de um push (#108) | Página quebra com `AttributeError` | O `recarga.py` descarta os módulos antigos e o `conferir_app.yml` confere as páginas. Se quebrar, [recrie o app](#uma-página-falhou) |
| O banco se aproxima dos 500 MB do plano gratuito | O Supabase pode passar o banco para somente leitura | A página Status avisa a partir de 80%. A bronze é append-only: não apague linhas para abrir espaço sem decidir isso antes |
