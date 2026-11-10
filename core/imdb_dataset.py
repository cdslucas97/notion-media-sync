"""
Nota oficial do IMDb pelos "IMDb Non-Commercial Datasets" (uso pessoal, gratuito).

O arquivo title.ratings.tsv.gz (~9 MB, atualizado diariamente pelo IMDb) traz a nota
do site de TODOS os títulos. Com ele, a coluna "IMDb" fica em dia mesmo sem um export
novo da lista — numa única requisição, sem consultar título por título.

- O arquivo fica em data/imdb/ e só é baixado de novo quando tem mais de
  DIAS_VALIDADE dias (e, mesmo assim, com GET condicional: se não mudou, nada vem).
- Sem internet ou sem o arquivo, a nota continua vindo do CSV (comportamento antigo).
- A nota do arquivo vale mais que a do CSV (é mais recente); o bypass vale mais que as duas.

Fonte: https://developer.imdb.com/non-commercial-datasets/
"""

import gzip
import os
import time
from email.utils import formatdate

import requests

from core.config import RAIZ_PROJETO

URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"
ARQUIVO = os.path.join(RAIZ_PROJETO, "data", "imdb", "title.ratings.tsv.gz")
DIAS_VALIDADE = 7

_NOTAS = {}  # {imdb_id: nota} dos títulos da sua lista, carregado por carregar()


def _idade_em_dias(caminho: str) -> float:
    return (time.time() - os.path.getmtime(caminho)) / 86400


def atualizar(forcar: bool = False) -> bool:
    """
    Baixa o arquivo de notas se o local estiver vencido. Devolve True se baixou um
    arquivo NOVO (as notas podem ter mudado); False se nada mudou ou se não deu.
    """
    existe = os.path.exists(ARQUIVO)
    if existe and not forcar and _idade_em_dias(ARQUIVO) < DIAS_VALIDADE:
        return False

    cabecalhos = {"If-Modified-Since": formatdate(os.path.getmtime(ARQUIVO), usegmt=True)} if existe else {}
    try:
        resposta = requests.get(URL, headers=cabecalhos, timeout=120, stream=True)
        if resposta.status_code == 304:
            os.utime(ARQUIVO)  # continua valendo: volta a contar a validade a partir de agora
            return False
        if resposta.status_code != 200:
            print(f"⚠️  Notas do IMDb: download recusado (HTTP {resposta.status_code}); "
                  "uso o arquivo anterior/CSV.")
            return False
        os.makedirs(os.path.dirname(ARQUIVO), exist_ok=True)
        temporario = ARQUIVO + ".tmp"
        with open(temporario, "wb") as arquivo:
            for pedaco in resposta.iter_content(chunk_size=1 << 16):
                arquivo.write(pedaco)
        os.replace(temporario, ARQUIVO)
    except (requests.RequestException, OSError) as erro:
        print(f"⚠️  Notas do IMDb: não consegui baixar ({erro.__class__.__name__}); "
              "uso o arquivo anterior/CSV.")
        return False
    print("✔️  Notas oficiais do IMDb atualizadas (datasets do IMDb).")
    return True


def carregar(ids) -> int:
    """
    Atualiza o arquivo (se vencido) e carrega as notas dos `ids` informados.
    Devolve quantas notas foram encontradas.
    """
    _NOTAS.clear()
    atualizar()
    if not os.path.exists(ARQUIVO):
        return 0
    procurados = set(ids)
    try:
        with gzip.open(ARQUIVO, "rt", encoding="utf-8") as arquivo:
            next(arquivo, None)  # cabeçalho: tconst, averageRating, numVotes
            for linha in arquivo:
                tconst, nota, _votos = linha.split("\t", 2)
                if tconst in procurados:
                    _NOTAS[tconst] = float(nota)
    except (OSError, EOFError, ValueError) as erro:
        print(f"⚠️  Notas do IMDb: arquivo local ilegível ({erro.__class__.__name__}); uso as do CSV.")
        _NOTAS.clear()
        return 0
    return len(_NOTAS)


def nota(imdb_id: str):
    """Nota oficial do IMDb carregada para o título (ou None: usar a do CSV)."""
    return _NOTAS.get(imdb_id)
