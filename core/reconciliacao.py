"""
Reconciliação da lista — o que SAIU da fonte e o que só TROCOU DE ID.

Roda no PASSO 1 dos scripts que usam o CSV do IMDb, antes de adicionar os itens
novos. Compara as páginas da base do Notion com os IDs presentes na fonte:

- TROCA DE ID: o IMDb às vezes funde cadastros duplicados e o código tt… muda
  (caso real: "Batem à Porta" tt15679400 → tt8272064, mesma posição na lista).
  Sem tratamento, o ID novo vira "item novo" (duplicata) e a página antiga — com
  o Status/Tag que você marcou à mão — fica órfã. Aqui a página ANTIGA é
  RELIGADA ao novo ID (só a URL muda) e a atualização seguinte a deixa em dia.
  Se a duplicata já existir, a página mais antiga é a mantida e a mais nova vai
  para a lixeira.
- REMOVIDO: a página aponta para um ID que não está mais na fonte (você tirou o
  título da sua lista). Ela vai para a LIXEIRA do Notion — de onde pode ser
  restaurada — e, antes, as propriedades da página são salvas num backup JSON local
  (o conteúdo escrito dentro da página não entra no backup, mas continua na lixeira).
  Se o título voltar para a lista, a página é RESTAURADA da lixeira (indice_lixeira).

Como a troca de ID é reconhecida: a página ausente da fonte e um item da fonte
que ainda não tem página (ou cuja página é mais nova) têm o mesmo título
(traduzido ou original, ignorando acentos, pontuação e caixa) e o mesmo ano, e o
par é único dos dois lados. Na dúvida (mais de um candidato), nada é feito: o
caso é listado como "ambíguo" para você decidir.

Travas contra remoção em massa (CSV errado, outra lista, export incompleto):
- acima de LIMITE_CONFIRMACAO_SIMPLES itens, a confirmação exige digitar ARQUIVAR;
- acima de FRACAO_MAXIMA_REMOCAO da base, nada é removido — só listado.

O módulo não conhece o CSV: recebe a fonte como {imdb_id: linha} e uma função
`identidade(linha) -> (titulo, titulo_original, ano, url)`. Assim, o mesmo código
serve a futuros adaptadores (ex.: Trakt).
"""

import glob
import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

from core import log, notion
from core.config import RAIZ_PROJETO

# Backups das páginas enviadas à lixeira (a pasta data/ é ignorada pelo git).
PASTA_BACKUP = os.path.join(RAIZ_PROJETO, "data", "backup_remocoes")

# Acima desta quantidade de páginas a arquivar, a confirmação é reforçada.
LIMITE_CONFIRMACAO_SIMPLES = 10
# Acima desta fração da base, nada é arquivado: o CSV provavelmente está errado.
FRACAO_MAXIMA_REMOCAO = 0.25

# Coluna de texto com o título original (mesmo nome nas bases de filmes e séries).
COLUNA_TITULO_ORIGINAL = "Título Original"


def normalizar(texto) -> str:
    """Normaliza um título para comparação: sem acentos, pontuação nem caixa."""
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[\W_]+", " ", texto).strip().lower()


def ano_de(valor):
    """Primeiro ano de 4 dígitos de um texto ou número (ex.: '2005–2010' → 2005)."""
    if isinstance(valor, (int, float)):
        return int(valor) or None
    achado = re.search(r"\d{4}", valor or "")
    return int(achado.group(0)) if achado else None


@dataclass
class TrocaDeId:
    """Página que continua valendo, mas precisa apontar para o novo ID do IMDb."""
    pagina: dict
    id_antigo: str
    id_novo: str
    url_nova: str
    descricao: str
    duplicata: dict = None  # página mais nova já criada com o ID novo (vai para a lixeira)


@dataclass
class Remocao:
    """Página cujo título saiu da fonte (vai para a lixeira)."""
    pagina: dict
    imdb_id: str
    descricao: str


@dataclass
class Plano:
    trocas: list = field(default_factory=list)
    remocoes: list = field(default_factory=list)
    ambiguos: list = field(default_factory=list)

    @property
    def a_arquivar(self) -> list:
        """Páginas que irão para a lixeira: removidas + duplicatas de troca de ID."""
        return [r.pagina for r in self.remocoes] + [t.duplicata for t in self.trocas if t.duplicata]

    @property
    def vazio(self) -> bool:
        return not (self.trocas or self.remocoes or self.ambiguos)


def _descrever(pagina: dict, coluna_titulo: str, coluna_ano: str) -> str:
    """Texto curto para listar uma página: 'Título (ano) — Status: X'."""
    props = pagina.get("properties", {})
    titulo = notion.ler_titulo(props, coluna_titulo) or "(sem título)"
    ano = ano_de(notion.ler_numero(props, coluna_ano))
    status = notion.ler_status(props, "Status") or "—"
    return f"{titulo} ({ano or 's/ ano'}) — Status: {status}"


def planejar(paginas: list, fonte: dict, eh_do_tipo, identidade, *,
             coluna_titulo: str, coluna_ano: str) -> Plano:
    """
    Calcula (sem escrever nada) o que precisa mudar no Notion.

    paginas      Todas as páginas da base (como devolvidas pela API).
    fonte        {imdb_id: linha} com TODOS os itens da fonte (de qualquer tipo:
                 um item que mudou de filme para série não conta como removido).
    eh_do_tipo   Função(linha) -> bool: a linha pertence a ESTA base?
    identidade   Função(linha) -> (titulo, titulo_original, ano, url).
    """
    plano = Plano()

    por_id = {}
    for pagina in paginas:
        imdb_id = notion.extrair_imdb_id(pagina)
        if imdb_id:
            por_id.setdefault(imdb_id, []).append(pagina)

    # Checagem de saúde: o mesmo ID em mais de uma página (cópia manual, ou criação
    # repetida). Só avisa — escolher qual manter é decisão sua.
    for imdb_id, grupo in por_id.items():
        if imdb_id in fonte and len(grupo) > 1:
            plano.ambiguos.append(f"{_descrever(grupo[0], coluna_titulo, coluna_ano)} [{imdb_id}] "
                                  f"— {len(grupo)} páginas com o mesmo ID do IMDb (duplicadas)")

    ausentes = [(imdb_id, pagina) for imdb_id, grupo in por_id.items()
                if imdb_id not in fonte for pagina in grupo]
    if not ausentes:
        return plano

    # Índice dos itens DESTE tipo na fonte, por título normalizado → {(id, ano)}.
    por_titulo = {}
    for imdb_id, linha in fonte.items():
        if not eh_do_tipo(linha):
            continue
        titulo, original, ano, _url = identidade(linha)
        for nome in {normalizar(titulo), normalizar(original)} - {""}:
            por_titulo.setdefault(nome, set()).add((imdb_id, ano))

    def candidatos(pagina: dict) -> set:
        props = pagina.get("properties", {})
        nomes = {normalizar(notion.ler_titulo(props, coluna_titulo)),
                 normalizar(notion.ler_rich_text(props, COLUNA_TITULO_ORIGINAL))} - {""}
        ano = ano_de(notion.ler_numero(props, coluna_ano))
        achados = set()
        if ano is None:
            return achados  # sem ano não há como confirmar a troca: tratado como removido
        for nome in nomes:
            for imdb_id, ano_fonte in por_titulo.get(nome, ()):
                if ano_fonte == ano:
                    achados.add(imdb_id)
        return achados

    reivindicados = {}  # id_novo -> [(id_antigo, pagina)]
    for id_antigo, pagina in ausentes:
        descricao = _descrever(pagina, coluna_titulo, coluna_ano)
        achados = candidatos(pagina)
        if len(achados) == 1:
            reivindicados.setdefault(achados.pop(), []).append((id_antigo, pagina))
        elif achados:
            plano.ambiguos.append(f"{descricao} [{id_antigo}] — vários candidatos: {', '.join(sorted(achados))}")
        else:
            plano.remocoes.append(Remocao(pagina, id_antigo, descricao))

    for id_novo, pares in reivindicados.items():
        if len(pares) > 1:
            for id_antigo, pagina in pares:
                plano.ambiguos.append(f"{_descrever(pagina, coluna_titulo, coluna_ano)} [{id_antigo}] "
                                      f"— outra página também parece ser {id_novo}")
            continue

        id_antigo, pagina = pares[0]
        descricao = _descrever(pagina, coluna_titulo, coluna_ano)
        url_nova = identidade(fonte[id_novo])[3] or f"https://www.imdb.com/title/{id_novo}/"
        existentes = por_id.get(id_novo, [])

        if not existentes:
            plano.trocas.append(TrocaDeId(pagina, id_antigo, id_novo, url_nova, descricao))
        elif len(existentes) == 1:
            outra = existentes[0]
            if pagina.get("created_time", "") <= outra.get("created_time", ""):
                # A página antiga guarda o que você marcou à mão: ela fica e é religada;
                # a duplicata (criada depois, com o ID novo) vai para a lixeira.
                plano.trocas.append(TrocaDeId(pagina, id_antigo, id_novo, url_nova, descricao, duplicata=outra))
            else:
                plano.remocoes.append(Remocao(pagina, id_antigo, f"{descricao} (duplicata de {id_novo})"))
        else:
            plano.ambiguos.append(f"{descricao} [{id_antigo}] — {id_novo} já tem {len(existentes)} páginas")

    return plano


def limite_bloqueio(total_base: int) -> int:
    """Quantidade a partir da qual nada é arquivado (o CSV provavelmente está errado)."""
    return max(LIMITE_CONFIRMACAO_SIMPLES, int(total_base * FRACAO_MAXIMA_REMOCAO))


def salvar_backup(paginas: list, prefixo: str, fonte: str = "") -> str:
    """Grava as páginas (completas, como vieram da API) num JSON local antes de arquivá-las."""
    os.makedirs(PASTA_BACKUP, exist_ok=True)
    agora = datetime.now()
    caminho = os.path.join(PASTA_BACKUP, f"{prefixo}_{agora:%Y-%m-%d_%H%M%S}.json")
    with open(caminho, "w", encoding="utf-8") as arquivo:
        json.dump({"quando": agora.isoformat(timespec="seconds"), "fonte": fonte,
                   "paginas": paginas}, arquivo, ensure_ascii=False, indent=1)
    return os.path.relpath(caminho, RAIZ_PROJETO)


def indice_lixeira(prefixo: str) -> dict:
    """
    {imdb_id: page_id} das páginas que esta base já mandou para a lixeira (lido dos
    backups em data/backup_remocoes/). Serve para RESTAURAR a página — com o Status e
    a Tag de antes — quando o título volta para a lista, em vez de criar outra.
    """
    indice = {}
    for caminho in sorted(glob.glob(os.path.join(PASTA_BACKUP, f"{prefixo}_*.json")), key=os.path.getmtime):
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                paginas = json.load(arquivo).get("paginas", [])
        except (OSError, ValueError):
            continue
        for pagina in paginas:
            imdb_id = notion.extrair_imdb_id(pagina)
            if imdb_id and pagina.get("id"):
                indice[imdb_id] = pagina["id"]  # o backup mais recente prevalece
    return indice


def aplicar(client, plano: Plano, *, arquivar: bool, prefixo: str, fonte: str = "",
            pausa: float = 0.35) -> tuple:
    """
    Executa o plano e devolve (religados_log, removidos_log, falhas_log, ids_arquivados).

    Trocas de ID sem duplicata são SEMPRE aplicadas (só mudam a URL; evitam que o
    ID novo vire uma duplicata). O que vai para a lixeira — removidos e duplicatas —
    só acontece com `arquivar=True` (decisão do chamador/usuário), e sempre depois
    de salvar o backup local.

    Ordem segura numa troca com duplicata: primeiro arquiva a duplicata, depois
    religa a página antiga. Se o arquivamento falhar, nada muda (estado anterior).
    """
    religados_log, removidos_log, falhas_log = [], [], []
    arquivados = set()

    if arquivar and plano.a_arquivar:
        caminho = salvar_backup(plano.a_arquivar, prefixo, fonte)
        print(f"💾 Backup das páginas que vão para a lixeira: {caminho}")

    def _arquivar(pagina: dict, descricao: str) -> bool:
        ok = client.arquivar_pagina(pagina["id"])
        time.sleep(pausa)
        if ok:
            arquivados.add(pagina["id"])
            removidos_log.append(descricao)
            log.evento(f"LIXEIRA {descricao}")
        else:
            falhas_log.append(f"{descricao} (não foi possível mover para a lixeira: {client.ultimo_erro})")
        return ok

    for troca in plano.trocas:
        if troca.duplicata:
            if not arquivar:
                continue  # a mesclagem exige arquivar a duplicata: fica para quando você confirmar
            dup_desc = _descrever_simples(troca.duplicata)
            if not _arquivar(troca.duplicata, f"{dup_desc} [{troca.id_novo}] (duplicata criada após a troca de ID)"):
                continue
        ok = client.atualizar_pagina(troca.pagina["id"], {"URL": {"url": troca.url_nova}})
        time.sleep(pausa)
        if not ok:
            falhas_log.append(f"{troca.descricao} (troca de ID {troca.id_antigo} → {troca.id_novo} não gravada: "
                              f"{client.ultimo_erro})")
            continue
        # Mantém a cópia em memória coerente: a atualização seguinte usa esta página.
        troca.pagina.setdefault("properties", {}).setdefault("URL", {})["url"] = troca.url_nova
        religados_log.append(f"{troca.descricao}: {troca.id_antigo} → {troca.id_novo}")
        log.evento(f"RELIGADO {troca.descricao}: {troca.id_antigo} → {troca.id_novo}")

    if arquivar:
        for remocao in plano.remocoes:
            _arquivar(remocao.pagina, f"{remocao.descricao} [{remocao.imdb_id}]")

    return religados_log, removidos_log, falhas_log, arquivados


def _descrever_simples(pagina: dict) -> str:
    """Descrição genérica (sem saber o nome da coluna de título): usa a propriedade do tipo title."""
    for prop in pagina.get("properties", {}).values():
        if prop.get("type") == "title":
            texto = "".join(seg.get("plain_text", "") for seg in prop.get("title", []))
            if texto:
                return texto
    return "(sem título)"
