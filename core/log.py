"""
Geração do arquivo de log de cada execução.

Salva, na pasta `logs/`, um arquivo com a lista completa dos itens atualizados e
exatamente o que mudou em cada um — além das falhas. Resolve o problema de "rodei
e o terminal rolou": o registro fica gravado e pode ser consultado depois.
"""

import os
from datetime import datetime

from core.config import RAIZ_PROJETO

PASTA_LOGS = os.path.join(RAIZ_PROJETO, "logs")

# Diário "em andamento": cada evento (adicionado, religado, removido, atualizado,
# falha) é anotado na hora. Se a execução for encerrada à força (janela fechada,
# PC desligado), este arquivo fica como registro do que já tinha sido feito; numa
# execução normal ele é apagado quando o log final é gravado.
_DIARIO = None


def iniciar_diario(prefixo: str, titulo: str) -> None:
    global _DIARIO
    try:
        os.makedirs(PASTA_LOGS, exist_ok=True)
        _DIARIO = os.path.join(PASTA_LOGS, f"{prefixo}_{datetime.now():%Y-%m-%d_%H%M%S}_EM_ANDAMENTO.txt")
        with open(_DIARIO, "w", encoding="utf-8") as arquivo:
            arquivo.write(f"{titulo}\nInício: {datetime.now():%d/%m/%Y %H:%M:%S}\n")
            arquivo.write("(Se este arquivo ficou para trás, a execução foi encerrada à força: abaixo,\n"
                          " o que já tinha sido gravado no Notion.)\n\n")
    except OSError:
        _DIARIO = None


def evento(texto: str) -> None:
    """Anota um evento no diário em andamento (sem efeito se não houver diário)."""
    if not _DIARIO:
        return
    try:
        with open(_DIARIO, "a", encoding="utf-8") as arquivo:
            arquivo.write(f"{datetime.now():%H:%M:%S}  {texto}\n")
    except OSError:
        pass


def _encerrar_diario() -> None:
    global _DIARIO
    if _DIARIO:
        try:
            os.remove(_DIARIO)
        except OSError:
            pass
    _DIARIO = None


def _secao(arquivo, titulo: str, itens: list) -> None:
    """Escreve uma seção numerada ('TÍTULO (n)' + lista), se houver itens."""
    if not itens:
        return
    arquivo.write(f"{titulo} ({len(itens)})\n")
    arquivo.write("-" * 60 + "\n")
    for indice, item in enumerate(itens, start=1):
        arquivo.write(f"{indice}. {item}\n")
    arquivo.write("\n")


def salvar_execucao(titulo: str, sucessos_log: list, falhas_log: list,
                    prefixo: str = "execucao", adicionados_log: list = None, *,
                    religados_log: list = None, removidos_log: list = None,
                    ignorados_log: list = None, avisos_log: list = None,
                    restaurados_log: list = None, ambiguos_log: list = None,
                    inalterados: int = None, fonte: str = "", interrompido: str = "") -> str:
    """
    Grava o log da execução e devolve o caminho do arquivo.

    Um arquivo é gravado SEMPRE, mesmo quando nada mudou (registro da rodada);
    nesse caso, o log apenas anota que todos os itens já estavam em dia.

    `prefixo` vai no início do nome do arquivo para identificar de cara o tipo de
    execução (ex.: "filmes", "series"). Listas (todas opcionais, exceto as duas
    primeiras):
      adicionados_log  nomes dos itens adicionados (sincronização);
      religados_log    páginas religadas a um novo ID do IMDb (troca de ID);
      removidos_log    páginas movidas para a lixeira (saíram da lista);
      sucessos_log     tuplas (nome, [mudanças]) dos itens atualizados;
      ignorados_log    itens não processados por decisão (ex.: fora da lista);
      avisos_log       observações que não são falha (ex.: série sem dados no TMDB);
      restaurados_log  páginas tiradas da lixeira (o título voltou para a lista);
      ambiguos_log     casos que a reconciliação deixou para você conferir à mão;
      falhas_log       descrição de cada falha.
    """
    adicionados_log = adicionados_log or []
    religados_log = religados_log or []
    removidos_log = removidos_log or []
    ignorados_log = ignorados_log or []
    avisos_log = avisos_log or []
    restaurados_log = restaurados_log or []
    ambiguos_log = ambiguos_log or []

    os.makedirs(PASTA_LOGS, exist_ok=True)
    agora = datetime.now()
    caminho = os.path.join(PASTA_LOGS, f"{prefixo}_{agora:%Y-%m-%d_%H%M%S}.txt")

    with open(caminho, "w", encoding="utf-8") as arquivo:
        arquivo.write(f"{titulo}\n")
        arquivo.write(f"Execução em {agora:%d/%m/%Y %H:%M:%S}\n")
        if fonte:
            arquivo.write(f"Fonte: {fonte}\n")
        if inalterados is not None:
            arquivo.write(f"Resumo: {len(adicionados_log)} adicionado(s) · {len(religados_log)} religado(s) · "
                          f"{len(removidos_log)} removido(s) · {len(sucessos_log)} atualizado(s) · "
                          f"{inalterados} inalterado(s) · {len(falhas_log)} falha(s)\n")
        if interrompido:
            arquivo.write(f"⚠️ Execução interrompida: {interrompido}\n")
        arquivo.write("=" * 60 + "\n\n")

        # Rodada sem nenhum evento: registra mesmo assim, deixando claro o desfecho.
        if not any((adicionados_log, religados_log, removidos_log, sucessos_log, ignorados_log,
                    avisos_log, falhas_log, restaurados_log, ambiguos_log)):
            arquivo.write("Nenhuma alteração: todos os itens já estavam em dia.\n")
            _encerrar_diario()
            return os.path.relpath(caminho, RAIZ_PROJETO)

        _secao(arquivo, "ADICIONADOS", adicionados_log)
        _secao(arquivo, "RESTAURADOS DA LIXEIRA (voltaram para a lista)", restaurados_log)
        _secao(arquivo, "RELIGADOS A UM NOVO ID DO IMDb", religados_log)
        _secao(arquivo, "REMOVIDOS (movidos para a lixeira do Notion)", removidos_log)

        arquivo.write(f"ATUALIZADOS ({len(sucessos_log)})\n")
        arquivo.write("-" * 60 + "\n")
        for indice, (nome, mudancas) in enumerate(sucessos_log, start=1):
            arquivo.write(f"{indice}. {nome}\n")
            for mudanca in mudancas:
                arquivo.write(f"    - {mudanca}\n")

        if ignorados_log or avisos_log or ambiguos_log:
            arquivo.write("\n")
        _secao(arquivo, "IGNORADOS", ignorados_log)
        _secao(arquivo, "AVISOS", avisos_log)
        _secao(arquivo, "CONFERIR À MÃO (casos ambíguos — nada foi feito)", ambiguos_log)

        if falhas_log:
            arquivo.write(f"\nFALHAS ({len(falhas_log)})\n")
            arquivo.write("-" * 60 + "\n")
            for falha in falhas_log:
                arquivo.write(f"- {falha}\n")

    _encerrar_diario()
    return os.path.relpath(caminho, RAIZ_PROJETO)
