"""
Comando ÚNICO e sem perguntas: sincroniza FILMES e SÉRIES de uma vez.

Roda só quando você mandar (duplo clique em Sincronizar.bat, ou no terminal):

    python sincronizar.py                     # padrão: completa, adiciona novos, arquiva removidos
    python sincronizar.py --remocoes manter   # nunca manda nada para a lixeira
    python sincronizar.py --sempre            # roda tudo mesmo sem nada novo

O que acontece sozinho:
- traz da pasta Downloads o export novo da sua lista (ver core/csv_loader.py);
- decide o que precisa rodar, sem tocar no Notion:
    · export novo da lista ou notas oficiais do IMDb atualizadas → filmes e séries;
    · só alguma série "vencida" no cache do TMDB → só séries;
    · nada disso → encerra na hora (curto-circuito);
- roda os scripts no modo não-assistido: adiciona os novos, restaura da lixeira o que
  voltou, religa trocas de ID e manda para a lixeira o que saiu da lista — até 10
  páginas sem perguntar; acima disso, pede que você digite ARQUIVAR (a única pergunta;
  sem terminal, nada é removido e o log e a notificação avisam);
- limpa exports/logs antigos (core/manutencao.py) e mostra uma notificação do Windows
  quando algo aconteceu (ou precisa da sua atenção).

Código de saída: 0 = tudo certo; 1 = houve falha (veja os logs).
"""

import argparse
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime

from core import cache_tmdb, cli, csv_loader, imdb_dataset, manutencao, runner
from core.config import RAIZ_PROJETO

# Registro da última sincronização bem-sucedida (curto-circuito).
ARQUIVO_ESTADO = os.path.join(RAIZ_PROJETO, "data", "ultima_sincronizacao.json")


def _mtime(caminho: str):
    return os.path.getmtime(caminho) if os.path.exists(caminho) else None


def _estado_atual(caminho_csv: str) -> dict:
    return {"csv": os.path.basename(caminho_csv), "mtime": _mtime(caminho_csv),
            "notas_mtime": _mtime(imdb_dataset.ARQUIVO)}


def _estado_salvo() -> dict:
    try:
        with open(ARQUIVO_ESTADO, encoding="utf-8") as arquivo:
            return json.load(arquivo)
    except (OSError, ValueError):
        return {}


def _registrar_sucesso(caminho_csv: str) -> None:
    os.makedirs(os.path.dirname(ARQUIVO_ESTADO), exist_ok=True)
    with open(ARQUIVO_ESTADO, "w", encoding="utf-8") as arquivo:
        json.dump({**_estado_atual(caminho_csv), "quando": datetime.now().isoformat(timespec="seconds")},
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
        runner.RESUMOS.append({"base": nome.capitalize(), "falhas": 1, "interrompido": "erro inesperado"})
        return 1


# ----------------------------------------------------------------------
# Notificação do Windows (só PowerShell nativo; nenhuma dependência nova)
# ----------------------------------------------------------------------
_SCRIPT_TOAST = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$linhas = @($env:NMS_L1, $env:NMS_L2, $env:NMS_L3) | Where-Object { $_ } | ForEach-Object { "<text>" + [Security.SecurityElement]::Escape($_) + "</text>" }
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'>" + ($linhas -join '') + "</binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def notificar(linhas: list) -> None:
    """Mostra uma notificação do Windows (até 3 linhas). Falhas são ignoradas."""
    ambiente = {**os.environ, **{f"NMS_L{i}": texto for i, texto in enumerate(linhas[:3], start=1)}}
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT_TOAST],
                       env=ambiente, timeout=30, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


def _linha_resumo(resumo: dict) -> str:
    partes = []
    for chave, rotulo in (("adicionados", "+{} novo(s)"), ("removidos", "{} p/ lixeira"),
                          ("religados", "{} religado(s)"), ("atualizados", "{} atualizado(s)"),
                          ("conferir", "{} a conferir"), ("aguardando", "{} esperando ARQUIVAR"),
                          ("falhas", "{} falha(s)")):
        if resumo.get(chave):
            partes.append(rotulo.format(resumo[chave]))
    if resumo.get("interrompido"):
        partes.append("interrompido")
    return f"{resumo['base']}: " + (" · ".join(partes) if partes else "em dia")


def _notificar_resultado(caminho_csv: str) -> None:
    resumos = runner.RESUMOS
    houve_algo = any(r.get(c) for r in resumos for c in
                     ("adicionados", "removidos", "religados", "atualizados", "conferir", "aguardando",
                      "falhas", "interrompido"))
    dias = csv_loader.idade_do_export(caminho_csv)
    antigo = dias > csv_loader.DIAS_EXPORT_ANTIGO
    if not (houve_algo or antigo):
        return
    atencao = any(r.get("falhas") or r.get("conferir") or r.get("aguardando") or r.get("interrompido")
                  for r in resumos)
    linhas = ["Notion Media Sync" + (" — veja os logs" if atencao else "")]
    linhas.append(" | ".join(_linha_resumo(r) for r in resumos))
    if any(r.get("aguardando") for r in resumos):
        linhas.append("Muitos títulos saíram da lista: rode Sincronizar.bat e digite ARQUIVAR.")
    if antigo:
        linhas.append(f"Seu export do IMDb tem {dias} dias: exporte a lista de novo.")
    notificar(linhas)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sincroniza filmes e séries sem perguntas.")
    cli.adicionar_argumentos(parser)
    parser.add_argument("--sempre", action="store_true",
                        help="roda filmes e séries mesmo sem nada novo")
    parser.add_argument("--so", choices=["filmes", "series"], help="roda só um dos dois")
    parser.add_argument("--sem-notificacao", action="store_true", help="não mostra a notificação do Windows")
    args = parser.parse_args()

    cli.ativar_modo_automatico(args.atualizacao, args.novos == "adicionar", args.remocoes == "arquivar")

    # O que precisa rodar? (nada aqui escreve no Notion)
    caminho_csv = csv_loader.descobrir_arquivo_csv()  # também traz o export novo de Downloads
    imdb_dataset.atualizar()                           # baixa as notas oficiais se vencidas
    salvo, atual = _estado_salvo(), _estado_atual(caminho_csv)
    motivos = []
    if (salvo.get("csv"), salvo.get("mtime")) != (atual["csv"], atual["mtime"]):
        motivos.append("export novo da lista")
    if atual["notas_mtime"] and salvo.get("notas_mtime") != atual["notas_mtime"]:
        motivos.append("notas oficiais do IMDb atualizadas")
    rodar_filmes = bool(motivos) or args.sempre
    rodar_series = rodar_filmes
    if not rodar_series:
        csv_db = csv_loader.carregar_csv(caminho_csv)
        ids_series = [i for i, linha in csv_db.items() if csv_loader.eh_serie(linha)]
        if cache_tmdb.CacheSeries().algum_vencido(ids_series):
            motivos.append("séries a reconsultar no TMDB")
            rodar_series = True

    if not (rodar_filmes or rodar_series):
        print("✔️  Nada novo (export, notas do IMDb e séries em dia) — nada a fazer.")
        manutencao.aplicar_retencao()
        sys.exit(0)
    print(f"▶️  Motivo: {', '.join(motivos) or 'execução forçada (--sempre)'}.")

    import atualizar_filmes_csv
    import atualizar_series

    codigos = []
    for nome, modulo, rodar in (("filmes", atualizar_filmes_csv, rodar_filmes),
                                ("series", atualizar_series, rodar_series)):
        if rodar and not (args.so and args.so != nome):
            codigos.append(_rodar(nome, modulo))

    codigo = max(codigos, default=0)
    if codigo == 0 and not args.so:
        _registrar_sucesso(caminho_csv)
    manutencao.aplicar_retencao()
    if not args.sem_notificacao:
        _notificar_resultado(caminho_csv)
    sys.exit(codigo)


if __name__ == "__main__":
    main()
