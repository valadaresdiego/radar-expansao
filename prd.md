# PRD — Radar de Expansão (vertical: academias)

| Item | Valor |
|---|---|
| Produto | Radar de Expansão — Bússola Pública |
| Cliente piloto | Rede de academias de porte médio, em expansão para o interior |
| Status | Rascunho v1 |
| Última atualização | 2026-12-10 |
| Documentos relacionados | `spec.md` (especificação técnica), `Contexto.md` (descrição do desafio) |

## 1. Resumo
O Radar de Expansão é um sistema que coleta dados oficiais e gratuitos do IBGE e do Banco Central, organiza esses dados em um Lakehouse (bronze, silver, gold) e entrega, em um dashboard Streamlit, duas respostas para uma rede de academias:
1. **Onde abrir:** um ranking de municípios com maior potencial para uma nova unidade.
2. **Quando abrir:** um termômetro do cenário econômico que indica se o momento favorece expandir agora ou esperar.

O sistema se atualiza sozinho, sem intervenção manual.

## 2. Cliente e vertical
- **Quem contrata:** a Bússola Pública, consultoria de inteligência, que vende o Radar de Expansão como produto.
- **Cliente final (piloto):** uma rede de academias de **posicionamento intermediário**, com mensalidade média e público de classe média, que já opera em capitais e regiões metropolitanas e quer chegar a cidades médias do interior.
- **Vertical escolhida:** academias e fitness. É um negócio que depende de **volume de público próximo** (o aluno treina perto de casa ou do trabalho) e de **renda disponível** (mensalidade é gasto recorrente e discricionário). Por isso população e renda pesam de forma equilibrada no ranking.
- **Por que essa vertical funciona com dados públicos:** população, crescimento e PIB per capita por município são bons sinais de tamanho e poder de compra de um mercado local de academias. Juros, inflação e câmbio afetam diretamente o custo de abrir uma unidade (financiamento da obra, equipamentos importados) e o bolso do aluno.

## 3. Problema
Hoje a rede escolhe novas cidades **no achismo**: "aquela cidade parece estar crescendo", "um conhecido disse que lá tem movimento", "o concorrente abriu, então deve ser bom". Os dados para uma decisão objetiva existem, são públicos e estão disponíveis por API, mas a rede não tem engenharia de dados para usá-los:
- Os dados do IBGE chegam em JSON aninhado, com períodos e localidades misturados, valores ausentes como `-` ou `...`, e limite de volume por requisição.
- As fontes têm periodicidades diferentes: população e PIB são anuais, juros e câmbio são diários.
- Não existe histórico, modelo nem padrão. Cada análise recomeça do zero, em planilha.

**Custo de não resolver:** cada unidade aberta no lugar errado imobiliza capital em obra, equipamentos e contrato de aluguel de longo prazo, com retorno abaixo do esperado ou fechamento. Abrir no momento errado (juros e câmbio altos) encarece o investimento. Sem um critério explícito, a diretoria também não consegue comparar candidatos nem justificar a escolha a sócios e investidores.

## 4. Usuários
| Persona | O que precisa | Uso esperado |
|---|---|---|
| **Diretor(a) de expansão da rede** (principal) | Uma lista curta e defensável de cidades candidatas e uma leitura rápida do momento econômico | Consulta mensal e antes de cada reunião de planejamento |
| **Analista de expansão / BI da rede** | Ver os números por trás do ranking, filtrar por UF e porte, exportar a lista | Consulta semanal, prepara material para a diretoria |
| **Consultor(a) da Bússola Pública** | Apresentar o ranking ao cliente com transparência sobre critérios e fontes | Reuniões com o cliente |
| **Engenheiro(a) de dados da Bússola** (interno) | Saber se o pipeline rodou, com que dados e com que qualidade | Monitoramento contínuo |

## 5. Objetivos
**Do usuário (rede de academias)**
1. Chegar a uma lista de **5 municípios candidatos** para o próximo ano, com justificativa baseada em dados, em **menos de 5 minutos** de uso do dashboard.
2. Saber, em uma única tela, se o cenário macro **favorece expandir agora, com cautela ou esperar**, e por quê.
3. Responder as **11 perguntas norteadoras** (seção 6) sem planilha e sem consultar sites do IBGE ou do BCB.

**Do negócio (Bússola Pública)**
4. Ter um pipeline que **atualiza sozinho**, sem execução manual, com histórico preservado em camadas bronze, silver e gold.
5. Ter uma base reaproveitável para outras verticais (farmácia, alimentação) trocando só os pesos do ranking (ver P2).

## 6. Perguntas de negócio
O produto existe para responder estas perguntas. Cada uma deve ter uma tela, um gráfico ou uma tabela no dashboard.

**Sobre os municípios (IBGE)**
| # | Pergunta | Dado necessário |
|---|---|---|
| M1 | Quais são os 10 municípios mais populosos da UF selecionada? | População estimada mais recente |
| M2 | Quais municípios mais cresceram em população nos últimos anos? | Série de população (taxa de crescimento anual composta, em %) |
| M3 | Quais municípios têm o maior PIB per capita? | PIB dos Municípios + população |
| M4 | Quais cidades médias (100 a 500 mil habitantes) têm PIB per capita acima da média da UF? | População + PIB per capita + média da UF |
| M5 | Qual região do Brasil concentra mais municípios com PIB per capita alto? | PIB per capita de todos os municípios + região |

**Sobre o cenário econômico (Banco Central e IBGE)**
| # | Pergunta | Dado necessário |
|---|---|---|
| E1 | A Selic subiu ou caiu nos últimos 12 meses? Ficou mais caro financiar uma nova unidade? | Selic meta (diária) |
| E2 | A inflação (IPCA) está acelerando ou desacelerando? | IPCA mensal e acumulado em 12 meses |
| E3 | O dólar subiu? Isso encarece equipamentos importados? | Dólar, taxa de câmbio livre (diário, SGS 10813) |

**Combinando as duas fontes**
| # | Pergunta | Como o produto responde |
|---|---|---|
| C1 | Quais são os 10 municípios da UF com maior potencial para uma nova academia? | Ranking de potencial (seção 7) |
| C2 | Se eu tivesse que abrir 5 unidades no próximo ano, quais municípios seriam os melhores candidatos? | Top 5 do ranking, já com filtros de elegibilidade aplicados |
| C3 | O momento econômico favorece expandir agora ou esperar? | Termômetro de expansão (seção 8) |

## 7. Ranking de potencial de municípios
### 7.1 Elegibilidade (filtro antes do ranking)
- **Faixa de população padrão:** de 100 mil a 500 mil habitantes, ou seja, as cidades médias, que são o alvo de uma rede que sai das capitais rumo ao interior. O usuário pode alterar a faixa.
- **Recorte:** a UF selecionada (padrão: MG) ou Brasil inteiro.
- Municípios sem dado de população ou de PIB no ano de referência ficam de fora do ranking e aparecem em uma lista "sem dados suficientes".

### 7.2 Critérios e pesos (perfil intermediário)
| Critério | Indicador | Peso | Por que entra |
|---|---|---|---|
| **Tamanho de mercado** | População estimada mais recente | 30% | Academia depende de volume de alunos num raio curto. Mais gente significa mais alunos potenciais por unidade. |
| **Poder de compra** | PIB per capita do último ano disponível | 30% | Mensalidade é gasto discricionário. Renda maior sustenta o ticket de uma rede intermediária. |
| **Crescimento populacional** | Taxa de crescimento anual composta da população entre o Censo 2022 e a estimativa mais recente (hoje 2026), que têm a mesma base metodológica | 25% | Cidade que cresce traz demanda nova e menos concorrência estabelecida. Indica para onde o mercado vai, não só onde ele está. |
| **Dinamismo econômico** | Crescimento **real** do PIB per capita (deflacionado pelo IPCA do IBGE) nos últimos anos disponíveis | 15% | Separa cidades ricas mas estagnadas de cidades que estão enriquecendo. Também é o ponto em que as duas fontes se cruzam. |

### 7.3 Como o score é calculado
- Cada indicador é convertido em **percentil de 0 a 100 dentro do recorte selecionado**. Percentil é robusto a valores extremos, como cidades com PIB per capita inflado por mineração ou refinaria.
- **Score de potencial** = soma ponderada dos percentis, de 0 a 100.
- O ranking mostra, para cada município, o score total **e a contribuição de cada critério**, para o usuário entender por que a cidade está naquela posição.
- Os pesos padrão estão nesta seção. Ajuste de pesos pelo usuário é P1.

### 7.4 Limitações conhecidas
- **PIB per capita não é renda das famílias.** Municípios com grande indústria extrativa ou energética têm PIB per capita alto e renda local baixa. O percentil reduz o efeito, mas não elimina. Mitigação futura: renda domiciliar do Censo 2022 (P2).
- **Defasagem do PIB municipal:** o IBGE publica o PIB dos Municípios com cerca de 2 anos de atraso. O dashboard mostra o ano de referência de cada indicador.
- **Concorrência não é medida na v1.** Uma cidade bem ranqueada pode já estar saturada de academias. O ranking é um **filtro inicial**, não a decisão final. Visita de campo continua necessária.

## 8. Termômetro de expansão (momento econômico)
Indicadores nacionais, avaliados em separado do ranking. Cada um recebe um sinal **favorável**, **neutro** ou **desfavorável**:

| Indicador | Fonte | Regra (hipótese inicial, calibrar no spec) | Por que importa para a academia |
|---|---|---|---|
| Selic meta | BCB/SGS | Caiu ≥ 0,5 p.p. em 12 meses: favorável. Subiu ≥ 0,5 p.p.: desfavorável. Entre os dois: neutro. | Custo de financiar obra e equipamentos e de alavancar a expansão. |
| IPCA acumulado em 12 meses | IBGE (tabela 7060) | Caiu ≥ 0,25 p.p. em relação a 3 meses atrás e está em até 4,5% (teto da meta de inflação): favorável. Subiu ≥ 0,25 p.p.: desfavorável. Demais casos: neutro. | Inflação alta corrói a renda do aluno e pressiona custos (energia, aluguel, folha). |
| Dólar (câmbio livre) | BCB/SGS 10813 | Variação em 12 meses ≤ −5%: favorável. ≥ +10%: desfavorável. Entre os dois: neutro. | Esteiras, bikes e aparelhos de musculação têm forte componente importado. |

**Leitura consolidada:**
- 2 ou mais sinais favoráveis e nenhum desfavorável: **Expandir agora**.
- 2 ou mais sinais desfavoráveis: **Esperar**.
- Demais casos: **Expandir com cautela**.

O dashboard mostra o veredito, os três sinais e o gráfico dos últimos 24 meses de cada série. O termômetro **não altera** a ordem do ranking.

## 9. Histórias de usuário
**Diretor(a) de expansão**
- Como diretor(a) de expansão, quero ver os 5 municípios com maior potencial na minha UF para levar uma lista curta à reunião de planejamento anual.
- Como diretor(a) de expansão, quero um veredito claro ("expandir agora / com cautela / esperar") com o motivo, para decidir se antecipo ou adio o cronograma de aberturas.
- Como diretor(a) de expansão, quero ver por que uma cidade ficou bem posicionada (quanto vem de população, renda e crescimento), para defender a escolha diante dos sócios.

**Analista de expansão**
- Como analista, quero filtrar o ranking por UF e por faixa de população para analisar só as cidades que cabem no nosso modelo de unidade.
- Como analista, quero consultar os 10 municípios mais populosos, os que mais cresceram e os de maior PIB per capita para montar o diagnóstico de mercado de uma UF.
- Como analista, quero ver as cidades médias com PIB per capita acima da média da UF para achar mercados com renda e ainda pouco explorados.
- Como analista, quero comparar regiões do Brasil pela concentração de municípios com PIB per capita alto para sugerir a próxima região de expansão.
- Como analista, quero ver a evolução de Selic, IPCA e dólar nos últimos 12 a 24 meses para estimar o impacto no orçamento da nova unidade.
- Como analista, quero exportar o ranking filtrado em CSV para usar na apresentação e no estudo de viabilidade.

**Consultor(a) e engenharia da Bússola**
- Como consultor(a), quero ver o ano de referência e a fonte de cada indicador na tela para responder com segurança quando o cliente perguntar de onde vem o número.
- Como engenheiro(a) de dados, quero que o pipeline atualize sozinho e registre data, status e volume de cada execução, para saber se o dashboard está com dados frescos sem precisar rodar nada.

**Casos de borda**
- Como analista, quando um município não tem PIB ou população no ano de referência, quero que ele apareça como "sem dados suficientes" em vez de sumir ou receber nota zero.
- Como diretor(a), quando a última atualização falhou, quero ver um aviso com a data dos dados exibidos, em vez de números desatualizados sem alerta.
- Como analista, quando o filtro não retorna nenhum município (ex.: faixa de população muito estreita), quero uma mensagem explicando isso e sugerindo afrouxar o filtro.

## 10. Requisitos
### P0 — Obrigatórios (sem isso não entrega)
| ID | Requisito | Critérios de aceite |
|---|---|---|
| R1 | **Ingestão IBGE**: população (estimativas e Censo) e PIB dos Municípios para todos os municípios do cadastro do IBGE (5.571 em dez/2026), IPCA mensal do Brasil, mais o cadastro de municípios (UF e região) | Bronze guarda a resposta bruta da API com data de coleta. Requisições são particionadas para respeitar o limite de volume da API. Uma reexecução não duplica dados. |
| R2 | **Ingestão BCB**: Selic meta e câmbio do dólar (séries do SGS) com pelo menos 36 meses de histórico | Bronze guarda a resposta bruta. A carga incremental busca só o período novo. |
| R3 | **Camada silver**: dados limpos e tipados | `-`, `...` e similares viram nulo (nunca zero). Código do município do IBGE com 7 dígitos como chave. Uma linha por município e ano, ou por data e série. Contagem de nulos registrada por execução. |
| R4 | **Camada gold**: tabelas prontas para o dashboard | Tabela de indicadores por município (população, crescimento, PIB per capita, crescimento real, score e posição no ranking por UF e Brasil). Tabela do termômetro (sinais e veredito). |
| R5 | **Ranking de potencial** conforme a seção 7 | Para um mesmo dado de entrada, o ranking é sempre o mesmo. A soma das contribuições é igual ao score. Municípios fora da faixa ou sem dados não aparecem no ranking. |
| R6 | **Termômetro de expansão** conforme a seção 8 | Mostra o veredito e os três sinais com o valor que gerou cada um. |
| R7 | **Dashboard Streamlit** respondendo às 11 perguntas da seção 6 | Cada pergunta tem uma visualização identificável. Filtros de região, de UF (padrão MG) e de faixa de população. Explicação simples de como o ranking é calculado. Publicado no Streamlit Community Cloud com link público. Fonte e ano de referência visíveis em cada indicador. |
| R8 | **Atualização automática** | O pipeline roda em agenda sem ação humana (BCB pelo menos semanal, IBGE pelo menos mensal). Mecanismo: GitHub Actions cron, BCB em dias úteis e IBGE toda segunda-feira (`spec.md` §7). |
| R9 | **Observabilidade mínima** | Cada execução registra início, fim, status e linhas por camada. O dashboard mostra a data da última atualização bem-sucedida e alerta quando ela tem mais de 7 dias. |
| R10 | **Segredos e configuração** fora do código | Variáveis em `.env`, documentadas em `.env.example` (regra do `AGENTS.md`). |

### P1 — Desejáveis (logo após a v1)
| ID | Requisito | Critérios de aceite |
|---|---|---|
| R11 | Ajuste de pesos do ranking pelo usuário | Controles de peso que somam 100%. O ranking recalcula na hora. Botão "voltar ao padrão". |
| R12 | Exportar ranking filtrado em CSV | O CSV tem as mesmas colunas e a mesma ordem da tela. |
| R13 | Mapa da UF com municípios coloridos pelo score | O mapa reflete os mesmos filtros do ranking. |
| R14 | Ficha do município | Ao selecionar uma cidade: séries de população e PIB, posição em cada critério e comparação com a média da UF. |
| R15 | Resumo em linguagem natural gerado por IA (prompt versionado em `prompts/`) | O texto cita apenas números presentes na camada gold. |

### P2 — Futuro (orientam a arquitetura, mas não serão construídos agora)
- **Multivertical:** pesos e filtros por vertical (farmácia, alimentação) em configuração, sem mudar código.
- **Concorrência:** número de academias por município (ex.: CEMPRE/IBGE por CNAE 9313-1) como critério de saturação.
- **Renda domiciliar** do Censo 2022 no lugar ou ao lado do PIB per capita.
- **Multi-cliente:** perfis salvos por cliente da Bússola.

## 11. Fora de escopo (v1)
| Fora de escopo | Por quê |
|---|---|
| Escolha de bairro ou ponto comercial dentro do município | Exige dados georreferenciados e de fluxo que não vêm de IBGE e BCB. A v1 responde "qual cidade", não "qual esquina". |
| Estudo de viabilidade financeira (faturamento, payback) por unidade | Depende de dados internos da rede (ticket, custos, capex). O Radar indica candidatos, a viabilidade é a próxima etapa. |
| Mapeamento de concorrentes | Não está nas duas fontes definidas. Fica para P2. |
| Previsão (forecast) de Selic, IPCA ou dólar | O termômetro lê o cenário atual e a tendência recente. Projeção macro é outro produto. |
| Outras verticais e outros clientes | A v1 valida o modelo com academias. A arquitetura não deve impedir isso (P2). |
| Login, controle de acesso e hospedagem multiusuário | Projeto piloto. Pode ser revisto se virar produto comercial. |
| Fontes pagas ou não oficiais | A proposta do produto é usar só dados públicos e gratuitos. |

## 12. Métricas de sucesso
### Indicadores de entrega (verificáveis na entrega)
| Métrica | Meta |
|---|---|
| Cobertura das perguntas de negócio | 11 de 11 perguntas respondidas no dashboard |
| Cobertura de municípios na silver | 100% dos municípios do cadastro do IBGE presentes (5.571 em dez/2026). Nulos apenas onde a fonte não tem o dado, e contados. |
| Conferência com a fonte | Top 10 mais populosos de MG e Selic atual idênticos aos publicados nos sites do IBGE e do BCB |
| Tempo para chegar ao top 5 | ≤ 5 minutos para alguém que nunca viu o dashboard |
| Reprodutibilidade | Duas execuções com os mesmos dados de entrada produzem ranking idêntico |

### Indicadores de operação (primeiras 4 semanas após a entrega)
| Métrica | Meta | Meta ambiciosa |
|---|---|---|
| Execuções automáticas bem-sucedidas | ≥ 95% | 100% |
| Frescor dos dados do BCB no dashboard | ≤ 7 dias | ≤ 1 dia útil |
| Frescor dos dados do IBGE | Nova divulgação incorporada em ≤ 30 dias | ≤ 7 dias |
| Execuções manuais necessárias | 0 | 0 |

### Indicadores de resultado (longo prazo, fora do controle do projeto)
- A rede usa o ranking como ponto de partida para escolher as unidades do próximo ano: os 5 escolhidos estão entre os 20 primeiros do ranking.
- Unidades abertas em cidades do top 20 atingem o ponto de equilíbrio mais rápido que a média histórica da rede (medir 12 meses após a abertura).

## 13. Questões em aberto
| Questão | Quem responde | Bloqueia? |
|---|---|---|
| A faixa padrão de 100 a 500 mil habitantes é a certa para o modelo de unidade da rede? Capitais devem ser excluídas? | Cliente | Não. O padrão pode ser ajustado depois. |
| Os pesos 30/30/25/15 refletem a estratégia da rede intermediária? | Cliente + consultoria | Não. Ajustável, e R11 permite testar. |
| Os limiares do termômetro (0,5 p.p. de Selic, 0,10 p.p. de IPCA, −5% e +10% de dólar) são razoáveis? | Consultoria + dados | Resolvida (issue #23): conferidos no histórico desde 2019; Selic e dólar mantidos, IPCA ajustado para 0,25 p.p. Na issue #61, o IPCA só conta como favorável em até 4,5% (`spec.md` §5.6). |
| Como calcular o crescimento populacional entre as estimativas anuais e o Censo 2022, que têm metodologias diferentes? | Dados (`spec.md`) | Resolvida: taxa anual composta entre o Censo 2022 (tabela 4709) e a estimativa mais recente. As estimativas até 2021 partiam do Censo 2010 e ficam fora da conta (`spec.md` §5.2, ADR-4). |
| Quais tabelas do SIDRA e séries do SGS exatamente? (candidatas: 6579 e 9514 para população, 5938 para PIB, SGS 432, 433/13522 e 1) | Engenharia (`spec.md`) | Resolvida: o desafio fixa 6579, 5938, IPCA 7060 e SGS 432 e 10813 (`spec.md` §2, ADR-5). |
| Onde e como o pipeline roda sozinho (agendador, nuvem ou máquina local)? | Engenharia (`spec.md`) | Resolvida: GitHub Actions cron gravando no Supabase (Postgres); dashboard no Streamlit Community Cloud (`spec.md` §7, §9.4, §9.5, ADR-1 e ADR-6). |

## 14. Cronograma e fases
| Fase | Entrega | Requisitos |
|---|---|---|
| 1. Fundação de dados | Ingestão IBGE e BCB na bronze, com particionamento e idempotência | R1, R2, R10 |
| 2. Modelagem | Silver limpa e gold com indicadores, ranking e termômetro | R3, R4, R5, R6 |
| 3. Produto | Dashboard Streamlit com as 11 perguntas | R7 |
| 4. Operação | Agendamento automático e observabilidade | R8, R9 |
| 5. Refinos | Pesos ajustáveis, CSV, mapa, ficha do município, resumo por IA | R11 a R15 |

**Dependências externas:** disponibilidade das APIs do IBGE (SIDRA e Localidades) e do BCB (SGS). O calendário de divulgação do IBGE define quando chegam dados novos de população e PIB.

## 15. Glossário
- **Bronze / Silver / Gold:** camadas do Lakehouse. Bronze tem o dado bruto como veio da API. Silver tem o dado limpo e padronizado. Gold tem o dado pronto para a pergunta de negócio.
- **PIB per capita:** PIB do município dividido pela população.
- **Percentil:** posição relativa de 0 a 100. O percentil 80 significa estar acima de 80% dos municípios do recorte.
- **Selic meta:** taxa básica de juros definida pelo Copom.
- **Câmbio livre (SGS 10813):** taxa de câmbio do dólar americano no mercado livre, cotação de compra, publicada diariamente pelo BCB.
