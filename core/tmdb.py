"""
Cliente da API do TMDB (The Movie Database).

O TMDB é a fonte dos dados estruturais das SÉRIES (temporadas, episódios e anos de
início/fim), que o CSV do IMDb não fornece. A busca tem dois passos: converter o ID
do IMDb no ID interno do TMDB (`/find`) e buscar os detalhes (`/tv/{id}`). O ID do
TMDB fica guardado em cache (core/cache_tmdb.py), então o 1º passo só acontece uma vez.

Contrato de erros (importante para nunca gravar lixo no Notion):
- título inexistente no TMDB → os métodos de busca devolvem None;
- chave inválida (HTTP 401) → TMDBAuthError;
- falha temporária que não se resolveu (rede, 5xx, 429 persistente, resposta que
  não é JSON, outro código HTTP) → TMDBIndisponivel. Quem chama deve tratar como
  "não deu para consultar agora" e NÃO gravar nada derivado do TMDB.
"""

import time
from datetime import date

import requests

API_BASE = "https://api.themoviedb.org/3"


class TMDBAuthError(Exception):
    """
    Erro de autenticação na API do TMDB (HTTP 401): chave inválida ou não autorizada.

    É levantado em vez de encerrar o processo na hora, para que o chamador decida o
    que fazer: abortar cedo com mensagem clara (validação no início) ou interromper
    o laço preservando o log do que já foi processado.
    """


class TMDBIndisponivel(Exception):
    """O TMDB não respondeu de forma utilizável após as novas tentativas."""


def _segundos_retry_after(resposta, padrao: float = 2.0) -> float:
    """Lê o cabeçalho Retry-After (segundos; aceita valor fracionário)."""
    try:
        return max(float(resposta.headers.get("Retry-After", padrao)), 0.5)
    except (TypeError, ValueError):
        return padrao


def resumir_serie(dados: dict) -> dict:
    """
    Extrai da resposta de /tv/{id} só o que o Notion usa (é isto que vai para o cache).

    Temporadas e episódios contam apenas o que JÁ FOI AO AR (a partir do último
    episódio exibido): `number_of_seasons`/`number_of_episodes` do TMDB incluem
    temporadas só anunciadas — por isso "True Detective" pulava de 4 para 5 antes
    da estreia. Sem episódio exibido informado, usa os totais do TMDB.
    """
    ultimo = dados.get("last_episode_to_air") or {}
    temporada = ultimo.get("season_number") or 0
    episodio = ultimo.get("episode_number") or 0
    if temporada > 0 and episodio > 0:
        anteriores = sum(s.get("episode_count") or 0 for s in dados.get("seasons") or []
                         if 0 < (s.get("season_number") or 0) < temporada)
        temporadas, episodios = temporada, anteriores + episodio
    else:
        temporadas, episodios = dados.get("number_of_seasons"), dados.get("number_of_episodes")
    return {
        "temporadas": temporadas or None,
        "episodios": episodios or None,
        "first_air_date": dados.get("first_air_date") or "",
        "last_air_date": dados.get("last_air_date") or "",
        "status": dados.get("status") or "",
    }


class TMDBClient:
    """Encapsula as buscas de séries na API do TMDB."""

    def __init__(self, api_key: str, idioma: str = "pt-BR"):
        self.api_key = api_key
        self.idioma = idioma
        # Reaproveita a conexão entre chamadas. Sem isso, cada GET abria uma conexão
        # TLS nova — foi o que fez a rodada de séries de 05/11 levar 11 minutos.
        self._sessao = requests.Session()
        # True quando o TMDB estava fora do ar no início: a rodada segue sem ele.
        self.desligado = False

    def verificar_chave(self) -> bool:
        """
        Valida a chave do TMDB logo no início do script (fail-fast).

        Chave inválida → encerra já, com mensagem clara. TMDB fora do ar → avisa,
        marca `desligado` e devolve False: o resto da rodada (lista, Status, notas)
        segue normalmente e só temporadas/episódios ficam para a próxima vez.
        """
        try:
            self._get(f"{API_BASE}/configuration", {})
            return True
        except TMDBAuthError as erro:
            print(f"❌ ERRO: {erro}")
            raise SystemExit(1)
        except TMDBIndisponivel as erro:
            print(f"⚠️  O TMDB não está respondendo agora ({erro}): temporadas e episódios não serão")
            print("   atualizados nesta rodada; o restante segue normalmente.")
            self.desligado = True
            return False

    def _get(self, url: str, params: dict, max_tentativas: int = 4) -> dict | None:
        """
        Faz um GET na API do TMDB com novas tentativas automáticas e devolve o JSON.

        - HTTP 200: devolve o JSON.
        - HTTP 404: devolve None (o recurso não existe no TMDB).
        - HTTP 401: chave inválida → TMDBAuthError.
        - HTTP 429 (limite de taxa): respeita o cabeçalho `Retry-After` e tenta de novo.
        - 5xx ou erro de rede: backoff exponencial e nova tentativa.
        - Esgotadas as tentativas, ou qualquer outro código/corpo inválido → TMDBIndisponivel.
        """
        params = {**params, "api_key": self.api_key, "language": self.idioma}
        motivo = "sem resposta"

        for tentativa in range(1, max_tentativas + 1):
            ultima = tentativa == max_tentativas
            try:
                resposta = self._sessao.get(url, params=params, timeout=30)
            except requests.RequestException as erro:
                # Só o NOME do erro: a mensagem completa traz a URL — com a api_key nela.
                motivo = f"erro de rede ({erro.__class__.__name__})"
                if not ultima:
                    time.sleep(2 ** tentativa)  # 2s, 4s, 8s
                continue

            if resposta.status_code == 401:
                raise TMDBAuthError(
                    "a chave do TMDB (TMDB_API_KEY) é inválida ou não foi autorizada.\n"
                    "   Confira a chave em https://www.themoviedb.org/settings/api"
                )

            if resposta.status_code == 404:
                return None

            if resposta.status_code == 429:
                motivo = "HTTP 429 (limite de taxa)"
                if not ultima:
                    time.sleep(_segundos_retry_after(resposta))
                continue

            if 500 <= resposta.status_code < 600:
                motivo = f"HTTP {resposta.status_code}"
                if not ultima:
                    time.sleep(2 ** tentativa)  # 2s, 4s, 8s
                continue

            if resposta.status_code != 200:
                raise TMDBIndisponivel(f"HTTP {resposta.status_code}")
            try:
                return resposta.json()
            except ValueError:
                raise TMDBIndisponivel("resposta inválida (não é JSON)") from None

        raise TMDBIndisponivel(motivo)

    def buscar_tmdb_id(self, imdb_id: str):
        """Converte o ID do IMDb no ID da série no TMDB (ou None, se o TMDB não a conhece)."""
        resultados = self._get(f"{API_BASE}/find/{imdb_id}", {"external_source": "imdb_id"}) or {}
        lista = resultados.get("tv_results", [])
        return lista[0]["id"] if lista else None

    def detalhes_serie(self, tmdb_id) -> dict | None:
        """Detalhes de uma série pelo ID do TMDB (ou None, se não existir mais)."""
        return self._get(f"{API_BASE}/tv/{tmdb_id}", {})

    def buscar_serie(self, imdb_id: str) -> dict | None:
        """Atalho sem cache: detalhes da série a partir do ID do IMDb (ou None)."""
        tmdb_id = self.buscar_tmdb_id(imdb_id)
        return self.detalhes_serie(tmdb_id) if tmdb_id is not None else None


def hoje() -> str:
    """Data de hoje (AAAA-MM-DD) — isolada para facilitar testes."""
    return date.today().isoformat()
