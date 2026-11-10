"""
Cliente da API do Notion.

Concentra toda a comunicação com o Notion em um só lugar:

- `NotionClient`: classe associada a uma base (database) específica. Sabe paginar
  a base, carregá-la inteira numa só varredura, buscar uma página por ID do IMDb,
  criar, atualizar e arquivar (mandar para a lixeira) páginas. Todas as
  requisições passam por um mecanismo de retry que respeita o limite de taxa
  (HTTP 429) e tenta novamente em erros temporários do servidor ou da rede.

- Funções `ler_*`: extraem o valor já gravado em uma propriedade da página. São
  usadas pela "detecção de delta" — comparar o dado novo com o que já existe no
  Notion para só escrever quando algo realmente mudou.
"""

import re
import time
from dataclasses import dataclass

import requests

from core import config

# Endpoint base da API do Notion.
API_BASE = "https://api.notion.com/v1"


class NotionErro(Exception):
    """
    Falha que impede continuar conversando com o Notion (rede fora, token sem
    acesso à base, erro persistente do servidor).

    É levantada em vez de encerrar o processo na hora (sys.exit), para que o
    chamador decida: abortar cedo com mensagem clara ou interromper o laço
    preservando o log do que já foi feito.
    """


def _segundos_retry_after(resposta, padrao: float = 2.0) -> float:
    """Lê o cabeçalho Retry-After (segundos; aceita valor fracionário)."""
    try:
        return max(float(resposta.headers.get("Retry-After", padrao)), 0.5)
    except (TypeError, ValueError):
        return padrao


def _descrever_erro(resposta) -> str:
    """Resumo legível de uma resposta de erro do Notion: 'HTTP 400 validation_error: ...'."""
    try:
        corpo = resposta.json()
        detalhe = f"{corpo.get('code', '')}: {corpo.get('message', '')}".strip(": ")
    except ValueError:
        detalhe = resposta.text[:150]
    return f"HTTP {resposta.status_code} {detalhe}".strip()


def _request_com_retry(metodo: str, url: str, *, json: dict = None, max_tentativas: int = 4,
                       repetir_falha_servidor: bool = True) -> requests.Response:
    """
    Executa uma requisição HTTP com novas tentativas automáticas.

    - Em HTTP 429 (limite de taxa), respeita o cabeçalho `Retry-After`.
    - Em HTTP 409 (conflito de edição simultânea; nada foi gravado), tenta de novo.
    - Em erros 5xx (falha temporária do servidor) ou de rede (sem conexão, tempo
      esgotado), aguarda com backoff exponencial — exceto se
      `repetir_falha_servidor=False` (criação de página: um 5xx/timeout pode ter
      criado a página mesmo assim, e repetir geraria duplicata).
    - Nos demais casos, devolve a resposta imediatamente (o chamador decide o que fazer).

    Se a REDE falhar na última tentativa, levanta NotionErro (não há resposta
    HTTP para devolver).
    """
    headers = config.headers_notion()
    resposta = None

    for tentativa in range(1, max_tentativas + 1):
        ultima = tentativa == max_tentativas
        try:
            resposta = requests.request(metodo, url, headers=headers, json=json, timeout=30)
        except requests.RequestException as erro:
            if ultima or not repetir_falha_servidor:
                raise NotionErro(f"sem conexão com a API do Notion ({erro.__class__.__name__}).") from None
            time.sleep(2 ** tentativa)  # 2s, 4s, 8s...
            continue

        if ultima:
            break
        if resposta.status_code == 429:
            time.sleep(_segundos_retry_after(resposta))
            continue
        if resposta.status_code == 409:
            time.sleep(1)
            continue
        if 500 <= resposta.status_code < 600 and repetir_falha_servidor:
            time.sleep(2 ** tentativa)  # 2s, 4s, 8s...
            continue
        return resposta

    # Esgotou as tentativas: devolve a última resposta para o chamador tratar.
    return resposta


@dataclass
class BaseNotion:
    """Resultado de uma varredura completa da base (ver NotionClient.carregar_base)."""
    paginas: list
    icone: dict = None

    @property
    def total(self) -> int:
        return len(self.paginas)

    @property
    def ids(self) -> set:
        """Códigos IMDb presentes na base."""
        return {imdb_id for imdb_id in map(extrair_imdb_id, self.paginas) if imdb_id}


class NotionClient:
    """Encapsula as operações sobre uma base (database) específica do Notion."""

    def __init__(self, database_id: str):
        self.database_id = database_id
        self._url_query = f"{API_BASE}/databases/{database_id}/query"
        # Motivo da última falha de escrita (vai para o relatório e o log).
        self.ultimo_erro = ""

    def contar_total(self) -> int | str:
        """
        Percorre a base inteira somando os registros (telemetria do painel de progresso).
        Retorna a contagem ou a string "Desconhecido" em caso de falha.
        """
        try:
            return self.carregar_base().total
        except NotionErro:
            return "Desconhecido"

    def buscar_bloco(self, tamanho: int, cursor: str = None) -> tuple:
        """
        Busca um lote paginado de páginas da base.
        Retorna (lista_de_paginas, proximo_cursor, ainda_ha_mais).
        Levanta NotionErro se o Notion recusar a consulta.
        """
        payload = {"page_size": tamanho}
        if cursor:
            payload["start_cursor"] = cursor

        resposta = _request_com_retry("POST", self._url_query, json=payload)
        if resposta.status_code != 200:
            raise NotionErro(f"falha ao ler a base do Notion ({_descrever_erro(resposta)}). "
                             "Confira o token e se a base está conectada à integração.")

        dados = resposta.json()
        return dados.get("results", []), dados.get("next_cursor"), dados.get("has_more", False)

    def buscar_por_imdb_id(self, imdb_id: str) -> dict | None:
        """
        Busca direcionada: encontra a página cuja propriedade 'URL' contém o ID do IMDb.
        Usada no modo "Lista Específica". Retorna a página ou None se não existir.

        O filtro `contains` do Notion casa por substring, então um ID curto (ex.:
        'tt123') poderia trazer também páginas de um ID maior ('tt1234'). Por isso
        confirmamos a correspondência EXATA do código extraído antes de devolver.
        """
        payload = {
            "filter": {"property": "URL", "url": {"contains": imdb_id}},
            "page_size": 10,
        }
        resposta = _request_com_retry("POST", self._url_query, json=payload)
        if resposta.status_code == 200:
            for pagina in resposta.json().get("results", []):
                if extrair_imdb_id(pagina) == imdb_id:
                    return pagina
        return None

    def _escrever(self, metodo: str, url: str, corpo: dict, *, repetir_falha_servidor: bool = True):
        """Envia uma escrita e devolve o JSON da página (sucesso) ou None, guardando o motivo da falha."""
        try:
            resposta = _request_com_retry(metodo, url, json=corpo,
                                          repetir_falha_servidor=repetir_falha_servidor)
        except NotionErro as erro:
            self.ultimo_erro = str(erro)
            return None
        if resposta.status_code == 200:
            self.ultimo_erro = ""
            return resposta.json()
        self.ultimo_erro = _descrever_erro(resposta)
        return None

    def atualizar_pagina(self, page_id: str, propriedades: dict) -> bool:
        """
        Aplica um PATCH em uma página, gravando as propriedades informadas.
        Retorna True em caso de sucesso (HTTP 200); senão, o motivo fica em `ultimo_erro`.
        """
        return self._escrever("PATCH", f"{API_BASE}/pages/{page_id}", {"properties": propriedades}) is not None

    def arquivar_pagina(self, page_id: str) -> bool:
        """
        Move a página para a LIXEIRA do Notion (não é exclusão definitiva: dá para
        restaurá-la pela lixeira por 30 dias). Retorna True em caso de sucesso.
        `in_trash` vale na versão 2022-06-28 da API e nas mais novas (o antigo
        `archived` está obsoleto).
        """
        return self._escrever("PATCH", f"{API_BASE}/pages/{page_id}", {"in_trash": True}) is not None

    def restaurar_pagina(self, page_id: str) -> dict | None:
        """
        Tira a página da LIXEIRA (quando o título volta para a sua lista), com tudo o
        que ela tinha — Status, Tag, notas. Devolve a página ou None (ex.: a lixeira já
        foi esvaziada; aí o item é criado de novo).
        """
        return self._escrever("PATCH", f"{API_BASE}/pages/{page_id}", {"in_trash": False})

    def criar_pagina(self, propriedades: dict, icone: dict = None) -> dict | None:
        """
        Cria uma nova página (linha) na base, com as propriedades informadas.
        Usado para adicionar ao Notion títulos que existem no CSV mas ainda não
        estão cadastrados. Se `icone` for fornecido, a página nasce com esse ícone.
        Retorna a página criada (como a API a devolve) ou None em caso de falha.
        """
        corpo = {"parent": {"database_id": self.database_id}, "properties": propriedades}
        if icone:
            corpo["icon"] = icone
        # Sem repetir após 5xx/queda de rede: a página pode ter sido criada mesmo assim,
        # e repetir criaria uma duplicata. Se não foi, o item é oferecido de novo na próxima vez.
        return self._escrever("POST", f"{API_BASE}/pages", corpo, repetir_falha_servidor=False)

    def carregar_base(self) -> BaseNotion:
        """
        Percorre a base inteira UMA única vez e devolve as páginas completas, além
        do ícone de uma página existente (reaproveitado ao criar itens novos).

        As páginas ficam em memória para que a sincronização (novos, removidos,
        trocas de ID) e a atualização usem a MESMA leitura — antes, a base era
        varrida duas vezes por execução (cada varredura leva dezenas de segundos).
        """
        paginas = []
        icone = None
        cursor = None
        has_more = True

        while has_more:
            bloco, cursor, has_more = self.buscar_bloco(100, cursor)
            for page in bloco:
                paginas.append(page)
                # Ícone do tipo "file" (imagem enviada ao Notion) vem com link temporário e
                # não é aceito na criação de páginas — só reaproveitamos os demais tipos.
                if icone is None and (page.get("icon") or {}).get("type") not in (None, "file"):
                    icone = page["icon"]

        return BaseNotion(paginas, icone)

    def mapear_base(self) -> tuple:
        """
        Atalho compatível com a versão anterior: devolve (ids, total, icone).
        (Usado pelos scripts de migração em scripts/.)
        """
        base = self.carregar_base()
        return base.ids, base.total, base.icone


# ----------------------------------------------------------------------
# Leitura de propriedades (usada na detecção de delta)
# ----------------------------------------------------------------------
def extrair_imdb_id(page: dict) -> str | None:
    """Extrai o código IMDb (ex.: 'tt0903747') do campo 'URL' de uma página."""
    try:
        url = page["properties"]["URL"]["url"]
    except (KeyError, TypeError):
        return None
    if not url:
        return None
    achado = re.search(r"tt\d+", url)
    return achado.group(0) if achado else None


def ler_numero(props: dict, nome: str):
    """Lê o valor atual de uma propriedade do tipo Number."""
    return (props.get(nome) or {}).get("number")


def ler_titulo(props: dict, nome: str) -> str:
    """Lê o texto atual de uma propriedade do tipo Title (todos os trechos, se houver formatação)."""
    arr = (props.get(nome) or {}).get("title", [])
    return "".join(trecho.get("plain_text", "") for trecho in arr)


def ler_rich_text(props: dict, nome: str) -> str:
    """Lê o texto atual de uma propriedade do tipo Rich Text (todos os trechos, se houver formatação)."""
    arr = (props.get(nome) or {}).get("rich_text", [])
    return "".join(trecho.get("plain_text", "") for trecho in arr)


def ler_multi_select(props: dict, nome: str) -> set:
    """Lê as tags de uma propriedade Multi-Select como conjunto (ignora a ordem)."""
    arr = (props.get(nome) or {}).get("multi_select", [])
    return {item["name"] for item in arr}


def ler_select(props: dict, nome: str):
    """Lê o nome da opção atual de uma propriedade do tipo Select (ou None)."""
    valor = (props.get(nome) or {}).get("select")
    return valor.get("name") if valor else None


def ler_status(props: dict, nome: str):
    """Lê o nome da opção atual de uma propriedade do tipo Status (ou None)."""
    valor = (props.get(nome) or {}).get("status")
    return valor.get("name") if valor else None
