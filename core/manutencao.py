"""
Manutenção local: backup da base do Notion e limpeza de arquivos antigos.

- Backup: a cada execução, as páginas lidas do Notion (estado ANTES de qualquer
  escrita) são salvas compactadas em data/backup_notion/ — sua base fica guardada
  fora do Notion também. Ficam os últimos MANTER_BACKUPS por base.
- Retenção (rodada pelo sincronizar.py): mantém os MANTER_EXPORTS exports mais
  recentes em data/ e os MANTER_LOGS logs mais recentes de cada tipo em logs/.
  Os backups de remoção (data/backup_remocoes/) nunca são apagados: são eles que
  permitem restaurar da lixeira um item que volta para a lista.
"""

import glob
import gzip
import json
import os
from datetime import datetime

from core.config import RAIZ_PROJETO

PASTA_BACKUP_BASE = os.path.join(RAIZ_PROJETO, "data", "backup_notion")
MANTER_BACKUPS = 10
MANTER_EXPORTS = 30
MANTER_LOGS = 100


def _podar(arquivos: list, manter: int) -> int:
    """Apaga os arquivos mais antigos além dos `manter` mais recentes; devolve quantos apagou."""
    apagados = 0
    for caminho in sorted(arquivos, key=os.path.getmtime, reverse=True)[manter:]:
        try:
            os.remove(caminho)
            apagados += 1
        except OSError:
            pass
    return apagados


def salvar_backup_base(paginas: list, prefixo: str) -> None:
    """Grava as páginas lidas do Notion em data/backup_notion/<prefixo>_<data>.json.gz."""
    try:
        os.makedirs(PASTA_BACKUP_BASE, exist_ok=True)
        caminho = os.path.join(PASTA_BACKUP_BASE, f"{prefixo}_{datetime.now():%Y-%m-%d_%H%M%S}.json.gz")
        with gzip.open(caminho, "wt", encoding="utf-8") as arquivo:
            json.dump(paginas, arquivo, ensure_ascii=False)
        _podar(glob.glob(os.path.join(PASTA_BACKUP_BASE, f"{prefixo}_*.json.gz")), MANTER_BACKUPS)
    except OSError as erro:
        print(f"⚠️  Não consegui salvar o backup local da base ({erro.__class__.__name__}).")


def aplicar_retencao() -> int:
    """Limpa exports e logs antigos (ver docstring do módulo). Devolve quantos arquivos apagou."""
    apagados = _podar(glob.glob(os.path.join(RAIZ_PROJETO, "data", "*.csv")), MANTER_EXPORTS)
    for prefixo in ("filmes", "series", "erro"):
        apagados += _podar(glob.glob(os.path.join(RAIZ_PROJETO, "logs", f"{prefixo}_*.txt")), MANTER_LOGS)
    return apagados
