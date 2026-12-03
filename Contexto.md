### **Descrição do Desafio**

Toda rede que cresce enfrenta a mesma pergunta: onde abrir a próxima unidade?

A farmácia que quer sair da capital. A academia que quer chegar ao interior. A franquia de alimentação que precisa escolher 5 cidades para o próximo ano. 

Na maioria das empresas, essa decisão é tomada no feeling. "Aquela cidade parece estar crescendo." "Um conhecido disse que lá tem movimento." "O concorrente abriu, então deve ser bom."

Só que os dados para responder essa pergunta existem. São públicos. São gratuitos. E estão disponíveis por API:

* O IBGE publica a população, PIB e indicadores de todos os 5.570 municípios do Brasil.  
* O Banco Central publica os juros, câmbio e inflação, atualizados diariamente.

O problema não é a falta de dados e sim a falta de engenharia de dados.

Quem consegue capturar essas fontes, organizar em camadas, cruzar as informações e entregar uma resposta clara para a pergunta de negócio tem uma vantagem absurda.

### **O Cenário**

Você continua na Bússola Pública, a consultoria de inteligência que você conheceu no Projeto 1\. Depois do sucesso do pipeline legislativo, o CEO te chama de novo:

"Temos um novo produto: o Radar de Expansão. Redes de varejo e serviços querem saber onde abrir as próximas unidades. Hoje eles decidem no achismo. Quero um sistema que puxe os dados oficiais do IBGE e do Banco Central, organize tudo, e entregue um ranking claro de municípios para cada cliente. E quero isso rodando sozinho."

Você assume e descobre o cenário:

* Os dados do IBGE vêm em JSON aninhado, com períodos e localidades misturados na mesma estrutura.  
* A API do IBGE tem limite de volume por requisição. Pedir muitos anos e várias variáveis para os 5.570 municípios numa chamada só derruba a resposta.  
* Valores ausentes chegam como "-" ou "..." no lugar de número.  
* Cada fonte tem uma periodicidade diferente: população e PIB são anuais, juros e câmbio são diários.  
* Nada está organizado. Não existe histórico, não existe modelo, não existe padrão.

É nesse ambiente que você vai operar.

### **A Missão**

Construir um Lakehouse com camadas bronze, silver e gold, alimentado por duas APIs públicas, construído com IA e entregue em um dashboard no Streamlit.  

### **Etapa 2: Exploração das APIs**

**API do IBGE (servicodados.ibge.gov.br):**

* Localidades (`/api/v1/localidades`): regiões, estados e municípios com seus códigos. É a base das suas dimensões.
* Agregados (`/api/v3/agregados`): os indicadores. Cada tabela tem um código, e você consulta por variável, período e localidade.

Dados mínimos obrigatórios do IBGE:

* População residente estimada por município (agregado 6579, variável 9324).
* PIB dos Municípios (agregado 5938, variável 37, valor em mil reais).
* IPCA mensal do Brasil (agregado 7060, variável 63).

Exemplo de chamada (população de todos os municípios de MG em 2024):
`https://servicodados.ibge.gov.br/api/v3/agregados/6579/periodos/2024/variaveis/9324?localidades=N6[N3[31]]`

Atenção a duas pegadinhas reais:

* A estimativa de população não existe para todos os anos (consulte `/api/v3/agregados/6579/periodos` para ver quais estão disponíveis).
* O PIB dos Municípios sai com cerca de dois anos de atraso. O ano mais recente não vai bater com o ano da população.

**API do Banco Central (api.bcb.gov.br):**

O padrão de chamada é sempre o mesmo:
`https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados?formato=json&dataInicial=dd/MM/aaaa&dataFinal=dd/MM/aaaa`

Dados mínimos obrigatórios do Banco Central:

* Meta da Selic (série 432).
* Taxa de câmbio do dólar (série 10813).

Atenção: para essas séries diárias, as datas são obrigatórias e cada chamada aceita no máximo 10 anos de intervalo. Sem data ou com intervalo maior, a API devolve erro.

Você pode adicionar outros indicadores das duas fontes se fizerem sentido para o cliente.

### **Etapa 3: Camada Bronze (dado bruto)**

Construa o script de ingestão em Python que:

* Faça as chamadas às duas APIs usando a biblioteca requests.
* Divida as chamadas grandes do IBGE em lotes (por exemplo, um ano ou um estado por vez) para não estourar o limite da API.
* Trate erros simples (try/except) para quando a API der timeout ou retornar erro.
* Salve a resposta exatamente como veio, sem nenhuma transformação, no schema bronze do banco.

Cada registro na bronze deve guardar:

* A resposta original (o JSON inteiro, em uma coluna do tipo jsonb).
* De qual fonte veio (IBGE ou BCB).
* Qual endpoint e quais parâmetros foram usados.
* A data e hora da ingestão.

A bronze é o seu cofre. Se qualquer coisa der errado nas camadas de cima, você recomeça daqui sem chamar a API de novo.

### **Etapa 4: Camada Silver (dado tratado)**

Transforme o JSON bruto em tabelas organizadas. Aqui entra tudo o que você aprendeu de Pandas e SQL:

* "Achate" o JSON aninhado do IBGE: cada linha deve ser uma combinação de localidade + período + valor.
* Converta os tipos: datas como data, valores como número.
* Troque os valores ausentes ("-", "...") por nulo.
* Padronize os códigos de município, estado e região para que as fontes se conectem.
* Remova registros duplicados.

Organize em um modelo estrela:

* Dimensões: regiões, estados, municípios, calendário.
* Fatos: indicadores municipais (população, PIB), indicadores macroeconômicos (Selic, câmbio, IPCA).

Na silver, o dado deixa de ser "o que a API mandou" e passa a ser "o que o negócio entende".

### **Etapa 5: Camada Gold (dado pronto para consumo)**

Crie as tabelas que respondem às perguntas do seu prd.md. Cada tabela da gold deve ter um propósito claro.

No mínimo:

* `gold.indicadores_municipio`: uma linha por município, com população, PIB, PIB per capita e crescimento da população.
* `gold.ranking_expansao`: o ranking de municípios para o seu cliente, com a nota de cada critério e a nota final. Os critérios e pesos são os que você definiu no prd.md.
* `gold.contexto_macro`: a evolução mensal de Selic, câmbio e IPCA, para mostrar o cenário econômico.

Se uma tabela da gold não responde nenhuma pergunta do prd.md, ela não deveria estar lá.

### **Etapa 6: Automação**

Monte um workflow que mantenha o Radar atualizado sem ninguém mexer:

* O workflow roda em um agendamento (por exemplo, toda segunda-feira).
* Verifica se existem dados novos nas APIs, comparando com o último período já salvo no banco.
* Busca apenas o que é novo e atualiza as três camadas.

### **Etapa 7: Dashboard no Streamlit**

Construa uma aplicação Streamlit que leia as tabelas da gold e mostre:

* O ranking de municípios para o seu cliente, com filtros por estado e região.
* Os indicadores de cada município (população, PIB, PIB per capita).
* O contexto macroeconômico (Selic, câmbio, IPCA ao longo do tempo).
* Uma explicação simples de como o ranking foi calculado.

Faça o deploy gratuito no Streamlit Cloud (https://streamlit.io/cloud) para ter um link público.

Pense no diretor de expansão do seu cliente abrindo esse link. Em 30 segundos ele precisa entender quais cidades priorizar e por quê.
