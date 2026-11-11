# 🎬 Automação Notion + IMDb

Mantém atualizadas automaticamente as suas bases de **Filmes** e **Séries** no
[Notion](https://www.notion.so/), preenchendo nota, ano, duração, gêneros,
diretores, temporadas, episódios e mais — a partir do CSV exportado do
[IMDb](https://www.imdb.com/) e da API do [TMDB](https://www.themoviedb.org/).

> **Nunca usou nada parecido?** Sem problema. Este guia foi escrito passo a passo,
> do zero, sem assumir conhecimento técnico. Siga as seções na ordem.

---

## 🧭 Como funciona (em 1 minuto)

1. Você mantém no Notion duas tabelas (uma de filmes, outra de séries). Cada linha
   tem o **link do IMDb** do título.
2. Você exporta a sua lista do IMDb num arquivo **`.csv`** (é só baixar: o script
   traz o arquivo sozinho da pasta **Downloads** para a pasta do projeto).
3. Você roda um script. Ele lê o CSV, encontra cada título no Notion (pelo link) e
   **preenche as colunas automaticamente**.
4. Nas próximas vezes, ele atualiza **só o que mudou** — então é bem rápido. E o que
   você **tirou da lista** no IMDb sai do Notion também (vai para a lixeira, com
   confirmação).

A "fonte da verdade" dos dados é **sempre a sua lista do IMDb** (o CSV exportado). A
**nota** vem dos arquivos públicos oficiais do IMDb (atualizados toda semana, mesmo
sem export novo), e o TMDB entra só para o que o IMDb não fornece (temporadas e
episódios já exibidos e o ano de encerramento das séries).

---

## ✅ Antes de começar, você vai precisar de

- [ ] **Python 3.10 ou superior** instalado ([download](https://www.python.org/downloads/) —
      no Windows, marque a opção **"Add Python to PATH"** durante a instalação).
- [ ] Uma conta no **Notion**.
- [ ] Uma conta no **TMDB** (gratuita) — usada pelas séries.
- [ ] Cerca de **15 minutos** para a configuração inicial (só na primeira vez).

---

## 📚 Índice

1. [Instalação](#1-instalação)
2. [Configurar o Notion](#2-configurar-o-notion)
3. [Obter a chave do TMDB](#3-obter-a-chave-do-tmdb)
4. [Preencher o arquivo `.env`](#4-preencher-o-arquivo-env)
5. [Exportar o CSV do IMDb](#5-exportar-o-csv-do-imdb)
6. [Rodar os scripts](#6-rodar-os-scripts)
7. [Sincronizar com a sua lista (novos, removidos, trocas de ID)](#-sincronizar-com-a-sua-lista-passo-1)
8. [Status automático](#-status-automático-assistido--não-assistido)
9. [Entendendo os scripts](#-entendendo-os-scripts)
10. [Estrutura do projeto](#-estrutura-do-projeto)
11. [Solução de problemas](#-solução-de-problemas)
12. [Bypass manual](#-bypass-manual-correções-pontuais)

---

## 1. Instalação

Abra o terminal (no Windows, use o **PowerShell**) **na pasta do projeto** e rode,
um comando por vez:

```bash
# 1. Crie um ambiente virtual (uma "caixinha" isolada para as dependências)
python -m venv .venv

# 2. Ative o ambiente
#    Windows (PowerShell):
.venv\Scripts\Activate.ps1
#    Linux / macOS:
source .venv/bin/activate

# 3. Instale as dependências do projeto
pip install -r requirements.txt
```

> ✔️ **Como sei que deu certo?** Após ativar o ambiente, o início da linha do
> terminal passa a mostrar `(.venv)`. Você só precisa **ativar o ambiente** (passo 2)
> nas próximas vezes que for usar — os passos 1 e 3 são só na primeira vez.

---

## 2. Configurar o Notion

São quatro pequenas tarefas: **(2.1)** criar uma integração, **(2.2)** montar as
tabelas, **(2.3)** conectar a integração às tabelas e **(2.4)** copiar os IDs.

### 2.1 — Criar a integração (gera o seu "token")

A integração é o "crachá" que dá ao script permissão para escrever no seu Notion.

1. Acesse **https://www.notion.so/my-integrations**.
2. Clique em **➕ New integration** (Nova integração).
3. Dê um nome (ex.: `Automação IMDb`), escolha o seu workspace e clique em **Save**.
4. Na tela seguinte, copie o **Internal Integration Secret** (Segredo interno).
   - É um texto longo começando com `ntn_` ou `secret_`.
   - **Guarde-o** — será o valor de `NOTION_TOKEN` mais adiante.

### 2.2 — Montar as tabelas (bases de dados)

Você vai criar **duas bases de dados** no Notion: uma para filmes e outra para séries.
No Notion, "base de dados" é simplesmente uma **tabela**. Siga os passos abaixo para
cada uma.

#### a) Criar a tabela

1. No Notion, crie uma **página nova** (botão **+ New page**, na barra lateral).
2. Dê um nome à página (ex.: `Filmes`).
3. No corpo da página, digite `/` e escolha **Table - Full page**
   (em português, **Tabela - Página inteira**). Pronto: você tem uma tabela vazia.

> Uma tabela nova já vem com duas colunas de exemplo (geralmente `Name` e `Tags`).
> Você vai **renomear/ajustar** essas e **adicionar** as demais nos próximos passos.

#### b) Configurar a coluna de título

Toda tabela tem **uma** coluna especial do tipo **Title** (Título) — ela não pode ser
apagada, só renomeada. Clique no cabeçalho da coluna `Name` e renomeie para:

- **`Título do Filme`** (na base de filmes) ou **`Título da Série`** (na base de séries).

#### c) Adicionar as demais colunas

Para cada coluna da lista abaixo: clique no **`+`** à direita dos cabeçalhos
(**+ New property** / **+ Nova propriedade**), digite o **nome exato** e escolha o
**tipo** indicado.

> ⚠️ **Os nomes precisam ser idênticos** aos da tabela (com acentos e maiúsculas
> exatamente como mostrado) — é assim que o script encontra cada campo. Se uma coluna
> já existir com outro nome, basta renomeá-la.

**Base de FILMES**

| Nome da coluna (exato) | Tipo no Notion | O que guarda |
|---|---|---|
| `Título do Filme` | Title (Título) | Nome do filme |
| `URL` | URL | Link do filme no IMDb (ver nota abaixo) |
| `IMDb` | Number (Número) | Nota do IMDb |
| `Ano` | Number | Ano de lançamento |
| `Duração` | Number | Duração em minutos |
| `Gêneros` | Multi-select (Multisseleção) | Gêneros (uma ou várias tags) |
| `Diretores` | Multi-select | Diretor(es) |
| `Título Original` | Text (Texto) | Título no idioma original |
| `Status` | Status | Assistido / não assistido (ver nota abaixo) |

**Base de SÉRIES**

| Nome da coluna (exato) | Tipo no Notion | O que guarda |
|---|---|---|
| `Título da Série` | Title | Nome da série |
| `URL` | URL | Link da série no IMDb (ver nota abaixo) |
| `Categoria` | Select (Seleção) | `Série` ou `Minissérie` |
| `Gêneros` | Multi-select | Gêneros (uma ou várias tags) |
| `IMDb` | Number | Nota do IMDb |
| `Ano de Início` | Number | Ano da 1ª temporada |
| `Ano de Fim` | Number | Ano de encerramento (só se já terminou) |
| `Temporadas` | Number | Total de temporadas |
| `Episódios` | Number | Total de episódios |
| `Título Original` | Text | Título no idioma original |
| `Status` | Status | Em que ponto você está (ver nota abaixo) |

#### A coluna `Status` e suas opções

`Status` é uma propriedade do **tipo Status** do Notion (com os grupos *A fazer /
Em andamento / Concluídos*). **Diferente de Select/Multi-select, as opções de um
Status NÃO podem ser criadas pela API** — então você precisa criá-las uma vez, à mão,
no Notion. Crie exatamente estas opções:

**Filmes:** `Não Assistido` · `Reassistir` · `Na Fila` · `Assistido`
**Séries:** `Não Assistido` · `Assistindo` · `Na Fila` · `Última Temporada Assistida` · `Assistido`

Como o script decide o `Status` está explicado na seção
[Status automático](#-status-automático-assistido--não-assistido).

#### Notas importantes

- 💡 **A coluna `URL` é a chave de tudo.** Ela deve conter o link do título no IMDb,
  por exemplo `https://www.imdb.com/title/tt0903747/`. O script lê o código `tt…`
  desse link para casar a linha do Notion com a linha do CSV. **Sem o link, a linha é
  ignorada.** Você não precisa preencher nada: os itens entram pela sua lista do IMDb.
  ⚠️ Não crie linhas à mão no Notion — um título que não está na sua lista do IMDb é
  tratado como "saiu da lista" e oferecido para a lixeira. Adicione-o na lista do IMDb.
- 🏷️ **Select e Multi-select:** você **não** precisa criar as opções (tags) à mão.
  O script cria automaticamente as tags de `Gêneros`, `Diretores` e `Categoria`
  conforme vai escrevendo.
- 🔢 **Number:** o script grava o número puro. Se quiser exibir casas decimais (ex.:
  na nota `IMDb`), ajuste isso nas opções da coluna no Notion — não afeta o script.
- 🔁 **Pode reaproveitar tabelas que você já tem.** Não precisa começar do zero: basta
  garantir que as colunas existam com **estes nomes e tipos** (renomeie as que diferirem).

### 2.3 — Conectar a integração às tabelas

Mesmo tendo o token, a integração ainda **não enxerga** suas tabelas até você
liberá-las explicitamente. Para cada uma das duas bases:

1. Abra a base no Notion.
2. Clique em **•••** (três pontos, canto superior direito).
3. Vá em **Connections** (Conexões) → **Connect to** e selecione a integração que
   você criou (ex.: `Automação IMDb`).

> ⚠️ **Esqueceu deste passo?** É a causa nº 1 de erro. Sem conectar, o script recebe
> "não localizado / sem permissão" mesmo com o token correto.

### 2.4 — Copiar os IDs das bases

Cada base tem um identificador único na sua URL. Abra a base no navegador e olhe o endereço:

```
https://www.notion.so/SEU_WORKSPACE/<ESTE_PEDAÇO_DE_32_CARACTERES>?v=...
                                     └────────── é o ID da base ──────────┘
```

- O ID são os **32 caracteres** logo após a última barra `/` e **antes** do `?v=`.
- Anote o da base de **filmes** (vira `NOTION_DB_MOVIES`) e o da base de **séries**
  (vira `NOTION_DB_SERIES`).

---

## 3. Obter a chave do TMDB

1. Crie uma conta gratuita em **https://www.themoviedb.org/**.
2. Acesse **https://www.themoviedb.org/settings/api**.
3. Solicite uma chave de uso pessoal (**Developer**) e copie a **API Key (v3 auth)**.
   - Esse será o valor de `TMDB_API_KEY`.

---

## 4. Preencher o arquivo `.env`

O `.env` é onde ficam as suas chaves secretas. Há um modelo pronto (`.env.example`).

1. Faça uma cópia do modelo com o nome `.env`:
   ```bash
   cp .env.example .env
   ```
   (No Windows, se preferir, copie e cole o arquivo e renomeie para `.env`.)
2. Abra o `.env` em qualquer editor de texto e cole os valores que você coletou:

   ```dotenv
   NOTION_TOKEN=ntn_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   NOTION_DB_MOVIES=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   NOTION_DB_SERIES=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   TMDB_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   ```

> 🔒 O `.env` **nunca** é enviado ao Git (já está protegido no `.gitignore`).
> Não compartilhe esse arquivo com ninguém.

---

## 5. Exportar o CSV do IMDb

Os scripts de filmes e séries leem os dados de um arquivo `.csv` exportado do IMDb.
Use **sempre a mesma lista** (a que reúne tudo o que você acompanha — filmes e séries,
avaliados ou não):

1. Faça login no **https://www.imdb.com/** e abra a sua lista.
2. Clique no menu **•••** e escolha **Exportar** (Export).
3. O export é preparado em segundo plano. Quando ficar pronto, abra a página
   **Seus exports** (Your exports) e clique para **baixar** o arquivo — o nome é uma
   sequência aleatória, como `0f65bef4-37cd-4333-bde7-50d6c610825d.csv`.
4. **Pronto.** Na próxima execução, o script **traz o arquivo sozinho da pasta
   Downloads** para a pasta `data/` do projeto (se preferir, você mesmo pode salvá-lo
   direto em `data/`):
   ```
   📥 Export da sua lista trazido da pasta Downloads: 0f65bef4-….csv → data/
   ✔️  CSV mais recente detectado: 'data\0f65bef4-….csv' (modificado em 24/10/2026 19:38)
   ```

> 🔎 **Como ele sabe que é a sua lista?** Só é trazido de Downloads um export de
> **lista** do IMDb, mais novo que o último de `data/`, e que contenha pelo menos
> metade dos títulos do export anterior. Um export de outra lista (ou o de
> "Your Ratings") fica onde está e o script avisa. Para desligar a importação
> automática, mude `IMPORTAR_DE_DOWNLOADS` para `False` em `core/csv_loader.py`.
>
> 💡 O mesmo CSV traz filmes **e** séries. Cada script aproveita só as linhas que lhe
> interessam, então não é preciso separar.
>
> 🗂️ Manter o histórico na pasta `data/` é proposital: serve de backup e permite
> reprocessar um estado anterior se precisar. Os arquivos não vão para o Git.
>
> 🛑 O script **confere o cabeçalho** do CSV antes de usar: se não for um export do
> IMDb (ou faltar alguma coluna usada), ele para sem gravar nada no Notion.

---

## 6. Rodar os scripts

Com o ambiente ativo (lembra do `(.venv)`?), o `.env` preenchido e o CSV na pasta:

```bash
python atualizar_filmes_csv.py     # Filmes (principal)
python atualizar_series.py         # Séries
```

### ⚡ Atalho: tudo de uma vez

Dê **duplo clique em `Sincronizar.bat`** (na pasta do projeto) ou rode no terminal:

```bash
python sincronizar.py                     # filmes + séries de uma vez
python sincronizar.py --remocoes manter   # idem, mas nunca manda nada para a lixeira
python sincronizar.py --sempre            # roda tudo mesmo sem nada novo
```

Ele traz o export novo da pasta Downloads, adiciona os itens novos, religa trocas de
ID, manda para a lixeira o que saiu da lista e atualiza tudo no modo COMPLETA. A única
pergunta aparece quando **mais de 10** títulos saem da lista de uma vez: aí ele pede que
você digite `ARQUIVAR` (rodando sem terminal, nada é removido, e o log e a notificação
avisam). Ele só roda o que precisa: export novo ou notas do IMDb atualizadas → filmes e
séries; alguma série com dados do TMDB vencidos → só séries; nada disso → encerra na
hora, sem chamar o Notion. Ao fim, mostra uma **notificação do Windows** com o resumo (só
quando algo mudou ou precisa da sua atenção — inclusive quando seu export tem mais de 14
dias). Cada script também aceita `--nao-assistido` (com `--atualizacao`, `--novos`,
`--remocoes`); sem flags, o menu interativo continua igual.

**Só roda quando você manda** — não há agendamento. O fluxo é: exportar e baixar a lista
no IMDb → duplo clique em `Sincronizar.bat` → ler o resumo (a janela espera você
apertar uma tecla). Evite editar as bases no Notion durante a execução (de 1 a 5
minutos): o script só grava as colunas que mudaram, mas, se você mexer na mesma coluna
do mesmo título nesse meio-tempo, fica valendo o que o script gravar.

### Passo a passo (modo interativo)

Os scripts seguem o **mesmo fluxo**, em três passos:

**Passo 1 — Sincronizar com a sua lista** (só nos scripts que usam CSV)

O script compara o CSV com o Notion e cuida das diferenças de **lista** (ver
[Sincronizar com a sua lista](#-sincronizar-com-a-sua-lista-passo-1)):
religa as páginas cujo código o IMDb trocou, oferece mandar para a lixeira o que você
**tirou** da lista e oferece adicionar o que você **incluiu**. Sem diferenças, segue
direto para os próximos passos.

**Passo 2 — Tipo de atualização** (dos itens já existentes)

| Opção | O que atualiza |
|---|---|
| **COMPLETA** | Tudo: títulos, gêneros, diretores, números **e o `Status`**. |
| **PARCIAL** | Só os campos numéricos (nota, ano, duração / temporadas, episódios, anos). |
| **STATUS** | **Apenas a coluna `Status`** (ver [Status automático](#-status-automático-assistido--não-assistido)). |

**Passo 3 — Como processar a fila**

| Opção | Quando usar |
|---|---|
| **Toda a base (contínuo)** | O caso normal: processa tudo de uma vez. |
| **Toda a base (em blocos)** | Faz uma pausa a cada N itens (de 1 a 100) e pede confirmação para seguir. |
| **Lista específica** | Você digita só os códigos `tt…` que quer atualizar. |

Ao final, aparece um **relatório**: quantos foram atualizados, quantos já estavam em
dia (pulados), **a lista dos itens atualizados com o que mudou** (ex.: `Nota: 7.8 → 8.3`),
avisos e o detalhe das falhas (com o código `tt…` de cada item). O registro **completo**
de cada execução também é salvo em um arquivo na pasta `logs/` (ex.:
`logs/filmes_2026-06-23_214500.txt`) — incluindo o CSV usado, os itens **adicionados**,
**religados** e **removidos** (Passo 1) e os **atualizados** (Passos 2-3) — assim você
não perde nada quando o terminal rola. Mesmo se a execução for interrompida no meio
(queda de internet, `Ctrl+C`), o log do que já foi feito é salvo.

> ⚡ **Por que a 2ª vez é tão mais rápida?** O script compara cada título com o que já
> está no Notion e **só escreve o que mudou**. Numa base já sincronizada, quase tudo é
> pulado em segundos.

---

## 🔄 Sincronizar com a sua lista (Passo 1)

Logo ao iniciar, o script compara o CSV com a sua base do Notion (numa única leitura)
e trata, nesta ordem, três situações.

### 🔁 Troca de ID no IMDb (automático)

De vez em quando o IMDb **funde cadastros duplicados** e o código `tt…` de um título
muda (caso real: *Batem à Porta* passou de `tt15679400` para `tt8272064`). Para o
script, isso parecia "saiu um, entrou outro" — e criava uma duplicata, deixando órfã a
página antiga com o `Status`/`Tag` que você tinha marcado à mão.

Agora ele reconhece a troca (mesmo título — traduzido ou original — e mesmo ano, de
forma inequívoca) e **religa a página antiga ao novo código**: só a `URL` muda, nada se
perde. Se a duplicata já existir, a página **mais antiga** é a mantida e a cópia vai
para a lixeira (com a sua confirmação, como abaixo). Casos ambíguos não são tocados:
aparecem numa lista "❓ confira à mão".

### 🗑️ Itens que você tirou da lista (com confirmação)

O que está no Notion mas **não está mais na sua lista** do IMDb é mostrado e, se você
confirmar, vai para a **lixeira do Notion** — de onde dá para restaurar. Antes, uma
cópia das propriedades de cada página (título, notas, `Status`, `Tag`…) é salva em
`data/backup_remocoes/`. Se depois você **colocar o título de volta** na lista, a página
é **restaurada da lixeira** com tudo o que tinha, em vez de ser criada de novo.

```
🗑️  2 item(ns) saíram da sua lista do IMDb:
   - O Pianista (2002) — Status: Não Assistido [tt0253474]
   - A Lista de Schindler (1993) — Status: Não Assistido [tt0108052]
Mover 2 página(s) para a lixeira do Notion? (S/N):
```

Travas contra um CSV errado (outra lista, export de "Your Ratings", arquivo incompleto):

- **mais de 10** páginas de uma vez: é preciso digitar `ARQUIVAR` para confirmar;
- **mais de 25% da base** de uma vez: nada é removido — o script avisa que o CSV parece
  errado e segue só com a atualização.

Se você responder **N**, nada sai do Notion; esses itens aparecem como "Ignorados (fora
da lista)" no relatório, sem contar como falha.

> Um título só "sai da lista" se não estiver no CSV em **nenhum** tipo: se o IMDb
> reclassificar um filme como minissérie, por exemplo, ele não é removido.

### ➕ Itens novos

Se encontrar filmes/séries que estão no CSV **mas ainda não existem no Notion**, ele
avisa e pergunta se você quer adicioná-los — assim você não precisa cadastrar o nome e
a URL à mão:

```
🆕 Encontrei 8 filme(s) novo(s) no CSV.
Deseja revisá-los para adicionar agora? (S/N): S

[1/8] Duna: Parte Dois (2024) — Filme
Adicionar ao Notion? [S]im / [N]ão / [T]odos / [C]ancelar:
```

Se você responder **N** à primeira pergunta (ou se não houver itens novos), o script
segue direto para a atualização (Passos 2 e 3).

- **S** adiciona só este item · **N** pula · **T** adiciona todos os restantes sem
  perguntar · **C** cancela o restante.
- Os itens são criados **já preenchidos** (título, nota, gêneros, URL etc.) — você não
  precisa digitar nada.
- O script de filmes só oferece filmes; o de séries, só séries. Títulos que não são
  nem uma coisa nem outra (episódio avulso, jogo, podcast, clipe) ficam de fora, com
  um aviso no início.
- Uma série que o TMDB não conhece é criada mesmo assim, com os dados do CSV
  (temporadas/episódios entram quando o TMDB passar a tê-la).
- 🎨 Os novos itens **herdam o ícone** de uma página já existente na base, mantendo o
  visual padronizado (funciona com os "Ícones" embutidos do Notion). Se a base estiver
  vazia, o item nasce sem ícone e passa a herdá-lo nas próximas sincronizações.

> 🛡️ **E os itens que eu não quero?** A confirmação item a item existe justamente
> para isso: basta responder **N**. E se um título que você removeu do Notion ainda
> aparece aqui, é porque ele continua na sua lista do IMDb — **remova-o da lista no
> IMDb**; no próximo export ele deixa de ser oferecido.

> ℹ️ **Resumo:** a sua lista do IMDb manda. Adicionou lá → é oferecido para entrar no
> Notion; tirou de lá → é oferecido para ir para a lixeira do Notion; o IMDb trocou o
> código → a página é religada sozinha.

---

## 👁️ Status automático (assistido / não assistido)

O script ajusta a coluna `Status` com base na sua **nota no IMDb**: se a coluna
"Your Rating" do CSV está preenchida, você assistiu ao título. Mas ele **nunca
sobrescreve um status que você marcou de propósito** (como `Reassistir`).

O `Status` é atualizado no modo **COMPLETA** (junto com o resto) ou no modo **STATUS**
(sozinho, sem mexer em mais nada). O modo **PARCIAL** não toca no `Status`.

**Filmes**

| Nota no IMDb | Status atual | Resultado |
|---|---|---|
| Tem nota | `Assistido` ou `Reassistir` | mantém |
| Tem nota | qualquer outro (`Não Assistido`, `Na Fila`, vazio) | → **`Assistido`** |
| Sem nota | `Não Assistido` ou `Na Fila` | mantém |
| Sem nota | qualquer outro (`Assistido`, `Reassistir`, vazio) | → **`Não Assistido`** |

**Séries** (protege também os estados "em andamento / em dia")

| Nota no IMDb | Status atual | Resultado |
|---|---|---|
| Tem nota | `Assistido`, `Assistindo` ou `Última Temporada Assistida` | mantém |
| Tem nota | `Não Assistido`, `Na Fila` ou vazio | → **`Assistido`** |
| Sem nota | `Não Assistido`, `Na Fila`, `Assistindo` ou `Última Temporada Assistida` | mantém |
| Sem nota | `Assistido` ou vazio | → **`Não Assistido`** |

> ⚠️ **Premissa importante:** isto assume que você **dá nota a tudo que assiste**.
> Um item marcado `Assistido` mas **sem** nota no IMDb seria rebaixado para
> `Não Assistido`. Se às vezes você assiste sem avaliar, dê a nota no IMDb antes de rodar.
>
> 🎬 Para um item recém-adicionado (sincronização), o status já nasce certo: com nota
> → `Assistido`; sem nota → `Não Assistido`.

---

## 🧩 Entendendo os scripts

| Script | Para quê | Fonte dos dados |
|---|---|---|
| **`sincronizar.py`** | Filmes **e** séries, sem perguntas (é o que o `Sincronizar.bat` roda) | os dois abaixo |
| **`atualizar_filmes_csv.py`** | Filmes (com menu) | CSV do IMDb + notas oficiais do IMDb |
| **`atualizar_series.py`** | Séries (com menu) | CSV do IMDb + notas oficiais do IMDb + TMDB |

**De onde vem cada dado**

- **Lista, títulos, gêneros, diretores, ano, duração, sua nota (→ Status):** o CSV do IMDb.
- **Nota do IMDb:** o arquivo público `title.ratings` dos *IMDb Non-Commercial Datasets*
  (≈9 MB, baixado no máximo 1 vez por semana para `data/imdb/`). Sem internet ou sem o
  arquivo, vale a nota do CSV.
- **Temporadas, episódios, ano de fim (séries):** o TMDB — contando só o que **já foi ao
  ar** (temporada anunciada não conta mais). Cada série guarda o código do TMDB e os dados
  em `data/cache_tmdb.json` e só é consultada de novo quando vence: semanalmente se está
  em exibição, a cada 90 dias se já acabou. Apagar esse arquivo força uma reconsulta geral.

**Arquivos locais (todos fora do Git)**

| Pasta / arquivo | O que guarda |
|---|---|
| `data/*.csv` | Seus exports do IMDb (ficam os 30 mais recentes) |
| `data/backup_notion/` | Cópia da base do Notion lida em cada execução (as 10 últimas de cada base) |
| `data/backup_remocoes/` | Cópia das páginas mandadas para a lixeira (nunca apagadas — servem para restaurar) |
| `data/cache_tmdb.json` · `data/imdb/` | Cache do TMDB e notas oficiais do IMDb |
| `logs/` | Um log por execução (ficam os 100 mais recentes de cada tipo). Um arquivo `…_EM_ANDAMENTO.txt` que sobrar indica uma execução encerrada à força — ele lista o que já tinha sido gravado. |

---

## 🗂️ Estrutura do projeto

```
notion-media-sync/
├── core/                      # Lógica compartilhada (cada arquivo, uma função)
│   ├── config.py             #   Credenciais do .env, validação e raiz do projeto
│   ├── notion.py             #   Cliente da API do Notion (+ retry), leitura de campos, lixeira
│   ├── tmdb.py               #   Cliente da API do TMDB (temporadas/episódios já exibidos)
│   ├── cache_tmdb.py         #   Cache local do TMDB por série
│   ├── imdb_dataset.py       #   Notas oficiais do IMDb (datasets públicos)
│   ├── csv_loader.py         #   Descoberta (inclusive em Downloads), validação e leitura do CSV
│   ├── reconciliacao.py      #   Itens que saíram da lista, trocas de ID, restaurar da lixeira
│   ├── bypass.py             #   Correções manuais (sobrescrita de dados) + validação
│   ├── status.py             #   Regra do Status (assistido / não assistido)
│   ├── diff.py               #   Registro das alterações (antigo → novo)
│   ├── log.py                #   Log de cada execução (+ diário em andamento)
│   ├── manutencao.py         #   Backup local da base e limpeza de arquivos antigos
│   ├── cli.py                #   Menu padronizado, modo sem perguntas e relatório
│   └── runner.py             #   Laço de processamento e PASSO 1 (comum a filmes e séries)
├── Sincronizar.bat            # Duplo clique: roda o sincronizar.py e espera você ler
├── sincronizar.py             # Comando único: filmes + séries
├── atualizar_filmes_csv.py    # Entrypoint: filmes
├── atualizar_series.py        # Entrypoint: séries
├── data/                      # Exports, backups e caches (ver tabela acima)
├── logs/                      # Logs de cada execução (gerados automaticamente)
├── requirements.txt
├── .env.example               # Modelo de configuração (copie para .env)
└── README.md
```

---

## 🩺 Solução de problemas

| Mensagem / sintoma | Causa provável e solução |
|---|---|
| `ERRO DE CONFIGURAÇÃO: variáveis ausentes` | Alguma variável do `.env` está vazia. Reveja a [seção 4](#4-preencher-o-arquivo-env). |
| `Nenhum arquivo .csv foi encontrado` | O export do IMDb não está na pasta `data/` (nem em Downloads). Veja a [seção 5](#5-exportar-o-csv-do-imdb). |
| `não parece um export de lista do IMDb` | O CSV mais recente não tem as colunas do IMDb. Exporte a lista de novo; nada foi gravado. |
| `parece ser OUTRA lista do IMDb — não foi importado` | Há em Downloads um export de outra lista. Se for mesmo a sua (mudou muito de uma vez), mova-o à mão para `data/`. |
| `TRAVA DE SEGURANÇA: N páginas sairiam de uma vez` | Muitos itens sumiram do CSV de uma vez — provável CSV errado ou incompleto. Nada foi removido; confira o export. |
| `Ignorados (fora da lista)` | Itens que saíram da lista do IMDb e você preferiu não remover (ou a trava barrou). Não é falha. |
| `não localizado no Notion` (lista específica) | O `tt…` não existe na base, **ou** a base não foi conectada à integração ([2.3](#23--conectar-a-integração-às-tabelas)). |
| `URL inválida no Notion` | A linha não tem um link do IMDb válido na coluna `URL`. |
| `não encontrada no TMDB` (aviso, séries) | O TMDB não conhece a série: o resto é atualizado pelo CSV e temporadas/episódios ficam como estão. Dá para fixá-los no [bypass](#-bypass-manual-correções-pontuais). |
| `TMDB indisponível` | Falha temporária do TMDB: o item não foi alterado. Rode de novo mais tarde. |
| Erro 401 / 404 / falha de escrita | Token errado, **ou** a base não foi compartilhada com a integração ([2.3](#23--conectar-a-integração-às-tabelas)). O motivo exato dado pelo Notion aparece entre parênteses. |
| `python` não é reconhecido (Windows) | O Python não foi adicionado ao PATH. Reinstale marcando **"Add Python to PATH"**. |
| Aborto após 10 falhas seguidas | Proteção automática. Confira credenciais e os nomes exatos das colunas ([2.2](#22--montar-as-tabelas-bases-de-dados)). |
| Restaurar algo que foi para a lixeira | No Notion, abra **Lixeira** (Trash) e restaure a página. Há também uma cópia em `data/backup_remocoes/`. |

---

## 🔒 Bypass manual (correções pontuais)

Quando o IMDb/TMDB traz um dado errado, você pode forçar o valor correto **sem editar
o CSV**. Todas as correções ficam centralizadas em **`core/bypass.py`**, que tem dois
dicionários — porque as colunas de filmes e de séries são diferentes:

```python
# core/bypass.py
BYPASS_FILMES = {
    "tt8781928": {"Duração": 86},
    "tt0381061": {"Título do Filme": "007 - Cassino Royale"},
}
BYPASS_SERIES = {
    "tt2802850": {"Ano de Fim": 2024},  # Fargo
}
```

- A chave externa é o **código IMDb** (ex.: `tt0381061`); as chaves internas são os
  **nomes das colunas** do Notion. O valor informado sobrescreve o que veio da fonte.
- `BYPASS_FILMES` vale para a base de filmes; `BYPASS_SERIES`, para a de séries.
  Elas valem mais que qualquer fonte (CSV, notas do IMDb, TMDB).
- Use em cada dicionário apenas as colunas daquela tabela — o próprio `core/bypass.py`
  lista as chaves válidas de cada um. Para `Gêneros`/`Diretores`, informe uma string
  separada por vírgulas (ex.: `"Ação, Comédia"`).
