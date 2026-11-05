"""
Cliente Trakt mínimo — utilitário da MIGRAÇÃO ÚNICA (Fase 1).

Concentra a parte de comunicação com o Trakt que os dois scripts de migração
compartilham:

- Autenticação OAuth pelo fluxo OOB ("out-of-band", redirect
  `urn:ietf:wg:oauth:2.0:oob`): você aprova o app no navegador e cola de volta o
  código exibido pelo Trakt. Sem servidor local.
- Persistência do token em `.trakt_token.json` (fora do controle de versão —
  coberto por `.trakt_token*` no .gitignore). O token só é RENOVADO quando
  expirado (o CLAUDE.md avisa: reautenticar tem rate limit não documentado).
- `request()` com no MÁXIMO 1 requisição/segundo e retry/backoff em HTTP 429 e 5xx.

⚠️ Este NÃO é o adaptador de produção do Trakt (fase futura). É um utilitário de
migração, deliberadamente isolado do núcleo `core/`.

Uso direto (pré-autorizar o token antes de rodar os demais scripts):
    python scripts/trakt_client.py
"""

import json
import os
import sys
import time
import webbrowser
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv

# Carrega .env para ler as credenciais do app OAuth (TRAKT_CLIENT_ID/SECRET).
load_dotenv()

API_BASE = "https://api.trakt.tv"
REDIRECT_OOB = "urn:ietf:wg:oauth:2.0:oob"
TOKEN_FILE = ".trakt_token.json"

# Pausa mínima entre requisições. O limite crítico é POST 1/segundo; aplicamos o
# mesmo teto aos GETs (folgado frente a 1.000 GET/5min) para simplificar.
PAUSA_ENTRE_REQUISICOES = 1.0

# Renova o token com esta antecedência (segundos) antes do vencimento real, para
# nunca esbarrar num token recém-expirado no meio de uma migração.
MARGEM_RENOVACAO = 24 * 3600  # 1 dia

CLIENT_ID = os.getenv("TRAKT_CLIENT_ID")
CLIENT_SECRET = os.getenv("TRAKT_CLIENT_SECRET")


class TraktAuthError(Exception):
    """Falha de autenticação/autorização com o Trakt (credenciais ou token)."""


# ----------------------------------------------------------------------
# Credenciais do app e persistência do token
# ----------------------------------------------------------------------
def _validar_credenciais_app() -> None:
    """Garante que o Client ID/Secret do app OAuth estão no .env (fail-fast)."""
    faltando = [n for n, v in (("TRAKT_CLIENT_ID", CLIENT_ID),
                               ("TRAKT_CLIENT_SECRET", CLIENT_SECRET)) if not v]
    if faltando:
        print("❌ ERRO: crie o app OAuth em https://trakt.tv/oauth/applications/new")
        print("   (Redirect URI: urn:ietf:wg:oauth:2.0:oob) e preencha no .env:")
        for nome in faltando:
            print(f"   - {nome}")
        sys.exit(1)


def _carregar_token() -> dict | None:
    """Lê o token salvo em disco, ou None se ainda não houver."""
    if not os.path.exists(TOKEN_FILE):
        return None
    with open(TOKEN_FILE, "r", encoding="utf-8") as arquivo:
        return json.load(arquivo)


def _salvar_token(token: dict) -> None:
    """Grava o token em disco (arquivo ignorado pelo git)."""
    with open(TOKEN_FILE, "w", encoding="utf-8") as arquivo:
        json.dump(token, arquivo, indent=2)
    print(f"🔑 Token salvo em {TOKEN_FILE} (fora do versionamento).")


def _token_expirado(token: dict) -> bool:
    """Indica se o token venceu (ou vence dentro da margem de segurança)."""
    validade = token.get("created_at", 0) + token.get("expires_in", 0)
    return time.time() > (validade - MARGEM_RENOVACAO)


# ----------------------------------------------------------------------
# Fluxo OAuth
# ----------------------------------------------------------------------
def _trocar_codigo_por_token(codigo: str) -> dict:
    """Troca o código de autorização (OOB) por um token de acesso."""
    resposta = requests.post(f"{API_BASE}/oauth/token", timeout=30, json={
        "code": codigo,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_OOB,
        "grant_type": "authorization_code",
    })
    if resposta.status_code != 200:
        raise TraktAuthError(
            f"falha ao trocar o código por token (HTTP {resposta.status_code}): "
            f"{resposta.text[:200]}")
    return resposta.json()


def _renovar_token(refresh_token: str) -> dict:
    """Renova o token usando o refresh_token (só quando o atual expirou)."""
    resposta = requests.post(f"{API_BASE}/oauth/token", timeout=30, json={
        "refresh_token": refresh_token,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_OOB,
        "grant_type": "refresh_token",
    })
    if resposta.status_code != 200:
        raise TraktAuthError(
            f"falha ao renovar o token (HTTP {resposta.status_code}): {resposta.text[:200]}\n"
            f"   Apague {TOKEN_FILE} e rode 'python scripts/trakt_client.py' para autorizar de novo.")
    return resposta.json()


def _autorizar_interativo() -> dict:
    """Conduz a primeira autorização (fluxo OOB) e devolve o token."""
    url = f"{API_BASE}/oauth/authorize?" + urlencode({
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_OOB,
    })
    print("\n🔐 Autorização do Trakt necessária.")
    print("   1) Abra este endereço no navegador (tentaremos abrir automaticamente):")
    print(f"      {url}")
    print("   2) Clique em 'Yes' para autorizar o app.")
    print("   3) Copie o CÓDIGO exibido pelo Trakt e cole abaixo.\n")
    try:
        webbrowser.open(url)
    except Exception:
        pass  # sem navegador disponível: o usuário abre o link manualmente

    codigo = input("Cole aqui o código de autorização do Trakt: ").strip()
    if not codigo:
        raise TraktAuthError("nenhum código informado; autorização cancelada.")
    token = _trocar_codigo_por_token(codigo)
    _salvar_token(token)
    print("✔️  Autorizado com sucesso.")
    return token


def autenticar() -> "TraktClient":
    """
    Devolve um TraktClient pronto para uso.

    Carrega o token salvo; se não houver, conduz a autorização interativa; se
    houver mas estiver expirado, renova. Só renova quando realmente necessário.
    """
    _validar_credenciais_app()
    token = _carregar_token()
    if token is None:
        token = _autorizar_interativo()
    elif _token_expirado(token):
        print("♻️  Token expirado — renovando...")
        token = _renovar_token(token["refresh_token"])
        _salvar_token(token)
    return TraktClient(token["access_token"])


# ----------------------------------------------------------------------
# Cliente HTTP
# ----------------------------------------------------------------------
class TraktClient:
    """Faz requisições autenticadas ao Trakt respeitando o limite de taxa."""

    def __init__(self, access_token: str):
        self.access_token = access_token
        self._ultima_requisicao = 0.0

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "trakt-api-version": "2",
            "trakt-api-key": CLIENT_ID,
            "Authorization": f"Bearer {self.access_token}",
        }

    def _throttle(self) -> None:
        """Espera o necessário para não exceder 1 requisição/segundo."""
        decorrido = time.monotonic() - self._ultima_requisicao
        if decorrido < PAUSA_ENTRE_REQUISICOES:
            time.sleep(PAUSA_ENTRE_REQUISICOES - decorrido)
        self._ultima_requisicao = time.monotonic()

    def request(self, metodo: str, caminho: str, *, params: dict = None,
                json_body: dict = None, max_tentativas: int = 5) -> requests.Response:
        """
        Requisição com throttle (1/s) e novas tentativas automáticas.

        - HTTP 429: respeita o cabeçalho `Retry-After`.
        - HTTP 5xx: backoff exponencial.
        - Demais códigos: devolve a resposta para o chamador decidir.
        """
        url = f"{API_BASE}{caminho}"
        resposta = None
        for tentativa in range(1, max_tentativas + 1):
            self._throttle()
            resposta = requests.request(metodo, url, headers=self._headers(),
                                        params=params, json=json_body, timeout=30)
            if resposta.status_code == 429:
                espera = int(resposta.headers.get("Retry-After", 2))
                print(f"   ⏳ 429 (limite de taxa): aguardando {espera}s...")
                time.sleep(espera)
                continue
            if 500 <= resposta.status_code < 600:
                time.sleep(2 ** tentativa)  # 2s, 4s, 8s...
                continue
            return resposta
        return resposta

    def coletar(self, caminho: str) -> list:
        """
        Faz um GET paginado e devolve a lista completa de itens.

        Usa `limit=1000` e segue o cabeçalho `X-Pagination-Page-Count` quando
        presente (endpoints /sync/watched não paginam; /sync/ratings e
        /sync/watchlist podem paginar em bases grandes).
        """
        itens = []
        pagina = 1
        while True:
            resposta = self.request("GET", caminho, params={"page": pagina, "limit": 1000})
            if resposta.status_code != 200:
                raise TraktAuthError(
                    f"GET {caminho} devolveu HTTP {resposta.status_code}: {resposta.text[:200]}")
            lote = resposta.json()
            itens.extend(lote)
            total_paginas = int(resposta.headers.get("X-Pagination-Page-Count", 1) or 1)
            if pagina >= total_paginas or not lote:
                break
            pagina += 1
        return itens


if __name__ == "__main__":
    # Execução direta: apenas pré-autoriza (ou renova) o token, para os demais
    # scripts já encontrarem o .trakt_token.json pronto.
    cliente = autenticar()
    resposta = cliente.request("GET", "/users/settings")
    if resposta.status_code == 200:
        usuario = resposta.json().get("user", {}).get("username", "(desconhecido)")
        print(f"✔️  Autenticado no Trakt como: {usuario}")
    else:
        print(f"⚠️  Token obtido, mas /users/settings devolveu HTTP {resposta.status_code}.")
