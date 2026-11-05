"""
Cliente da API do TMDB (The Movie Database).

O TMDB é usado em dois cenários:

- Séries: é a fonte de dados estruturais (número de temporadas, episódios e anos
  de início/fim), que o CSV do IMDb não fornece.
- Filmes (script de backup): é a fonte alternativa quando não se quer usar o CSV.

A busca acontece em dois passos: primeiro converte-se o ID universal do IMDb no
ID interno do TMDB (`/find`), depois buscam-se os detalhes completos (`/movie` ou
`/tv`).

Contrato de erros (importante para nunca gravar lixo no Notion):
- título inexistente no TMDB → os métodos `buscar_*` devolvem None;
- chave inválida (HTTP 401) → TMDBAuthError;
- falha temporária que não se resolveu (rede, 5xx, 429 persistente, resposta que
  não é JSON, outro código HTTP) → TMDBIndisponivel. Quem chama deve tratar como
  "não deu para consultar agora" e NÃO gravar nada derivado do TMDB.
"""

import sys
import time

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


class TMDBClient:
    """Encapsula as buscas de filmes e séries na API do TMDB."""

    def __init__(self, api_key: str, idioma: str = "pt-BR"):
        self.api_key = api_key
        self.idioma = idioma

    def verificar_chave(self) -> None:
        """
        Valida a chave do TMDB logo no início do script (fail-fast).

        Faz uma chamada leve ao endpoint `/configuration` (que exige autenticação).
        Se a chave for inválida, ou se o TMDB estiver fora do ar, encerra já com
        mensagem clara — antes de começar a processar item por item.
        """
        try:
            self._get(f"{API_BASE}/configuration", {})
        except TMDBAuthError as erro:
            print(f"❌ ERRO: {erro}")
            sys.exit(1)
        except TMDBIndisponivel as erro:
            print(f"❌ ERRO: o TMDB não está respondendo agora ({erro}). Tente novamente mais tarde.")
            sys.exit(1)

    def _get(self, url: str, params: dict, max_tentativas: int = 4) -> dict | None:
        """
        Faz um GET na API do TMDB com novas tentativas automáticas e devolve o JSON.

        - HTTP 200: devolve o JSON.
        - HTTP 404: devolve None (o recurso não existe no TMDB).
        - HTTP 401: chave inválida → TMDBAuthError.
        - HTTP 429 (limite de taxa): respeita o cabeçalho `Retry-After` e tenta de novo.
        - 5xx ou erro de rede: backoff exponencial e nova tentativa.
        - Esgotadas as tentativas, ou qualquer outro código/corpo inválido → TMDBIndisponivel.
          (Antes, o corpo de erro era devolvido como se fosse dado — e campos vazios
          podiam apagar temporadas/episódios já gravados no Notion.)
        """
        params = {**params, "api_key": self.api_key, "language": self.idioma}
        motivo = "sem resposta"

        for tentativa in range(1, max_tentativas + 1):
            ultima = tentativa == max_tentativas
            try:
                resposta = requests.get(url, params=params, timeout=30)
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

    def _encontrar_tmdb_id(self, imdb_id: str, chave_resultado: str):
        """
        Converte o ID do IMDb no ID interno do TMDB.

        `chave_resultado` indica onde procurar na resposta: "movie_results" para
        filmes ou "tv_results" para séries. Retorna o ID do TMDB ou None.
        """
        url = f"{API_BASE}/find/{imdb_id}"
        resultados = self._get(url, {"external_source": "imdb_id"}) or {}
        lista = resultados.get(chave_resultado, [])
        return lista[0]["id"] if lista else None

    def buscar_filme(self, imdb_id: str) -> dict | None:
        """
        Retorna os detalhes de um filme (incluindo a equipe técnica via `credits`)
        ou None se o filme não for encontrado no TMDB.
        """
        tmdb_id = self._encontrar_tmdb_id(imdb_id, "movie_results")
        if tmdb_id is None:
            return None

        # append_to_response=credits traz elenco e equipe na mesma chamada.
        return self._get(f"{API_BASE}/movie/{tmdb_id}", {"append_to_response": "credits"})

    def buscar_serie(self, imdb_id: str) -> dict | None:
        """
        Retorna os detalhes de uma série (temporadas, episódios, status, datas)
        ou None se a série não for encontrada no TMDB.
        """
        tmdb_id = self._encontrar_tmdb_id(imdb_id, "tv_results")
        if tmdb_id is None:
            return None

        return self._get(f"{API_BASE}/tv/{tmdb_id}", {})
