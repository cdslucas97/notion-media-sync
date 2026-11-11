# Projeto: Notion Media Sync

## Objetivo final
Sistema unificado de rastreamento de mídias consumidas (Filmes, Séries, Livros, Jogos)
com o Notion como plataforma consolidada de consulta ("segundo cérebro"). Prioridade
absoluta: mínimo esforço manual recorrente. Simplicidade > completude. Custo zero.

## Arquitetura alvo (padrão unificado)
[Fonte] → normalizar → ID estável → diff contra Notion → gravar só o delta

- Um núcleo compartilhado (cliente Notion + delta + reconciliação + logging) — JÁ EXISTE
- Um adaptador por domínio: lista do IMDb via export CSV (filmes/séries) — EM USO;
  Hardcover (livros) e Steam (jogos) — futuros
- Entrypoints finos por domínio consumindo o mesmo núcleo
- Enriquecimento por chamada individual SOMENTE em inserts ou com cache (nunca N+1 na
  base inteira)

## Ambiente
- Pasta do projeto: C:\src\notion-media-sync (renomeada; nome antigo: notion-imdb-sync)
- Windows + PowerShell. Python 3.14 em venv local (.venv) — Sincronizar.bat chama
  .venv\Scripts\python.exe sincronizar.py
- requirements.txt validado como completo: apenas requests e python-dotenv
  (cliente Notion é caseiro sobre requests — não há SDK do Notion)
- Credenciais em .env (NOTION_TOKEN, NOTION_DB_MOVIES, NOTION_DB_SERIES, TMDB_API_KEY),
  protegido por .gitignore

## Estado atual do código (mapa real)
- core/: config.py (credenciais, RAIZ_PROJETO) · notion.py (cliente Notion + retry,
  carregar_base, arquivar/restaurar página, NotionErro) · tmdb.py (cliente TMDB com
  Session; None = não existe, TMDBIndisponivel = falha temporária; resumir_serie conta
  só temporadas/episódios JÁ EXIBIDOS) · cache_tmdb.py (data/cache_tmdb.json: tmdb_id +
  resumo; vence em 7 dias se em exibição, 90 se encerrada) · imdb_dataset.py (nota oficial
  via title.ratings.tsv.gz, baixado no máx. 1×/semana com GET condicional) ·
  csv_loader.py (importa export novo da pasta Downloads, valida colunas, avisa export com
  mais de 14 dias) · reconciliacao.py (removidos → lixeira, troca de ID, índice da lixeira
  para restaurar) · bypass.py (+ validação) · status.py · diff.py (delta; filtrar_alterados
  = PATCH só das colunas alteradas) · log.py (log final + diário _EM_ANDAMENTO) ·
  manutencao.py (backup da base em data/backup_notion, retenção de exports/logs) · cli.py
  (menus, modo não-assistido, relatório) · runner.py (laço sobre a base em memória,
  IGNORADO, kill-switch, PASSO 1 comum, restaurar da lixeira, concluir/RESUMOS)
- Entrypoints: Sincronizar.bat (duplo clique) → sincronizar.py (filmes+séries sem perguntas,
  exceto ARQUIVAR se >10 remoções e houver terminal; decide o que rodar; retenção;
  notificação do Windows) · atualizar_filmes_csv.py · atualizar_series.py (com menu, ou
  --nao-assistido). O antigo atualizar_filmes_tmdb.py e os scripts Trakt foram REMOVIDOS
  em 10/11/2026 (estão no histórico do git).
- Fluxo: export da lista do IMDb (data/, o mais recente) → PASSO 1 com UMA leitura da base
  (backup local → trocas de ID → lixeira → restaurar o que voltou → novos) → atualização
  reaproveitando a mesma leitura, gravando só o delta.
- Execução: SÓ MANUAL (Sincronizar.bat), ~2×/mês. A tarefa agendada foi removida em
  10/11/2026 a pedido do usuário. sincronizar.py só roda filmes+séries se houver export novo ou notas novas; só séries se
  algum cache do TMDB venceu; senão encerra sem chamar o Notion.
- Base (10/11/2026): 1.728 filmes · 278 séries · CSV com 2.006 registros.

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
- Status é propriedade tipo "Status" do Notion; opções já existem, criadas à mão (a API
  de página não cria opção de Status). Opções exatas:
  Filmes: Não Assistido · Reassistir · Na Fila · Assistido
  Séries: Não Assistido · Assistindo · Na Fila · Última Temporada Assistida · Assistido
- Regra de Status protege estados intencionais: nunca rebaixar Reassistir (com nota),
  Assistindo, Última Temporada Assistida. "Reassistir" SEM nota vira "Não Assistido"
  (documentado no README). Lógica completa em core/status.py — REUTILIZAR, não recriar.
- Premissa do Status: usuário avalia tudo que consome (nota existente = assistido;
  sem nota = na fila / não assistido).
- core/bypass.py: correções manuais por ID IMDb sobrescrevem QUALQUER fonte (CSV, notas
  do IMDb, TMDB) — inclusive quando o enriquecimento falha (sem TMDB, os campos
  estruturais ficam como estão no Notion).
- Remoções (decisão do usuário em 04/11/2026): o que sai da fonte vai para a LIXEIRA do
  Notion (in_trash, restaurável) — nunca exclusão definitiva —, com confirmação (no modo
  sem perguntas: até 10 direto; acima, pede ARQUIVAR no terminal), backup das propriedades em data/backup_remocoes/
  (nunca apagado) e travas (>10 exige digitar ARQUIVAR; >25% da base bloqueia). Item que
  volta para a lista é RESTAURADO da lixeira, não recriado. Troca de ID do IMDb → religar
  a página antiga (só a URL; exige mesmo título e mesmo ano), nunca duplicar.
- Escrita só das colunas alteradas (diff.filtrar_alterados) — não sobrescrever edições
  do usuário em outras colunas.
- Itens novos herdam o ícone de uma página existente da base (exceto ícone tipo "file").
- Gêneros/Diretores/Categoria: tags de Select/Multi-select criadas automaticamente
  pelo script conforme escreve (comparação ignora maiúsculas).
- Números gravados puros (formatação de casas decimais é configuração do Notion).

## Fatos técnicos validados (não redescobrir)
- IMDb funde cadastros e troca o ID (ex.: tt15679400 → tt8272064, mesmo Created/Position
  no export) — a reconciliação reconhece por título (PT ou original) + mesmo ano
- IMDb: não há forma oficial/gratuita de baixar a lista do usuário (rota /export morreu
  em jun/2024, RSS extinto, desafio AWS WAF desde mar/2026; termos proíbem automação).
  Máximo legítimo: usuário exporta/baixa; o script importa o UUID.csv da pasta Downloads
- IMDb Non-Commercial Datasets: title.ratings.tsv.gz (~8,7 MB, diário) = nota oficial do
  site para a base inteira em 1 GET (uso pessoal não comercial)
- Notion: PATCH /pages/{id} {"in_trash": true|false} funciona na 2022-06-28 (testado em
  produção em 05/11/2026); lixeira guarda 30 dias; arquivadas somem do query. Limite
  ~180 req/min. Notion-Version fixa em 2022-06-28: quebra se a base ganhar uma 2ª fonte
  de dados (recurso de 2025) — migrar para 2025-09-03 exige trocar database por data_source
- Notion: uma leitura completa da base de filmes leva ~40 s (latência de 0,9–4,5 s por
  página de 100, independente do payload)
- TMDB number_of_seasons/number_of_episodes contam temporadas/episódios ANUNCIADOS → usar
  last_episode_to_air + seasons[].episode_count (core/tmdb.resumir_serie)
- TMDB sem requests.Session = 1 conexão TLS por chamada (rodada de séries de 11 min)
- Trakt: DESCARTADO pelo usuário em 10/11/2026 (não quer mais uma plataforma; a watchlist
  free de 250 itens também não comportaria os 1.290 sem nota)
- Hardcover: API GraphQL gratuita (https://api.hardcover.app/v1/graphql), token
  estático, EM BETA (pode mudar sem aviso)
- Steam Web API: oficial, gratuita, estável. PSN: só API não-oficial (psnawp).
  Switch: sem API viável — manual por decisão

## Restrições invioláveis
- Custo zero (sem serviços pagos, sem VIP)
- Ambiente: Windows. Linguagem: Python. Dependências novas só com aprovação do usuário
- Nunca reintroduzir padrão N+1 sobre a base inteira (trauma: 20+ min de execução)
- Sem scrapers de sites sem API. Sem browser automation. Sem middleware no-code
- Benchmark de aceite: sincronização completa < 2 minutos; execução sem mudanças = no
  máximo 1 GET (hoje: zero — curto-circuito do sincronizar.py)
- Backup local da base do Notion a cada execução (data/backup_notion), retenção das
  últimas 10 por base (anti lock-in)
- Nenhuma credencial em texto plano no repositório

## Decisões já tomadas
- Fonte da verdade filmes/séries: a LISTA do IMDb (export CSV). Trakt descartado em
  10/11/2026 — não propor de novo nem adicionar outra plataforma ao processo.
- Nota "IMDb": IMDb Non-Commercial Datasets (title.ratings); CSV como reserva.
- Enriquecimento de séries: TMDB pt-BR com cache local (core/cache_tmdb.py).
- Livros: Hardcover como fonte (greenfield — usuário não registra leituras hoje)
- Jogos: Steam automático; PlayStation experimental (psnawp, nunca pilar);
  Switch manual por decisão explícita
- Agendamento: NÃO usar (decisão do usuário em 10/11/2026). Ele quer rodar só quando
  mandar (~2×/mês) e não quer o script rodando enquanto edita o Notion. A tarefa do
  Agendador foi removida — não recriar nem propor execução automática.

## Estado da Fase 0
- (1) modo não-assistido — FEITO (flags + sincronizar.py; sem flags = menu).
- Pendente: (2) interface formal de adaptador de fonte (fetch() → itens normalizados
  com ID estável) e (3) plugar o fluxo CSV nela — só quando houver um 2º domínio
  (Hardcover/Steam). core/reconciliacao.py já é independente da fonte.

## Conhecido e não tratado (baixo impacto)
- Reclassificação filme↔série no IMDb duplica o título nas duas bases (raro).
- A base é lida no início: uma edição feita no Notion durante os prompts pode ser
  revertida SÓ na coluna que o script também precisa mudar (as demais não são enviadas).
