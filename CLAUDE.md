# Projeto: Notion Media Sync

## Objetivo final
Sistema unificado de rastreamento de mídias consumidas (Filmes, Séries, Livros, Jogos)
com o Notion como plataforma consolidada de consulta ("segundo cérebro"). Prioridade
absoluta: mínimo esforço manual recorrente. Simplicidade > completude. Custo zero.

## Arquitetura alvo (padrão unificado)
[Fonte com API] → normalizar → ID estável → diff contra Notion → gravar só o delta

- Um núcleo compartilhado (cliente Notion + lógica de delta + logging) — JÁ EXISTE (ver abaixo)
- Um adaptador por domínio: Trakt (filmes/séries), Hardcover (livros), Steam (jogos)
- Entrypoints finos por domínio consumindo o mesmo núcleo
- Enriquecimento por chamada individual SOMENTE em inserts (nunca N+1 na base inteira)

## Ambiente
- Pasta do projeto: C:\src\notion-media-sync (renomeada; nome antigo: notion-imdb-sync)
- Windows + PowerShell. Python 3.14 em venv local (.venv) — Agendador/Actions devem
  usar C:\src\notion-media-sync\.venv\Scripts\python.exe
- requirements.txt validado como completo: apenas requests e python-dotenv
  (cliente Notion é caseiro sobre requests — não há SDK do Notion)
- Credenciais em .env (NOTION_TOKEN, NOTION_DB_MOVIES, NOTION_DB_SERIES, TMDB_API_KEY),
  protegido por .gitignore

## Estado atual do código (legado a evoluir — mapa real)
- core/ modular já existente:
  config.py (credenciais/validação, RAIZ_PROJETO) · notion.py (cliente API Notion +
  retry, carregar_base, arquivar_pagina, NotionErro) · tmdb.py (cliente TMDB:
  None = não existe, TMDBIndisponivel = falha temporária) · csv_loader.py (importa
  export novo da pasta Downloads, valida colunas, lê o CSV mais recente) ·
  reconciliacao.py (removidos da fonte + troca de ID do IMDb) · bypass.py (correções
  manuais por ID + validação) · status.py (regra do Status) · diff.py (registro
  antigo→novo) · log.py (log por execução) · cli.py (menus interativos e relatório) ·
  runner.py (laço sobre a base em memória, delta, IGNORADO, kill-switch após 10
  falhas seguidas, código de saída)
- Entrypoints atuais: atualizar_filmes_csv.py (principal) ·
  atualizar_series.py (CSV + TMDB) · atualizar_filmes_tmdb.py (backup sem CSV)
- Fluxo atual: CSV exportado do IMDb (pasta data/, usa o mais recente) → PASSO 1 com
  UMA leitura da base: religa trocas de ID, oferece mandar à lixeira o que saiu da
  lista, oferece adicionar os novos → atualização reaproveita a mesma leitura e grava
  só o delta. TMDB enriquece séries (temporadas, episódios, anos) e serve de backup
  para filmes.
- Modo não-assistido FEITO (04/11/2026): sincronizar.py (filmes+séries, sem perguntas,
  curto-circuito se o export já foi sincronizado — data/ultima_sincronizacao.json) e
  --nao-assistido nos scripts; sem flags = menu interativo. Em modo automático, lixeira
  só até 10 páginas por vez. Tarefa "Notion Media Sync" no Agendador: diária 20:00,
  pythonw.exe (sem janela), StartWhenAvailable.
- Base atual (04/11/2026): 1.729 filmes no Notion (1.728 do CSV + 1 duplicata antiga de
  "Batem à Porta", resolvida na 1ª execução da reconciliação) · 278 séries · CSV com
  2.006 registros (filmes + séries juntos; cada script filtra o que lhe interessa)

## Databases no Notion (colunas exatas)
### Tabela de Filmes
Título do Filme (Title, PT-BR) | URL (URL; link IMDb = chave) | IMDb (Number, nota do
site) | Ano (Number) | Duração (Number, min) | Gêneros (Multi-select, PT-BR) |
Diretores (Multi-select) | Título Original (Text) | Status (tipo Status) |
Tag (interna do usuário — NUNCA tocar)

### Tabela de Séries
Título da Série (Title, PT-BR) | URL (URL) | Categoria (Select: Série/Minissérie) |
Gêneros (Multi-select, PT-BR) | IMDb (Number) | Ano de Início (Number) |
Ano de Fim (Number) | Temporadas (Number) | Episódios (Number) |
Título Original (Text) | Status (tipo Status)

## Comportamentos do sistema atual que DEVEM ser preservados
- Status é propriedade tipo "Status" do Notion: opções NÃO podem ser criadas via API
  (já existem, criadas à mão). Opções exatas:
  Filmes: Não Assistido · Reassistir · Na Fila · Assistido
  Séries: Não Assistido · Assistindo · Na Fila · Última Temporada Assistida · Assistido
- Regra de Status protege estados intencionais: nunca rebaixar Reassistir (com nota),
  Assistindo, Última Temporada Assistida. "Reassistir" SEM nota vira "Não Assistido"
  (documentado no README). Lógica completa em core/status.py — REUTILIZAR, não recriar.
- Premissa do Status: usuário avalia tudo que consome (nota existente = assistido;
  watchlist sem nota = na fila / não assistido).
- core/bypass.py: correções manuais por ID IMDb sobrescrevem QUALQUER fonte.
  Todo adaptador novo DEVE aplicar o bypass após o enriquecimento — inclusive quando o
  enriquecimento falha (sem TMDB, os campos estruturais ficam como estão no Notion).
- Remoções (decisão do usuário em 04/11/2026, substitui o antigo "nunca apaga"): o que
  sai da fonte vai para a LIXEIRA do Notion (in_trash, restaurável) — nunca exclusão
  definitiva —, só com confirmação, com backup JSON em data/backup_remocoes/ e travas
  (>10 páginas exige digitar ARQUIVAR; >25% da base bloqueia). Troca de ID do IMDb →
  religar a página antiga (só a URL), nunca duplicar. Lógica em core/reconciliacao.py
  (independente da fonte) — REUTILIZAR nos adaptadores novos.
- Itens novos herdam o ícone de uma página existente da base (visual padronizado).
- Gêneros/Diretores/Categoria: tags de Select/Multi-select criadas automaticamente
  pelo script conforme escreve.
- Números gravados puros (formatação de casas decimais é configuração do Notion).

## Fatos técnicos validados (não redescobrir)
- Trakt API: GET 1.000 chamadas/5min; POST/PUT/DELETE 1/segundo; tratar HTTP 429
- Endpoints bulk: /sync/ratings, /sync/history, /sync/watchlist (paginados, extended=full)
- /sync/last_activities = curto-circuito: se nada mudou, encerra com 1 GET
- extended=full de show inclui: aired_episodes, first_aired, status, genres (EN), ids
- extended=full NÃO inclui: diretores, temporadas, ano de fim, título PT-BR, flag minissérie
- Nota "IMDb" do Trakt = nota da comunidade Trakt (número diferente da nota do site IMDb)
- TMDB com language=pt-BR + append_to_response=credits preenche TODAS as lacunas acima
  em 1 chamada por título (título PT, diretores, temporadas, last_air_date, type=Miniseries)
- Gêneros: Trakt entrega slugs EN → traduzir via dicionário estático no código (zero API)
- Conta Trakt free: 100k histórico, 10k ratings, 250 watchlist. ⚠️ A watchlist NÃO tem
  folga: em 24/10/2026 a lista do IMDb tinha 1.290 itens sem nota (5,2× o limite)
- IMDb funde cadastros e troca o ID (ex.: tt15679400 → tt8272064, mesmo Created/Position
  no export) — a reconciliação reconhece por título (PT ou original) + ano
- IMDb: não há forma oficial/gratuita de baixar a lista do usuário (rota /export morreu
  em jun/2024, RSS extinto, desafio AWS WAF desde mar/2026; termos proíbem automação).
  Máximo legítimo: usuário exporta/baixa; o script importa o UUID.csv da pasta Downloads
- IMDb Non-Commercial Datasets: title.ratings.tsv.gz (~8,7 MB, diário) = nota oficial do
  site para a base inteira em 1 GET (uso pessoal não comercial)
- Notion: PATCH /pages/{id} {"in_trash": true} funciona na 2022-06-28; lixeira guarda 30
  dias; arquivadas somem do query. Limite ~180 req/min por conexão
- TMDB number_of_seasons/number_of_episodes contam temporadas/episódios ANUNCIADOS
  (explica flip-flop de "Temporadas" nos logs)
- OAuth Trakt: renovar token SOMENTE quando expirado (há rate limit não documentado
  em reautenticações)
- Hardcover: API GraphQL gratuita (https://api.hardcover.app/v1/graphql), token
  estático, EM BETA (pode mudar sem aviso)
- Steam Web API: oficial, gratuita, estável. PSN: só API não-oficial (psnawp).
  Switch: sem API viável — manual por decisão

## Restrições invioláveis
- Custo zero (sem serviços pagos, sem VIP)
- Ambiente: Windows. Linguagem: Python. Dependências novas só com aprovação do usuário
- Nunca reintroduzir padrão N+1 sobre a base inteira (trauma: 20+ min de execução)
- Sem scrapers de sites sem API. Sem browser automation. Sem middleware no-code
- Benchmark de aceite: sincronização completa < 2 minutos; execução sem mudanças = 1 GET
- Backup local JSON dos dados crus do Trakt a cada sync com mudanças (anti lock-in),
  retenção dos últimos 10
- Nenhuma credencial em texto plano no repositório

## Decisões já tomadas
- Fonte da verdade filmes/séries: Trakt (substitui CSV do IMDb; gatilho = avaliar no app)
  ⚠️ EM REVISÃO (04/11/2026): a watchlist free do Trakt (250) não comporta os 1.290 itens
  sem nota e VIP fere o custo zero — reconfirmar com o usuário antes de executar a Fase 1
- Enriquecimento: TMDB pt-BR, só em inserts + re-enriquecimento periódico restrito a
  séries com status "returning series"
- Livros: Hardcover como fonte (greenfield — usuário não registra leituras hoje)
- Jogos: Steam automático; PlayStation experimental (psnawp, nunca pilar);
  Switch manual por decisão explícita
- Agendamento: Task Scheduler primeiro; GitHub Actions depois (mesmo repositório)

## Estado real da Fase 0 (corrigido após leitura do README/código)
- Núcleo modular JÁ EXISTE e está saudável (delta engine validada: execução repetida
  produz "Inalterado - nada a escrever"). O que resta da Fase 0:
  (1) modo não-assistido via flags/config substituindo as ~6 interações do cli.py;
  (2) interface formal de adaptador de fonte (fetch() → itens normalizados com ID estável);
  (3) plugar o fluxo CSV nessa interface como prova da abstração.

## Decisão PENDENTE (perguntar ao usuário quando relevante)
- Coluna "IMDb" (nota): proxy Trakt (grátis, vem no bulk) vs OMDb API só para itens
  novos + congelar as notas legadas vs IMDb Non-Commercial Datasets (title.ratings,
  nota oficial, 1 GET diário — opção recomendada pela auditoria de 04/11/2026)
