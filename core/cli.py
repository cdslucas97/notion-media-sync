"""
Interface de linha de comando (CLI) padronizada.

Reúne tudo o que é exibido no terminal e lido do usuário, para que os três
scripts tenham exatamente o mesmo menu, o mesmo painel de progresso e o mesmo
relatório final. Cada script apenas informa a descrição dos modos.
"""

import argparse
import re
import sys

LARGURA = 60  # largura padrão das linhas decorativas

# ----------------------------------------------------------------------
# Modo não-assistido (sem perguntas): ativado por flags na linha de comando.
# Sem flags, tudo continua interativo como antes.
# ----------------------------------------------------------------------
_AUTO = None  # dict com as respostas automáticas quando o modo está ativo


def ativar_modo_automatico(atualizacao: str = "COMPLETA", adicionar_novos: bool = True,
                           arquivar_removidos: bool = True) -> None:
    """Responde sozinho a todas as perguntas (usado pelo sincronizar.py e por --nao-assistido)."""
    global _AUTO
    _AUTO = {"modo": atualizacao.upper(), "novos": adicionar_novos, "arquivar": arquivar_removidos}


def modo_automatico() -> bool:
    return _AUTO is not None


def _tem_terminal() -> bool:
    """Há alguém num terminal para responder? (Rodando sem janela, como pelo pythonw, não há.)"""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def remocoes_aguardando(quantidade: int, limite_simples: int) -> bool:
    """True se, no modo sem perguntas e SEM terminal, as remoções passaram do limite e esperam você."""
    return bool(_AUTO and _AUTO["arquivar"] and quantidade > limite_simples and not _tem_terminal())


def adicionar_argumentos(parser: argparse.ArgumentParser) -> None:
    """Flags do modo não-assistido (comuns aos scripts e ao sincronizar.py)."""
    parser.add_argument("--atualizacao", choices=["completa", "parcial", "status"], default="completa",
                        help="tipo de atualização (padrão: completa)")
    parser.add_argument("--novos", choices=["adicionar", "pular"], default="adicionar",
                        help="itens novos da lista: adicionar todos ou pular (padrão: adicionar)")
    parser.add_argument("--remocoes", choices=["arquivar", "manter"], default="arquivar",
                        help="itens que saíram da lista: mandar para a lixeira (até 10 por vez) "
                             "ou manter (padrão: arquivar)")


def configurar_por_argumentos() -> None:
    """Lê as flags de um script individual; com --nao-assistido, nenhuma pergunta é feita."""
    parser = argparse.ArgumentParser(description="Sem flags, roda com o menu interativo.")
    parser.add_argument("--nao-assistido", action="store_true",
                        help="roda sem perguntas, com as opções abaixo")
    adicionar_argumentos(parser)
    args = parser.parse_args()
    if args.nao_assistido:
        ativar_modo_automatico(args.atualizacao, args.novos == "adicionar", args.remocoes == "arquivar")


def exibir_cabecalho(titulo: str) -> None:
    """Imprime o cabeçalho de abertura do script."""
    print("=" * LARGURA)
    print(titulo)
    print("=" * LARGURA)


def _prompt_opcoes(opcoes: tuple) -> str:
    """Monta um texto natural a partir das opções: ('1','2','3') -> '1, 2 ou 3'."""
    return ", ".join(opcoes[:-1]) + f" ou {opcoes[-1]}"


def menu_interativo(descricao_completa: str, descricao_parcial: str, exemplo_ids: str,
                    descricao_status: str = "", permite_status: bool = True,
                    passo_inicial: int = 1) -> tuple:
    """
    Pergunta o TIPO de atualização e COMO processar a fila.

    Parâmetros:
        descricao_completa   O que o modo COMPLETA atualiza.
        descricao_parcial    O que o modo PARCIAL atualiza.
        exemplo_ids          Exemplos de IDs para o modo de lista específica.
        descricao_status     O que o modo STATUS atualiza (usado se permite_status).
        permite_status       Se True, exibe a opção de atualizar apenas o Status
                             (não faz sentido no backup, que não tem a nota do IMDb).
        passo_inicial        Número do primeiro passo exibido (os scripts de CSV já
                             usaram o passo 1 para a sincronização, então passam 2).

    Retorna a tupla (modo, pausar_blocos, tamanho_bloco, lista_ids).
    O modo pode ser "COMPLETA", "PARCIAL" ou "STATUS".
    """
    if _AUTO:
        modo = _AUTO["modo"] if (permite_status or _AUTO["modo"] != "STATUS") else "COMPLETA"
        print(f"\n[PASSO {passo_inicial}] Modo não-assistido: atualização {modo}, base inteira.")
        return modo, False, 100, []

    passo_tipo = passo_inicial
    passo_fluxo = passo_inicial + 1

    # ---- Tipo de atualização ----
    print(f"\n[PASSO {passo_tipo}] Selecione o tipo de atualização:")
    print(f"  [ 1 ] COMPLETA -> {descricao_completa}")
    print(f"  [ 2 ] PARCIAL  -> {descricao_parcial}")
    if permite_status:
        print(f"  [ 3 ] STATUS   -> {descricao_status}")

    opcoes_tipo = ("1", "2", "3") if permite_status else ("1", "2")
    mapa_modo = {"1": "COMPLETA", "2": "PARCIAL", "3": "STATUS"}
    while True:
        escolha = input(f"Digite {_prompt_opcoes(opcoes_tipo)}: ").strip()
        if escolha in opcoes_tipo:
            modo = mapa_modo[escolha]
            break
        print("❌ Entrada inválida.")

    # ---- Como processar a fila ----
    print(f"\n[PASSO {passo_fluxo}] Como deseja processar a fila?")
    print("  [ 1 ] Toda a base (processamento contínuo até o fim)")
    print("  [ 2 ] Toda a base (em blocos de 1 a 100, com pausa para confirmação)")
    print("  [ 3 ] Lista específica (informar os códigos IMDb manualmente)")

    opcoes_fluxo = ("1", "2", "3")
    while True:
        fluxo = input(f"Digite {_prompt_opcoes(opcoes_fluxo)}: ").strip()
        if fluxo in opcoes_fluxo:
            break
        print("❌ Entrada inválida.")

    lista_ids = []
    pausar_blocos = False
    tamanho_bloco = 100

    if fluxo == "3":
        print(f"\n📝 Informe os IDs do IMDb separados por vírgula (ex.: {exemplo_ids})")
        print("   (também vale colar os links do IMDb)")
        while not lista_ids:
            entrada = input("IDs: ").strip()
            # Extrai os códigos tt… (aceita links colados e maiúsculas) sem repetir.
            lista_ids = list(dict.fromkeys(re.findall(r"tt\d+", entrada.lower())))
            if not lista_ids:
                print("❌ Nenhum ID válido detectado (formato: tt1234567). Tente de novo.")
    else:
        pausar_blocos = (fluxo == "2")
        if pausar_blocos:
            tamanho_bloco = _perguntar_tamanho_bloco()

    return modo, pausar_blocos, tamanho_bloco, lista_ids


def confirmar(pergunta: str, chave_automatica: str = None) -> bool:
    """
    Pergunta genérica de Sim/Não. Retorna True para 'S'.
    No modo não-assistido, responde com a opção `chave_automatica` (ex.: "novos").
    """
    if _AUTO and chave_automatica:
        resposta = _AUTO[chave_automatica]
        print(f"{pergunta} (S/N): {'S' if resposta else 'N'}  [automático]")
        return resposta
    while True:
        resposta = input(f"{pergunta} (S/N): ").strip().upper()
        if resposta in ("S", "N"):
            return resposta == "S"
        print("❌ Responda com S ou N.")


def _perguntar_tamanho_bloco() -> int:
    """Pergunta quantos itens processar por bloco (limite de 100 imposto pelo Notion)."""
    while True:
        try:
            tamanho = int(input("\nQuantos itens por bloco? (informe um número de 1 a 100): ").strip())
            if 1 <= tamanho <= 100:
                return tamanho
            print("❌ Valor fora do intervalo. O Notion aceita de 1 a 100 itens por lote.")
        except ValueError:
            print("❌ Digite um número inteiro.")


def imprimir_progresso(processados: int, total) -> None:
    """Exibe o painel de progresso entre blocos."""
    restantes = total - processados if isinstance(total, int) else "Desconhecido"
    print("\n" + "-" * LARGURA)
    print(f"📋  PROGRESSO  ·  Processados: {processados}  ·  Restantes: {restantes}  ·  Total: {total}")
    print("-" * LARGURA)


def confirmar_proximo_lote(tamanho: int) -> bool:
    """Pergunta se o usuário autoriza processar o próximo bloco. Retorna True/False."""
    while True:
        resposta = input(f"Autorizar o próximo lote de {tamanho} itens? (S/N): ").strip().upper()
        if resposta in ("S", "N"):
            return resposta == "S"
        print("❌ Comando não reconhecido. Digite 'S' ou 'N'.")


def _linha_relatorio(rotulo: str, valor) -> None:
    """
    Imprime uma linha 'rótulo ......... valor' com o valor alinhado em coluna fixa.
    O alinhamento é feito sobre o texto (sem emojis no meio), para não depender da
    largura de emojis — que varia entre terminais e desalinharia a coluna.
    """
    print(f"  {rotulo:.<32} {valor}")


# No relatório de tela, lista no máximo esta quantidade de itens atualizados
# (o arquivo de log guarda a lista completa, sem corte).
MAX_LISTAGEM_RELATORIO = 30


def imprimir_relatorio(sucessos: int, inalterados: int, sucessos_log: list,
                       falhas: list, caminho_log: str = None, *, ignorados: list = None,
                       avisos: list = None, interrompido: str = "", passo1: dict = None) -> None:
    """Imprime o relatório de auditoria ao final da execução."""
    ignorados = ignorados or []
    avisos = avisos or []
    print("\n" + "=" * LARGURA)
    print("📊  RELATÓRIO DE EXECUÇÃO DA SESSÃO")
    print("=" * LARGURA)
    if interrompido:
        print(f"  ⚠️  Execução interrompida: {interrompido}")
    for rotulo, quantidade in (passo1 or {}).items():
        if quantidade:
            _linha_relatorio(f"{rotulo} ", quantidade)
    _linha_relatorio("Atualizados com sucesso ", sucessos)
    _linha_relatorio("Inalterados (já em dia) ", inalterados)
    if ignorados:
        _linha_relatorio("Ignorados (fora da lista) ", len(ignorados))
    _linha_relatorio("Falhas / não processados ", len(falhas))

    if sucessos_log:
        print("\n--- Itens atualizados e o que mudou ---")
        for indice, (nome, mudancas) in enumerate(sucessos_log[:MAX_LISTAGEM_RELATORIO], start=1):
            print(f"  {indice:>3}. {nome}")
            for mudanca in mudancas:
                print(f"        - {mudanca}")
        restantes = len(sucessos_log) - MAX_LISTAGEM_RELATORIO
        if restantes > 0:
            print(f"  ... e mais {restantes} item(ns) — veja o log completo.")

    if ignorados:
        print("\n--- Ignorados (saíram da lista do IMDb e não foram removidos) ---")
        for item in ignorados:
            print(f"  - {item}")

    if avisos:
        print("\n--- Avisos ---")
        for aviso in avisos:
            print(f"  - {aviso}")

    if falhas:
        print("\n--- Entradas não processadas ---")
        for falha in falhas:
            print(f"  - {falha}")

    if caminho_log:
        print(f"\n📄 Log detalhado salvo em: {caminho_log}")
    print("=" * LARGURA)


def perguntar_adicionar(indice: int, total: int, descricao: str) -> str:
    """
    Pergunta se um item novo deve ser adicionado ao Notion.
    Retorna 'S' (sim), 'N' (não), 'T' (adicionar todos os restantes) ou 'C' (cancelar).
    """
    if _AUTO:
        return "T"  # só chega aqui se o modo automático escolheu adicionar os novos
    print(f"\n[{indice}/{total}] {descricao}")
    while True:
        resposta = input("Adicionar ao Notion? [S]im / [N]ão / [T]odos / [C]ancelar: ").strip().upper()
        if resposta in ("S", "N", "T", "C"):
            return resposta
        print("❌ Responda com S, N, T ou C.")


def imprimir_relatorio_sincronizacao(adicionados: int, ignorados: int, falhas: list) -> None:
    """Imprime o relatório ao final da sincronização de itens novos."""
    print("\n" + "=" * LARGURA)
    print("📊  RELATÓRIO DE SINCRONIZAÇÃO (ITENS NOVOS)")
    print("=" * LARGURA)
    _linha_relatorio("Adicionados ao Notion ", adicionados)
    _linha_relatorio("Ignorados (você não quis) ", ignorados)
    _linha_relatorio("Falhas ", len(falhas))

    if falhas:
        print("\n--- Detalhamento das falhas ---")
        for falha in falhas:
            print(f"  - {falha}")
    print("=" * LARGURA)


# ----------------------------------------------------------------------
# Reconciliação (PASSO 1): itens que saíram da lista e trocas de ID
# ----------------------------------------------------------------------
def exibir_plano_reconciliacao(plano) -> None:
    """Lista, antes de qualquer escrita, o que a reconciliação encontrou."""
    if plano.vazio:
        print("✔️  Nada saiu da sua lista e nenhum ID do IMDb mudou.")
        return

    if plano.trocas:
        print(f"\n🔁 {len(plano.trocas)} troca(s) de ID no IMDb (mesmo título, código tt… novo):")
        for troca in plano.trocas:
            print(f"   - {troca.descricao}: {troca.id_antigo} → {troca.id_novo}")
            if troca.duplicata:
                print("     ↳ já existe uma cópia com o ID novo, criada depois. Esta página (com o que")
                print("       você marcou à mão) é mantida e religada; a cópia vai para a lixeira.")

    if plano.remocoes:
        print(f"\n🗑️  {len(plano.remocoes)} item(ns) saíram da sua lista do IMDb:")
        for remocao in plano.remocoes[:MAX_LISTAGEM_RELATORIO]:
            print(f"   - {remocao.descricao} [{remocao.imdb_id}]")
        if len(plano.remocoes) > MAX_LISTAGEM_RELATORIO:
            print(f"   ... e mais {len(plano.remocoes) - MAX_LISTAGEM_RELATORIO}.")

    if plano.ambiguos:
        print(f"\n❓ {len(plano.ambiguos)} caso(s) ambíguo(s) — nada será feito com eles; confira à mão:")
        for texto in plano.ambiguos:
            print(f"   - {texto}")


def confirmar_arquivamento(quantidade: int, limite_simples: int, limite_bloqueio: int) -> bool:
    """
    Pede autorização para mover `quantidade` páginas para a lixeira do Notion.

    - Até `limite_simples`: pergunta S/N.
    - Acima disso: exige digitar ARQUIVAR (evita confirmar no automático).
    - Acima de `limite_bloqueio`: recusa sem perguntar — tantos itens sumindo de uma
      vez indicam CSV errado (outra lista, export de avaliações, arquivo incompleto).
    - Modo automático: até `limite_simples`, aplica sem perguntar; acima, pede ARQUIVAR
      se houver terminal, senão não remove nada (vira pendência no log e na notificação).
    """
    if quantidade <= 0:
        return False
    if quantidade > limite_bloqueio:
        print(f"\n🛑 TRAVA DE SEGURANÇA: {quantidade} páginas sairiam de uma vez (limite: {limite_bloqueio}).")
        print("   Isso costuma indicar CSV errado (outra lista, export de 'Your Ratings' ou arquivo")
        print("   incompleto). Nada será removido. Confira o export e rode de novo.")
        return False

    if _AUTO:
        if not _AUTO["arquivar"]:
            print("\n[automático] --remocoes manter: nada vai para a lixeira.")
            return False
        if quantidade <= limite_simples:
            print(f"\n[automático] Movendo {quantidade} página(s) para a lixeira (backup em data/backup_remocoes/).")
            return True
        if not _tem_terminal():
            print(f"\n⚠️  [automático] São {quantidade} páginas (mais de {limite_simples}) e não há terminal")
            print("   para confirmar: nada é removido. Rode de novo num terminal e digite ARQUIVAR.")
            return False
        # Você está no terminal: é a única pergunta do modo automático (digitar ARQUIVAR, abaixo).

    print("\nAs páginas vão para a LIXEIRA do Notion (dá para restaurá-las de lá por 30 dias; se o")
    print("título voltar para a lista, o script mesmo as restaura). As propriedades de cada uma")
    print("(título, notas, Status, Tag...) são salvas antes em data/backup_remocoes/.")
    if quantidade > limite_simples:
        resposta = input(f"São {quantidade} páginas. Para confirmar, digite exatamente ARQUIVAR "
                         "(qualquer outra coisa cancela): ").strip()
        return resposta == "ARQUIVAR"
    return confirmar(f"Mover {quantidade} página(s) para a lixeira do Notion?")
