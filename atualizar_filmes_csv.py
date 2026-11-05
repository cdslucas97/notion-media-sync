"""
Atualização da base de FILMES no Notion a partir do CSV exportado do IMDb.

Este é o script PRINCIPAL para filmes. Ele lê os dados diretamente do arquivo CSV
(rápido e sem depender de APIs externas para os metadados) e os grava nas páginas
correspondentes do Notion, escrevendo apenas o que de fato mudou (detecção de delta).

Também SINCRONIZA a base com a sua lista do IMDb (PASSO 1):
- religa ao novo código as páginas cujo ID o IMDb trocou (sem criar duplicata);
- oferece mover para a lixeira do Notion os filmes que você tirou da lista;
- oferece adicionar os filmes que estão no CSV mas ainda não foram cadastrados.

A "mecânica" do laço fica em core/runner.py; aqui ficam só as regras de filmes.
Para uma fonte alternativa (sem CSV), use o script de backup: atualizar_filmes_tmdb.py.
"""

import sys

from core import bypass, cli, config, csv_loader, diff, log, notion, runner, status
from core.bypass import BYPASS_FILMES

# As correções manuais (bypass) ficam centralizadas em core/bypass.py.

COLUNA_TITULO = "Título do Filme"


def _para_numero(valor, conversor):
    """Converte um texto do CSV em número, devolvendo None se a célula estiver vazia/inválida."""
    try:
        numero = conversor(valor)
    except (ValueError, TypeError):
        return None
    return numero if numero else None


def _tem_nota(dados: dict) -> bool:
    """Indica se você já avaliou o título no IMDb (coluna 'Your Rating' preenchida)."""
    return bool(dados.get(csv_loader.COL_YOUR_RATING, "").strip())


def _status_desejado(dados: dict, status_atual) -> str:
    """Calcula o Status do filme a partir da nota no IMDb e do status atual no Notion."""
    return status.decidir_status(
        _tem_nota(dados), status_atual,
        status.FILMES_OK_COM_NOTA, status.FILMES_OK_SEM_NOTA,
    )


def _extrair_filme(imdb_id: str, dados: dict) -> dict:
    """
    Lê os dados de um filme no CSV e aplica o bypass, devolvendo os valores já
    tratados. Usado tanto na atualização quanto na criação de páginas.
    """
    nota = _para_numero(dados.get(csv_loader.COL_RATING), float)
    ano = _para_numero(dados.get(csv_loader.COL_YEAR), int)
    duracao = _para_numero(dados.get(csv_loader.COL_RUNTIME), int)
    titulo = dados.get(csv_loader.COL_TITLE, "").strip()
    titulo_original = dados.get(csv_loader.COL_ORIGINAL_TITLE, "").strip()
    generos_str = dados.get(csv_loader.COL_GENRES, "")
    diretores_str = dados.get(csv_loader.COL_DIRECTORS, "")

    regras = BYPASS_FILMES.get(imdb_id, {})
    if "IMDb" in regras: nota = regras["IMDb"]
    if "Ano" in regras: ano = regras["Ano"]
    if "Duração" in regras: duracao = regras["Duração"]
    if "Título do Filme" in regras: titulo = regras["Título do Filme"]
    if "Título Original" in regras: titulo_original = regras["Título Original"]
    if "Gêneros" in regras: generos_str = regras["Gêneros"]
    if "Diretores" in regras: diretores_str = regras["Diretores"]

    return {
        "nota": nota,
        "ano": ano,
        "duracao": duracao,
        "titulo": titulo,
        "titulo_original": titulo_original,
        "generos": [g.strip() for g in generos_str.split(",") if g.strip()],
        "diretores": [d.strip() for d in diretores_str.split(",") if d.strip()],
    }


def _payload_filme(vals: dict, incluir_textuais: bool) -> dict:
    """Monta o dicionário de propriedades do Notion a partir dos valores extraídos."""
    propriedades = {
        "IMDb": {"number": vals["nota"]},
        "Ano": {"number": vals["ano"]},
        "Duração": {"number": vals["duracao"]},
    }
    if incluir_textuais:
        propriedades.update({
            "Título do Filme": {"title": [{"text": {"content": vals["titulo"]}}]},
            "Gêneros": {"multi_select": [{"name": g} for g in vals["generos"]]},
            "Diretores": {"multi_select": [{"name": d} for d in vals["diretores"]]},
            "Título Original": {"rich_text": [{"text": {"content": vals["titulo_original"]}}]},
        })
    return propriedades


def construir_processador(client: notion.NotionClient, csv_db: dict, modo: str):
    """
    Cria a função que ATUALIZA um filme já existente no Notion: extrai os dados do
    CSV, compara com o que já está gravado e só escreve quando há diferença (delta).
    """

    def processar_item(imdb_id: str, page: dict) -> tuple:
        dados = csv_db.get(imdb_id)
        if not dados:
            # Saiu da sua lista e você preferiu não remover (ou a trava barrou): não é erro.
            return runner.IGNORADO, "fora da lista do IMDb"

        props = page.get("properties", {})
        propriedades = {}
        mudancas = []  # cada item: "Campo: antigo → novo"

        # Colunas de dados (modos COMPLETA e PARCIAL).
        if modo in ("COMPLETA", "PARCIAL"):
            vals = _extrair_filme(imdb_id, dados)
            propriedades.update(_payload_filme(vals, incluir_textuais=(modo == "COMPLETA")))
            diff.comparar_numero(mudancas, "Nota", vals["nota"], notion.ler_numero(props, "IMDb"))
            diff.comparar_numero(mudancas, "Ano", vals["ano"], notion.ler_numero(props, "Ano"))
            diff.comparar_numero(mudancas, "Duração", vals["duracao"], notion.ler_numero(props, "Duração"))
            if modo == "COMPLETA":
                diff.comparar_texto(mudancas, "Título", vals["titulo"], notion.ler_titulo(props, COLUNA_TITULO))
                diff.comparar_texto(mudancas, "Título Orig.", vals["titulo_original"], notion.ler_rich_text(props, "Título Original"))
                diff.comparar_conjunto(mudancas, "Gêneros", vals["generos"], notion.ler_multi_select(props, "Gêneros"))
                diff.comparar_conjunto(mudancas, "Diretores", vals["diretores"], notion.ler_multi_select(props, "Diretores"))

        # Coluna Status (modos COMPLETA e STATUS).
        if modo in ("COMPLETA", "STATUS"):
            status_atual = notion.ler_status(props, "Status")
            desejado = _status_desejado(dados, status_atual)
            propriedades["Status"] = {"status": {"name": desejado}}
            diff.comparar_texto(mudancas, "Status", desejado, status_atual)

        if not mudancas:
            return runner.INALTERADO, None

        if client.atualizar_pagina(page["id"], propriedades):
            return runner.SUCESSO, mudancas
        return runner.FALHA, f"erro de escrita na API do Notion: {client.ultimo_erro}"

    return processar_item


def construir_criador(client: notion.NotionClient, csv_db: dict, icone: dict = None):
    """
    Cria a função que ADICIONA um filme novo ao Notion (página completa + URL),
    usada na sincronização. A URL garante que execuções futuras casem com este item.
    `icone` é reaproveitado de um item existente para padronizar o visual da base.
    """

    def criar_item(imdb_id: str, dados: dict) -> tuple:
        vals = _extrair_filme(imdb_id, dados)
        propriedades = _payload_filme(vals, incluir_textuais=True)
        url = dados.get(csv_loader.COL_URL, "").strip() or f"https://www.imdb.com/title/{imdb_id}/"
        propriedades["URL"] = {"url": url}
        # Item novo não tem status anterior: decide só pela presença de nota.
        propriedades["Status"] = {"status": {"name": _status_desejado(dados, None)}}

        pagina = client.criar_pagina(propriedades, icone)
        if pagina:
            return runner.SUCESSO, pagina
        return runner.FALHA, f"erro ao criar a página no Notion: {client.ultimo_erro}"

    return criar_item


def _sincronizar(client: notion.NotionClient, csv_db: dict, passo: int, caminho_csv: str) -> runner.Sincronizacao:
    """
    PASSO de sincronização com a sua lista do IMDb, numa única leitura da base:

    1. religa as páginas cujo ID do IMDb mudou e oferece mover para a lixeira os
       filmes que saíram da lista (ver core/reconciliacao.py);
    2. descobre os filmes do CSV que faltam no Notion e, se houver, oferece
       adicioná-los.

    Devolve a base já atualizada em memória (para a atualização seguinte não
    precisar relê-la) e os registros do que foi feito.
    """
    print(f"\n[PASSO {passo}] Sincronizar com a sua lista do IMDb (novos, removidos e trocas de ID)")
    print("⏳ Mapeando a base do Notion...")
    base = client.carregar_base()

    sinc = runner.reconciliar_lista(
        client, base, csv_db, csv_loader.eh_filme, csv_loader.identidade,
        coluna_titulo=COLUNA_TITULO, coluna_ano="Ano", prefixo="filmes", fonte_descricao=caminho_csv,
    )

    ids_notion = {notion.extrair_imdb_id(p) for p in sinc.paginas}
    candidatos = []
    for imdb_id, row in csv_db.items():
        if imdb_id in ids_notion or not csv_loader.eh_filme(row):
            continue
        titulo = row.get(csv_loader.COL_TITLE, "").strip() or "(sem título)"
        ano = row.get(csv_loader.COL_YEAR, "").strip()
        tipo = row.get(csv_loader.COL_CATEGORY, "").strip()
        candidatos.append((imdb_id, row, f"{titulo} ({ano}) — {tipo}"))
    candidatos.sort(key=lambda c: c[2].lower())

    if not candidatos:
        print("✔️  Nenhum filme novo. Seguindo para a atualização.")
        return sinc

    print(f"\n🆕 Encontrei {len(candidatos)} filme(s) novo(s) no CSV.")
    if not cli.confirmar("Deseja revisá-los para adicionar agora?", chave_automatica="novos"):
        print("Pulando a adição. Seguindo para a atualização.")
        return sinc

    # O ícone (já obtido na varredura) padroniza o visual dos filmes novos.
    criar_item = construir_criador(client, csv_db, base.icone)
    adicionados_log, ignorados, sync_falhas, criadas = runner.sincronizar_novos(criar_item, candidatos)
    cli.imprimir_relatorio_sincronizacao(len(adicionados_log), ignorados, sync_falhas)
    # Os recém-adicionados também entram na atualização (sem reler a base).
    sinc.paginas.extend(criadas)
    sinc.adicionados_log.extend(adicionados_log)
    sinc.falhas_log.extend(sync_falhas)
    return sinc


def main() -> None:
    config.validar_credenciais("NOTION_TOKEN", "NOTION_DB_MOVIES")

    cli.exibir_cabecalho("🎬 ATUALIZAÇÃO DE FILMES - NOTION via CSV do IMDb")
    bypass.avisar_problemas(BYPASS_FILMES, bypass.CHAVES_FILMES, "filmes")
    caminho_csv = csv_loader.descobrir_arquivo_csv()
    csv_db = csv_loader.carregar_csv(caminho_csv)
    client = notion.NotionClient(config.NOTION_DB_MOVIES)

    # PASSO 1: sincronizar com a lista (trocas de ID, removidos e novos).
    try:
        sinc = _sincronizar(client, csv_db, passo=1, caminho_csv=caminho_csv)
    except notion.NotionErro as erro:
        print(f"❌ ERRO: {erro}")
        sys.exit(1)

    # PASSO 2 e 3: tipo de atualização e como processar a fila.
    modo, pausar, tamanho_bloco, lista_ids = cli.menu_interativo(
        descricao_completa="Atualiza tudo: Título, Nota, Ano, Duração, Gêneros, Diretores, Título Original, Status",
        descricao_parcial="Atualiza: Nota, Ano, Duração",
        descricao_status="Atualiza apenas: Status (assistido / não assistido)",
        exemplo_ids="tt0408236, tt8781928",
        passo_inicial=2,
    )

    # Atualizar itens já existentes (reaproveita a base lida no PASSO 1).
    processar_item = construir_processador(client, csv_db, modo)
    res = runner.processar_base(
        client, processar_item,
        pausar=pausar, tamanho_bloco=tamanho_bloco, lista_ids=lista_ids,
        nome_entidade="Filme", coluna_titulo=COLUNA_TITULO, paginas=sinc.paginas,
    )

    # O log da execução reúne tudo: PASSO 1 (adicionados, religados, removidos) + atualização.
    caminho_log = log.salvar_execucao(
        f"Atualização de FILMES (CSV) — modo {modo}", res.sucessos_log, sinc.falhas_log + res.falhas_log,
        prefixo="filmes", adicionados_log=sinc.adicionados_log,
        religados_log=sinc.religados_log, removidos_log=sinc.removidos_log,
        ignorados_log=res.ignorados_log, inalterados=res.inalterados,
        fonte=caminho_csv, interrompido=res.interrompido)
    cli.imprimir_relatorio(res.sucessos, res.inalterados, res.sucessos_log, res.falhas_log, caminho_log,
                           ignorados=res.ignorados_log, interrompido=res.interrompido)
    sys.exit(runner.codigo_de_saida(res, sinc))


if __name__ == "__main__":
    cli.configurar_por_argumentos()
    main()
