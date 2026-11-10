"""
Orquestrador do processamento.

Contém o laço genérico que é igual nos três scripts: percorrer a base do Notion
(ou uma lista específica de IDs), chamar a função de processamento de cada item,
contabilizar os resultados, respeitar o limite de taxa e abortar em caso de muitas
falhas seguidas.

A parte que muda de um script para outro — *como* cada item é transformado — é
recebida como uma função (`processar_item`). Assim, o entrypoint cuida apenas da
regra de negócio específica, e toda a "mecânica" do laço fica aqui.

`processar_item(imdb_id, page)` deve retornar uma tupla `(status, info)`:
    status -> SUCESSO, INALTERADO, IGNORADO ou FALHA (constantes deste módulo)
    info   -> lista das mudanças (SUCESSO), motivo (IGNORADO / FALHA) ou None (INALTERADO)

IGNORADO é para itens que não devem ser processados mas também não são erro (ex.:
página de um título que saiu da sua lista e você preferiu não remover). Não conta
para o aborto de segurança.
"""

import sys
import time
from dataclasses import dataclass, field

from core import cli, csv_loader, log, manutencao, notion, reconciliacao
from core.tmdb import TMDBAuthError

# Status possíveis devolvidos por `processar_item`.
SUCESSO = "SUCCESS"
INALTERADO = "UNCHANGED"
IGNORADO = "SKIPPED"
FALHA = "FAILURE"

# Pausa entre escritas para respeitar o limite de taxa do Notion (média de 3 req/s).
# Cada requisição já leva ~0,5–1 s; o retry trata um eventual HTTP 429.
PAUSA_ENTRE_ESCRITAS = 0.35
# Aborta a execução após esta quantidade de falhas consecutivas (proteção).
LIMITE_FALHAS_CONSECUTIVAS = 10


@dataclass
class Resultado:
    """Contadores e registros de uma execução do laço."""
    sucessos: int = 0
    inalterados: int = 0
    consecutivos: int = 0
    sucessos_log: list = field(default_factory=list)   # [(nome, [mudanças])]
    falhas_log: list = field(default_factory=list)     # [str]
    ignorados_log: list = field(default_factory=list)  # [str]
    interrompido: str = ""                              # motivo, se o laço parou antes do fim


def processar_base(client: notion.NotionClient, processar_item, *, pausar: bool,
                   tamanho_bloco: int, lista_ids: list,
                   nome_entidade: str, coluna_titulo: str, paginas: list = None) -> Resultado:
    """
    Executa o processamento e devolve um `Resultado`.

    `paginas` é a base já carregada em memória (os scripts de CSV a obtêm na
    varredura do PASSO 1 e a repassam, evitando uma segunda leitura completa).
    Quando None (caso do backup), a base é lida aqui, bloco a bloco.
    Encaminha para a rota de "lista específica" ou de "base completa" conforme
    `lista_ids` esteja preenchida ou não.
    """
    resultado = Resultado()

    # O resultado é mutado dentro das rotas; se o laço for interrompido no meio
    # (chave do TMDB inválida, Notion fora do ar, Ctrl+C), o que já foi acumulado
    # é preservado e ainda vai para o arquivo de log.
    try:
        if lista_ids:
            _rota_lista_especifica(client, processar_item, lista_ids, nome_entidade, resultado)
        else:
            _rota_base_completa(client, processar_item, pausar, tamanho_bloco,
                                nome_entidade, coluna_titulo, resultado, paginas)
    except (TMDBAuthError, notion.NotionErro) as erro:
        resultado.interrompido = str(erro)
        print(f"\n🛑 INTERROMPIDO: {erro}")
        print("   O log do que já foi processado até aqui será salvo mesmo assim.")
    except KeyboardInterrupt:
        resultado.interrompido = "interrompido pelo usuário (Ctrl+C)"
        print("\n⏹️  Interrompido pelo usuário. O log do que já foi processado será salvo.")

    return resultado


def _executar_item(processar_item, imdb_id: str, page: dict) -> tuple:
    """
    Chama `processar_item` isolando erros inesperados: um problema num único item
    (dado estranho, bug) vira FALHA daquele item — e o laço segue, com o log
    garantido — em vez de derrubar a rodada inteira. Erros de sistema (chave do
    TMDB, Notion fora do ar) e Ctrl+C continuam interrompendo o laço.
    """
    try:
        return processar_item(imdb_id, page)
    except (TMDBAuthError, notion.NotionErro):
        raise
    except Exception as erro:  # noqa: BLE001 — isolamento proposital por item
        return FALHA, f"erro inesperado: {erro.__class__.__name__}: {erro}"


def _avaliar_resultado(status: str, info, nome_log: str, resultado: Resultado,
                       imdb_id: str = None) -> None:
    """Imprime o desfecho de um item e atualiza os contadores/registros compartilhados."""
    # Em falhas e ignorados, o código IMDb vai junto: é o que você usa para achar o item.
    rotulo = f"{nome_log} [{imdb_id}]" if imdb_id and imdb_id != nome_log else nome_log
    if status == SUCESSO:
        mudancas = info or []
        print(f"[{' | '.join(mudancas)}] - [Atualizado]")
        resultado.sucessos_log.append((nome_log, mudancas))
        log.evento(f"ATUALIZADO {nome_log}: {' | '.join(mudancas)}")
        resultado.sucessos += 1
        resultado.consecutivos = 0
    elif status == INALTERADO:
        print("[Inalterado - nada a escrever]")
        resultado.inalterados += 1
        resultado.consecutivos = 0
    elif status == IGNORADO:
        # Neutro para o aborto de segurança: não é falha, mas também não prova que a API está ok.
        print(f"[Ignorado: {info}]")
        resultado.ignorados_log.append(f"{rotulo} ({info})")
    else:  # FALHA
        print(f"[Falha: {info}]")
        resultado.falhas_log.append(f"{rotulo} ({info})")
        log.evento(f"FALHA {rotulo}: {info}")
        resultado.consecutivos += 1


def _rota_lista_especifica(client, processar_item, lista_ids, nome_entidade, resultado) -> None:
    """Processa apenas os IDs informados manualmente pelo usuário."""
    print(f"\n🚀 Processamento direcionado: {len(lista_ids)} item(ns).")
    print("-" * cli.LARGURA)

    for contador, imdb_id in enumerate(lista_ids, start=1):
        print(f"{nome_entidade} {contador:04d} - ID [{imdb_id}]...", end=" ", flush=True)

        page = client.buscar_por_imdb_id(imdb_id)
        if not page:
            print("[Falha: não localizado no Notion]")
            resultado.falhas_log.append(f"{imdb_id} (ausente no Notion)")
        else:
            status, info = _executar_item(processar_item, imdb_id, page)
            _avaliar_resultado(status, info, imdb_id, resultado)

        # Cada iteração faz ao menos uma busca no Notion, então sempre pausa.
        time.sleep(PAUSA_ENTRE_ESCRITAS)


def _blocos_em_memoria(paginas, tamanho_bloco):
    """Fatia a base já carregada em memória: gera (bloco, ainda_ha_mais)."""
    for inicio in range(0, len(paginas), tamanho_bloco):
        yield paginas[inicio:inicio + tamanho_bloco], inicio + tamanho_bloco < len(paginas)


def _rota_base_completa(client, processar_item, pausar, tamanho_bloco,
                        nome_entidade, coluna_titulo, resultado, paginas=None) -> None:
    """Percorre toda a base do Notion, em blocos (lida uma única vez)."""
    if paginas is None:
        # Caso do backup (sem PASSO 1): uma única leitura, que já dá o total.
        paginas = client.carregar_base().paginas
    total = len(paginas)
    print(f"✔️  Base remota mapeada: {total} registro(s) no Notion.")

    print(f"\n🚀 Iniciando processamento contínuo...")

    contador = 1
    for bloco, has_more in _blocos_em_memoria(paginas, tamanho_bloco):
        for page in bloco:
            titulo = notion.ler_titulo(page.get("properties", {}), coluna_titulo) or "Título Desconhecido"
            imdb_id = notion.extrair_imdb_id(page)

            if not imdb_id:
                print(f"{nome_entidade} {contador:04d} - {titulo} - [Falha: URL inválida no Notion]")
                resultado.falhas_log.append(f"{titulo} (URL inválida no Notion)")
                resultado.consecutivos += 1
                contador += 1
                # Uma base só de URLs inválidas também deve disparar o aborto.
                if resultado.consecutivos >= LIMITE_FALHAS_CONSECUTIVAS:
                    print(f"\n🛑 ABORTO DE SEGURANÇA: {LIMITE_FALHAS_CONSECUTIVAS} falhas consecutivas.")
                    resultado.interrompido = f"aborto de segurança ({LIMITE_FALHAS_CONSECUTIVAS} falhas seguidas)"
                    return
                continue

            print(f"{nome_entidade} {contador:04d} - {titulo}...", end=" ", flush=True)
            status, info = _executar_item(processar_item, imdb_id, page)
            _avaliar_resultado(status, info, titulo, resultado, imdb_id)

            # Aborta se houver falhas demais em sequência (evita "queimar" a base).
            if resultado.consecutivos >= LIMITE_FALHAS_CONSECUTIVAS:
                print(f"\n🛑 ABORTO DE SEGURANÇA: {LIMITE_FALHAS_CONSECUTIVAS} falhas consecutivas.")
                resultado.interrompido = f"aborto de segurança ({LIMITE_FALHAS_CONSECUTIVAS} falhas seguidas)"
                return

            contador += 1
            # Só pausa quando houve tentativa de escrita; itens inalterados passam direto.
            if status in (SUCESSO, FALHA):
                time.sleep(PAUSA_ENTRE_ESCRITAS)

        # Pausa para confirmação entre blocos (somente no modo "em blocos").
        if has_more and pausar:
            cli.imprimir_progresso(contador - 1, total)
            if not cli.confirmar_proximo_lote(tamanho_bloco):
                print("Operação encerrada pelo usuário.")
                resultado.interrompido = "encerrado pelo usuário entre blocos"
                return


@dataclass
class Sincronizacao:
    """O que o PASSO 1 fez, e a base já atualizada em memória para a atualização."""
    paginas: list
    adicionados_log: list = field(default_factory=list)
    religados_log: list = field(default_factory=list)
    removidos_log: list = field(default_factory=list)
    falhas_log: list = field(default_factory=list)
    restaurados_log: list = field(default_factory=list)
    ambiguos_log: list = field(default_factory=list)
    # IDs novos de trocas de ID: nunca oferecidos como "item novo" (evita duplicata
    # se a religação falhar ou for barrada pela trava).
    ids_reservados: set = field(default_factory=set)
    # Páginas que saíram da fonte e esperam confirmação à mão (mais de 10 no modo sem perguntas).
    aguardando: int = 0


def reconciliar_lista(client, base, fonte: dict, eh_do_tipo, identidade, *,
                      coluna_titulo: str, coluna_ano: str, prefixo: str,
                      fonte_descricao: str = "") -> Sincronizacao:
    """
    Trata o que SAIU da fonte e o que só TROCOU DE ID (regras em core/reconciliacao.py):
    mostra o plano, pede confirmação para o que vai para a lixeira e aplica.

    Devolve uma `Sincronizacao` com as páginas que continuam na base (sem as
    arquivadas; com a URL nova nas religadas) e os registros para o log.
    """
    plano = reconciliacao.planejar(base.paginas, fonte, eh_do_tipo, identidade,
                                   coluna_titulo=coluna_titulo, coluna_ano=coluna_ano)
    cli.exibir_plano_reconciliacao(plano)

    arquivar = False
    bloqueio = []
    aguardando = 0
    reservados = {troca.id_novo for troca in plano.trocas}
    if plano.a_arquivar:
        limite = reconciliacao.limite_bloqueio(base.total)
        arquivar = cli.confirmar_arquivamento(
            len(plano.a_arquivar), reconciliacao.LIMITE_CONFIRMACAO_SIMPLES, limite)
        if len(plano.a_arquivar) > limite:
            # Registrado como falha: num agendamento, o código de saída avisa que algo está errado.
            bloqueio.append(f"trava de segurança: {len(plano.a_arquivar)} páginas sairiam de uma vez "
                            f"(limite {limite}) — CSV suspeito, nada foi removido nem religado")
            plano.trocas = []  # CSV suspeito: também não religa nada
        elif not arquivar:
            print("Nada foi movido para a lixeira. Esses itens serão ignorados na atualização.")
            if cli.remocoes_aguardando(len(plano.a_arquivar), reconciliacao.LIMITE_CONFIRMACAO_SIMPLES):
                aguardando = len(plano.a_arquivar)

    religados, removidos, falhas, arquivados = reconciliacao.aplicar(
        client, plano, arquivar=arquivar, prefixo=prefixo, fonte=fonte_descricao,
        pausa=PAUSA_ENTRE_ESCRITAS)
    if religados or removidos:
        print(f"✔️  {len(religados)} página(s) religada(s) ao novo ID · "
              f"{len(removidos)} movida(s) para a lixeira.")
    for falha in falhas:
        print(f"⚠️  {falha}")

    restantes = [p for p in base.paginas if p["id"] not in arquivados]
    return Sincronizacao(restantes, religados_log=religados, removidos_log=removidos,
                         ambiguos_log=list(plano.ambiguos), ids_reservados=reservados,
                         falhas_log=bloqueio + falhas, aguardando=aguardando)


def codigo_de_saida(resultado: Resultado, sinc: Sincronizacao = None) -> int:
    """
    Código de saída: 0 = tudo certo; 1 = houve falhas, interrupção ou remoções esperando
    confirmação. Com 1, o sincronizar.py não marca a rodada como feita e repete no dia
    seguinte (de novo com a notificação) até resolver.
    """
    falhou = bool(resultado.falhas_log or resultado.interrompido
                  or (sinc and (sinc.falhas_log or sinc.aguardando)))
    return 1 if falhou else 0


def sincronizar_novos(criar_item, candidatos: list) -> tuple:
    """
    Pergunta, um a um, se cada candidato deve ser adicionado ao Notion e o cria.
    Retorna (adicionados_log, ignorados, falhas_log, paginas_criadas), onde
    `adicionados_log` é a lista dos nomes efetivamente adicionados (para o relatório
    e o log) e `paginas_criadas`, as páginas devolvidas pela API (entram na
    atualização sem precisar reler a base).

    Parâmetros:
        criar_item  Função `criar_item(imdb_id, row)` que cria a página no Notion e
                    devolve (status, info): SUCESSO com a página criada em `info`,
                    ou FALHA com o motivo.
        candidatos  Lista (não vazia) de tuplas (imdb_id, row, descricao).
    """
    adicionados_log = []
    ignorados = 0
    falhas_log = []
    paginas_criadas = []
    print("-" * cli.LARGURA)

    adicionar_todos = False
    total = len(candidatos)
    consecutivas = 0

    for indice, (imdb_id, row, descricao) in enumerate(candidatos, start=1):
        # Pede confirmação, a menos que o usuário já tenha escolhido "Todos".
        if not adicionar_todos:
            escolha = cli.perguntar_adicionar(indice, total, descricao)
            if escolha == "C":
                print("Sincronização cancelada pelo usuário. Itens restantes não foram adicionados.")
                break
            if escolha == "N":
                ignorados += 1
                continue
            if escolha == "T":
                adicionar_todos = True

        print(f"  ➕ Adicionando: {descricao}...", end=" ", flush=True)
        try:
            status, info = criar_item(imdb_id, row)
        except notion.NotionErro as erro:
            status, info = FALHA, str(erro)
        except Exception as erro:  # noqa: BLE001 — um item problemático não derruba a sincronização
            status, info = FALHA, f"erro inesperado: {erro.__class__.__name__}: {erro}"
        if status == SUCESSO:
            print("[Adicionado]")
            adicionados_log.append(descricao)
            log.evento(f"ADICIONADO {descricao}")
            if isinstance(info, dict):
                paginas_criadas.append(info)
            consecutivas = 0
        else:
            print(f"[Falha: {info}]")
            falhas_log.append(f"{descricao} [{imdb_id}] ({info})")
            log.evento(f"FALHA ao adicionar {descricao} [{imdb_id}]: {info}")
            consecutivas += 1
            # Mesma proteção do laço principal: falha em série = problema de sistema.
            if consecutivas >= LIMITE_FALHAS_CONSECUTIVAS:
                print(f"\n🛑 ABORTO DE SEGURANÇA: {LIMITE_FALHAS_CONSECUTIVAS} falhas consecutivas ao adicionar.")
                break

        time.sleep(PAUSA_ENTRE_ESCRITAS)

    return adicionados_log, ignorados, falhas_log, paginas_criadas


# ----------------------------------------------------------------------
# PASSO 1 completo (comum a filmes e séries) e encerramento da execução
# ----------------------------------------------------------------------
# Resumo de cada execução (lido pelo sincronizar.py para a notificação).
RESUMOS = []


def restaurar_da_lixeira(client, candidatos: list, prefixo: str) -> tuple:
    """
    Itens "novos" que já estiveram na base e foram para a lixeira (você os tirou da
    lista e depois colocou de volta) são RESTAURADOS — com o Status, a Tag e as notas
    de antes — em vez de recriados. Devolve (páginas_restauradas, log, candidatos_restantes).
    Se a restauração não der (ex.: lixeira já esvaziada), o item segue como novo.
    """
    indice = reconciliacao.indice_lixeira(prefixo)
    restauradas, registro, restantes = [], [], []
    for imdb_id, row, descricao in candidatos:
        pagina = client.restaurar_pagina(indice[imdb_id]) if imdb_id in indice else None
        if pagina:
            restauradas.append(pagina)
            registro.append(descricao)
            print(f"♻️  Voltou para a lista — restaurado da lixeira: {descricao}")
            log.evento(f"RESTAURADO {descricao}")
            time.sleep(PAUSA_ENTRE_ESCRITAS)
        else:
            restantes.append((imdb_id, row, descricao))
    return restauradas, registro, restantes


def passo_sincronizacao(client, fonte: dict, eh_do_tipo, construir_criador, *, coluna_titulo: str,
                        coluna_ano: str, prefixo: str, fonte_descricao: str, textos: dict) -> Sincronizacao:
    """
    PASSO 1 com a sua lista do IMDb, numa única leitura da base:
    backup local da base → trocas de ID e removidos (lixeira) → restaurar da lixeira o
    que voltou → oferecer os novos. Devolve a base já atualizada em memória.

    `construir_criador(icone)` devolve a função criar_item; `textos` traz as frases
    específicas ("titulo", "nenhum", "encontrei", "revisar").
    """
    print(f"\n[PASSO 1] {textos['titulo']}")
    print("⏳ Mapeando a base do Notion...")
    base = client.carregar_base()
    manutencao.salvar_backup_base(base.paginas, prefixo)

    sinc = reconciliar_lista(client, base, fonte, eh_do_tipo, csv_loader.identidade,
                             coluna_titulo=coluna_titulo, coluna_ano=coluna_ano,
                             prefixo=prefixo, fonte_descricao=fonte_descricao)

    ids_notion = {notion.extrair_imdb_id(p) for p in sinc.paginas}
    candidatos = []
    for imdb_id, row in fonte.items():
        if imdb_id in ids_notion or imdb_id in sinc.ids_reservados or not eh_do_tipo(row):
            continue
        titulo = row.get(csv_loader.COL_TITLE, "").strip() or "(sem título)"
        ano = row.get(csv_loader.COL_YEAR, "").strip()
        tipo = row.get(csv_loader.COL_CATEGORY, "").strip()
        candidatos.append((imdb_id, row, f"{titulo} ({ano}) — {tipo}"))
    candidatos.sort(key=lambda c: c[2].lower())

    restauradas, sinc.restaurados_log, candidatos = restaurar_da_lixeira(client, candidatos, prefixo)
    sinc.paginas.extend(restauradas)

    if not candidatos:
        print(f"✔️  {textos['nenhum']} Seguindo para a atualização.")
        return sinc

    print(f"\n🆕 Encontrei {len(candidatos)} {textos['encontrei']} no CSV.")
    if not cli.confirmar(textos["revisar"], chave_automatica="novos"):
        print("Pulando a adição. Seguindo para a atualização.")
        return sinc

    # O ícone (já obtido na varredura) padroniza o visual dos itens novos.
    adicionados_log, ignorados, sync_falhas, criadas = sincronizar_novos(construir_criador(base.icone),
                                                                         candidatos)
    cli.imprimir_relatorio_sincronizacao(len(adicionados_log), ignorados, sync_falhas)
    # Os recém-adicionados também entram na atualização (sem reler a base).
    sinc.paginas.extend(criadas)
    sinc.adicionados_log.extend(adicionados_log)
    sinc.falhas_log.extend(sync_falhas)
    return sinc


def concluir(titulo: str, prefixo: str, nome_base: str, res: Resultado, sinc: Sincronizacao,
             avisos: list, fonte: str) -> None:
    """Grava o log, imprime o relatório, registra o resumo e encerra com o código de saída."""
    if sinc.aguardando:
        script = {"filmes": "atualizar_filmes_csv.py", "series": "atualizar_series.py"}.get(prefixo, "o script")
        avisos = list(avisos) + [
            f"{sinc.aguardando} página(s) saíram da lista de uma vez (mais de "
            f"{reconciliacao.LIMITE_CONFIRMACAO_SIMPLES}) e NÃO foram para a lixeira: no modo sem "
            f"perguntas isso espera você. Rode {script} e confirme digitando ARQUIVAR."]
    caminho_log = log.salvar_execucao(
        titulo, res.sucessos_log, sinc.falhas_log + res.falhas_log, prefixo=prefixo,
        adicionados_log=sinc.adicionados_log, religados_log=sinc.religados_log,
        removidos_log=sinc.removidos_log, restaurados_log=sinc.restaurados_log,
        ambiguos_log=sinc.ambiguos_log, ignorados_log=res.ignorados_log, avisos_log=avisos,
        inalterados=res.inalterados, fonte=fonte, interrompido=res.interrompido)
    passo1 = {"Adicionados ao Notion": len(sinc.adicionados_log),
              "Restaurados da lixeira": len(sinc.restaurados_log),
              "Religados (troca de ID)": len(sinc.religados_log),
              "Movidos para a lixeira": len(sinc.removidos_log),
              "A conferir à mão": len(sinc.ambiguos_log)}
    cli.imprimir_relatorio(res.sucessos, res.inalterados, res.sucessos_log, sinc.falhas_log + res.falhas_log,
                           caminho_log, ignorados=res.ignorados_log, avisos=avisos,
                           interrompido=res.interrompido, passo1=passo1)
    RESUMOS.append({"base": nome_base, "adicionados": len(sinc.adicionados_log) + len(sinc.restaurados_log),
                    "removidos": len(sinc.removidos_log), "religados": len(sinc.religados_log),
                    "atualizados": res.sucessos, "falhas": len(sinc.falhas_log) + len(res.falhas_log),
                    "conferir": len(sinc.ambiguos_log), "aguardando": sinc.aguardando,
                    "interrompido": res.interrompido,
                    "log": caminho_log})
    sys.exit(codigo_de_saida(res, sinc))
