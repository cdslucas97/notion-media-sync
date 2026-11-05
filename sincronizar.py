"""
Comando ÚNICO e sem perguntas: sincroniza FILMES e SÉRIES de uma vez.

Feito para o Agendador de Tarefas do Windows (mas pode ser rodado à mão):

    python sincronizar.py                     # padrão: completa, adiciona novos, arquiva removidos
    python sincronizar.py --remocoes manter   # nunca manda nada para a lixeira
    python sincronizar.py --sempre            # roda mesmo sem export novo

O que acontece sozinho:
- traz da pasta Downloads o export novo da sua lista (ver core/csv_loader.py);
- se o export mais recente já foi sincronizado com sucesso, encerra sem chamar
  nenhuma API (curto-circuito — a menos que use --sempre);
- roda os dois scripts no modo não-assistido: adiciona os novos, religa trocas de ID
  e manda para a lixeira o que saiu da lista — até 10 páginas por vez; acima disso,
  nada é removido e o log pede que você rode o script à mão para confirmar;
- grava os logs de sempre em logs/ e, se algo inesperado acontecer, um
  logs/erro_*.txt com o detalhe.

Código de saída: 0 = tudo certo; 1 = houve falha (veja os logs).
"""

import argparse
import json
import os
import sys
import traceback
from datetime import datetime

from core import cli, csv_loader
from core.config import RAIZ_PROJETO

# Registro do último export sincronizado com sucesso (curto-circuito).
ARQUIVO_ESTADO = os.path.join(RAIZ_PROJETO, "data", "ultima_sincronizacao.json")


def _assinatura(caminho: str) -> dict:
    return {"csv": os.path.basename(caminho), "mtime": os.path.getmtime(caminho)}


def _ja_sincronizado(caminho: str) -> bool:
    try:
        with open(ARQUIVO_ESTADO, encoding="utf-8") as arquivo:
            estado = json.load(arquivo)
    except (OSError, ValueError):
        return False
    atual = _assinatura(caminho)
    return estado.get("csv") == atual["csv"] and estado.get("mtime") == atual["mtime"]


def _registrar_sucesso(caminho: str) -> None:
    os.makedirs(os.path.dirname(ARQUIVO_ESTADO), exist_ok=True)
    with open(ARQUIVO_ESTADO, "w", encoding="utf-8") as arquivo:
        json.dump({**_assinatura(caminho), "quando": datetime.now().isoformat(timespec="seconds")},
                  arquivo, ensure_ascii=False, indent=1)


def _rodar(nome: str, modulo) -> int:
    """Roda o main() de um script e devolve o código de saída (sem derrubar o outro)."""
    print(f"\n{'#' * cli.LARGURA}\n# {nome.upper()}\n{'#' * cli.LARGURA}")
    try:
        modulo.main()
        return 0
    except SystemExit as saida:
        return saida.code if isinstance(saida.code, int) else 1
    except Exception:  # noqa: BLE001 — registra e segue para o próximo script
        os.makedirs(os.path.join(RAIZ_PROJETO, "logs"), exist_ok=True)
        caminho = os.path.join(RAIZ_PROJETO, "logs", f"erro_{nome}_{datetime.now():%Y-%m-%d_%H%M%S}.txt")
        with open(caminho, "w", encoding="utf-8") as arquivo:
            arquivo.write(traceback.format_exc())
        print(f"❌ Erro inesperado em {nome} — detalhes em {os.path.relpath(caminho, RAIZ_PROJETO)}")
        return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Sincroniza filmes e séries sem perguntas.")
    cli.adicionar_argumentos(parser)
    parser.add_argument("--sempre", action="store_true",
                        help="roda mesmo que o export mais recente já tenha sido sincronizado")
    parser.add_argument("--so", choices=["filmes", "series"], help="roda só um dos dois")
    args = parser.parse_args()

    cli.ativar_modo_automatico(args.atualizacao, args.novos == "adicionar", args.remocoes == "arquivar")

    caminho_csv = csv_loader.descobrir_arquivo_csv()  # também traz o export novo de Downloads
    if not args.sempre and _ja_sincronizado(caminho_csv):
        print("✔️  Nenhum export novo desde a última sincronização — nada a fazer.")
        sys.exit(0)

    import atualizar_filmes_csv
    import atualizar_series

    codigos = []
    for nome, modulo in (("filmes", atualizar_filmes_csv), ("series", atualizar_series)):
        if args.so and args.so != nome:
            continue
        codigos.append(_rodar(nome, modulo))

    codigo = max(codigos, default=0)
    if codigo == 0 and not args.so:
        _registrar_sucesso(caminho_csv)
    sys.exit(codigo)


if __name__ == "__main__":
    main()
