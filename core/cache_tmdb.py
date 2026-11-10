"""
Cache local dos dados do TMDB por série (data/cache_tmdb.json).

Antes, toda rodada de séries fazia 2 chamadas ao TMDB para CADA série da base
(~557 chamadas para mudar 1 ou 2 itens). Agora cada série guarda o ID do TMDB e um
resumo (temporadas, episódios, datas, status) com a data da consulta, e só é
consultada de novo quando "vence":

- série em andamento (ou status desconhecido): a cada DIAS_EM_ANDAMENTO dias;
- série encerrada/cancelada: a cada DIAS_ENCERRADA dias (quase nunca muda);
- série que o TMDB não conhece: tenta de novo a cada DIAS_NAO_ENCONTRADA dias.

Com o ID já guardado, a consulta é 1 chamada (/tv/{id}) em vez de 2. Apagar o
arquivo força uma reconsulta completa na próxima rodada (é só um cache).
"""

import json
import os
from datetime import date

from core.config import RAIZ_PROJETO
from core.tmdb import TMDBClient, hoje, resumir_serie

ARQUIVO = os.path.join(RAIZ_PROJETO, "data", "cache_tmdb.json")

DIAS_EM_ANDAMENTO = 7
DIAS_ENCERRADA = 90
DIAS_NAO_ENCONTRADA = 7
STATUS_ENCERRADA = {"Ended", "Canceled"}


class CacheSeries:
    def __init__(self, caminho: str = ARQUIVO):
        self.caminho = caminho
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                self._dados = json.load(arquivo)
        except (OSError, ValueError):
            self._dados = {}
        self._alterado = False

    def obter(self, imdb_id: str):
        return self._dados.get(imdb_id)

    def vencido(self, imdb_id: str, data_hoje: str = None) -> bool:
        """True se a série precisa ser consultada de novo no TMDB."""
        entrada = self._dados.get(imdb_id)
        if not entrada:
            return True
        try:
            idade = (date.fromisoformat(data_hoje or hoje())
                     - date.fromisoformat(entrada.get("consultado_em", ""))).days
        except ValueError:
            return True
        resumo = entrada.get("resumo")
        if resumo is None:
            limite = DIAS_NAO_ENCONTRADA
        elif resumo.get("status") in STATUS_ENCERRADA:
            limite = DIAS_ENCERRADA
        else:
            limite = DIAS_EM_ANDAMENTO
        return idade >= limite

    def algum_vencido(self, ids) -> bool:
        return any(self.vencido(imdb_id) for imdb_id in ids)

    def guardar(self, imdb_id: str, tmdb_id, resumo) -> None:
        self._dados[imdb_id] = {"tmdb_id": tmdb_id, "resumo": resumo, "consultado_em": hoje()}
        self._alterado = True

    def salvar(self) -> None:
        """Grava o cache (troca atômica: um arquivo pela metade nunca substitui o bom)."""
        if not self._alterado:
            return
        os.makedirs(os.path.dirname(self.caminho), exist_ok=True)
        temporario = self.caminho + ".tmp"
        with open(temporario, "w", encoding="utf-8") as arquivo:
            json.dump(self._dados, arquivo, ensure_ascii=False, indent=1)
        os.replace(temporario, self.caminho)
        self._alterado = False


def resumo_da_serie(tmdb: TMDBClient, cache: CacheSeries, imdb_id: str):
    """
    Resumo do TMDB de uma série (dict) ou None se o TMDB não a conhece — usando o
    cache sempre que ele ainda vale. TMDBIndisponivel propaga (nada é gravado).
    Com o TMDB fora do ar desde o início da rodada, devolve o que houver no cache.
    """
    entrada = cache.obter(imdb_id)
    if entrada and not cache.vencido(imdb_id):
        return entrada.get("resumo")
    if tmdb.desligado:
        return entrada.get("resumo") if entrada else None

    tmdb_id = entrada.get("tmdb_id") if entrada else None
    dados = tmdb.detalhes_serie(tmdb_id) if tmdb_id is not None else None
    if dados is None:
        # Sem ID guardado, ou o ID guardado deixou de existir: procura de novo.
        tmdb_id = tmdb.buscar_tmdb_id(imdb_id)
        dados = tmdb.detalhes_serie(tmdb_id) if tmdb_id is not None else None
    resumo = resumir_serie(dados) if dados else None
    cache.guardar(imdb_id, tmdb_id, resumo)
    return resumo
