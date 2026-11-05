"""
Atualização da base de SÉRIES no Notion (híbrido CSV + TMDB).

As séries usam duas fontes de dados combinadas, sempre priorizando o CSV do IMDb:
- CSV do IMDb: nota, categoria (Série/Minissérie), gêneros, títulos e o Ano de Início.
- API do TMDB: número de temporadas, episódios e o Ano de Fim — dados que o CSV do
  IMDb não fornece de forma confiável. (Também serve de fallback para o Ano de Início
  caso a célula 'Year' do CSV esteja vazia.)

Se o TMDB não conhecer a série, ela é processada só com o CSV (+ bypass): os campos
que dependem do TMDB ficam como estão no Notion, sem serem apagados.

Também SINCRONIZA a base com a sua lista do IMDb (PASSO 1): religa páginas cujo ID
o IMDb trocou, oferece mover para a lixeira as séries que você tirou da lista e
oferece adicionar as que ainda não foram cadastradas.

Como nos demais scripts, grava no Notion apenas o que mudou (detecção de delta).
A "mecânica" do laço fica em core/runner.py; aqui ficam só as regras de séries.
"""

import re
import sys

from core import bypass, cli, config, csv_loader, diff, log, notion, runner, status
from core.bypass import BYPASS_SERIES
from core.tmdb import TMDBClient, TMDBIndisponivel

COLUNA_TITULO = "Título da Série"

# ----------------------------------------------------------------------
# Padronização de categoria (o IMDb varia o rótulo conforme o idioma)
# ----------------------------------------------------------------------
DICIONARIO_CATEGORIA = {
    "Série de TV": "Série",
    "TV Series": "Série",
    "Minissérie de TV": "Minissérie",
    "TV Mini Series": "Minissérie",
    "Mini-Series": "Minissérie",
    "Minissérie de televisão": "Minissérie",
}
_CATEGORIA_POR_ROTULO = {rotulo.lower(): categoria for rotulo, categoria in DICIONARIO_CATEGORIA.items()}


def _categoria(rotulo_bruto: str):
    """
    'Série' ou 'Minissérie' a partir do 'Title Type' do IMDb, ignorando maiúsculas.
    Um rótulo novo (o IMDb muda os textos de vez em quando) cai na regra geral —
    "mini" no nome = Minissérie — em vez de virar uma opção crua no Select.
    """
    rotulo = (rotulo_bruto or "").strip()
    if not rotulo:
        return None
    return _CATEGORIA_POR_ROTULO.get(rotulo.lower()) or ("Minissérie" if "mini" in rotulo.lower() else "Série")

# Campos numéricos: (rótulo no diff, coluna no Notion, chave nos valores extraídos).
# A ordem é a do relatório.
CAMPOS_NUMERICOS = (
    ("Nota", "IMDb", "nota"),
    ("Temporadas", "Temporadas", "temporadas"),
    ("Episódios", "Episódios", "episodios"),
    ("Ano de Início", "Ano de Início", "ano_inicio"),
    ("Ano de Fim", "Ano de Fim", "ano_fim"),
)
# Campos que só o TMDB fornece (chave nos valores → coluna no Notion).
CAMPOS_DO_TMDB = {"temporadas": "Temporadas", "episodios": "Episódios", "ano_fim": "Ano de Fim"}

# As correções manuais (bypass) ficam centralizadas em core/bypass.py.


def _ano_de(data: str):
    """Extrai o ano (int) de uma data no formato 'AAAA-MM-DD'. Retorna None se vazio/inválido."""
    achado = re.match(r"\d{4}", data or "")
    return int(achado.group(0)) if achado else None


def _ano_do_csv(valor: str):
    """
    Extrai o ano (int) da coluna 'Year' do CSV do IMDb.

    A célula costuma trazer só o ano de início (ex.: '2005'), mas pode vir como
    intervalo (ex.: '2005–2010'); em ambos os casos pegamos o primeiro ano. Retorna
    None se a célula estiver vazia ou sem um ano de 4 dígitos.
    """
    achado = re.search(r"\d{4}", valor) if valor else None
    return int(achado.group(0)) if achado else None


def _tem_nota(dados: dict) -> bool:
    """Indica se você já avaliou a série no IMDb (coluna 'Your Rating' preenchida)."""
    return bool(dados.get(csv_loader.COL_YOUR_RATING, "").strip())


def _status_desejado(dados: dict, status_atual) -> str:
    """Calcula o Status da série a partir da nota no IMDb e do status atual no Notion."""
    return status.decidir_status(
        _tem_nota(dados), status_atual,
        status.SERIES_OK_COM_NOTA, status.SERIES_OK_SEM_NOTA,
    )


def _extrair_serie(imdb_id: str, dados: dict, tmdb_data: dict | None) -> dict:
    """
    Combina CSV (fonte primária) e TMDB e aplica o bypass, devolvendo os valores já
    tratados. Usado tanto na atualização quanto na criação de páginas.

    `tmdb_data` None = a série não foi encontrada no TMDB. Nesse caso, os campos que
    só o TMDB fornece (e que o bypass não cobre) entram em `manter`: não são gravados
    nem comparados — o que já está no Notion é preservado.
    """
    tmdb_ok = tmdb_data is not None
    tmdb_data = tmdb_data or {}

    try:
        nota = float(dados.get(csv_loader.COL_RATING, 0)) or None
    except (ValueError, TypeError):
        nota = None

    categoria = _categoria(dados.get(csv_loader.COL_CATEGORY, ""))

    temporadas = tmdb_data.get("number_of_seasons")
    episodios = tmdb_data.get("number_of_episodes")

    # Ano de Início: CSV é a fonte primária; o TMDB só entra como fallback.
    ano_inicio = _ano_do_csv(dados.get(csv_loader.COL_YEAR, ""))
    if ano_inicio is None:
        ano_inicio = _ano_de(tmdb_data.get("first_air_date", ""))

    # Só registra "Ano de Fim" se a série estiver efetivamente encerrada.
    if tmdb_data.get("status", "") in ("Ended", "Canceled"):
        ano_fim = _ano_de(tmdb_data.get("last_air_date", ""))
    else:
        ano_fim = None

    titulo = dados.get(csv_loader.COL_TITLE, "").strip()
    titulo_original = dados.get(csv_loader.COL_ORIGINAL_TITLE, "").strip()
    generos_str = dados.get(csv_loader.COL_GENRES, "")

    regras = BYPASS_SERIES.get(imdb_id, {})
    if "IMDb" in regras: nota = regras["IMDb"]
    if "Categoria" in regras: categoria = regras["Categoria"]
    if "Temporadas" in regras: temporadas = regras["Temporadas"]
    if "Episódios" in regras: episodios = regras["Episódios"]
    if "Ano de Início" in regras: ano_inicio = regras["Ano de Início"]
    if "Ano de Fim" in regras: ano_fim = regras["Ano de Fim"]
    if "Título da Série" in regras: titulo = regras["Título da Série"]
    if "Título Original" in regras: titulo_original = regras["Título Original"]
    if "Gêneros" in regras: generos_str = regras["Gêneros"]

    manter = set()
    if not tmdb_ok:
        manter = {chave for chave, coluna in CAMPOS_DO_TMDB.items() if coluna not in regras}
        if ano_inicio is None:
            manter.add("ano_inicio")

    return {
        "nota": nota or None,
        "categoria": categoria,
        "temporadas": temporadas or None,
        "episodios": episodios or None,
        "ano_inicio": ano_inicio or None,
        "ano_fim": ano_fim or None,
        "titulo": titulo,
        "titulo_original": titulo_original,
        "generos": [g.strip() for g in generos_str.split(",") if g.strip()],
        "manter": manter,
    }


def _payload_serie(vals: dict, incluir_textuais: bool) -> dict:
    """Monta o dicionário de propriedades do Notion a partir dos valores extraídos."""
    propriedades = {
        coluna: {"number": vals[chave]}
        for _rotulo, coluna, chave in CAMPOS_NUMERICOS if chave not in vals["manter"]
    }
    # Categoria (Select) só entra no payload quando há um valor definido.
    if vals["categoria"]:
        propriedades["Categoria"] = {"select": {"name": vals["categoria"]}}
    if incluir_textuais:
        propriedades.update({
            "Título da Série": {"title": [{"text": {"content": vals["titulo"]}}]},
            "Gêneros": {"multi_select": [{"name": g} for g in vals["generos"]]},
            "Título Original": {"rich_text": [{"text": {"content": vals["titulo_original"]}}]},
        })
    return propriedades


def _aviso_sem_tmdb(descricao: str, vals: dict) -> str | None:
    """Texto do aviso quando faltam dados do TMDB (None se o bypass cobriu tudo)."""
    faltando = [CAMPOS_DO_TMDB[chave] for chave in CAMPOS_DO_TMDB if chave in vals["manter"]]
    if not faltando:
        return None
    return (f"{descricao} — não encontrada no TMDB: {', '.join(faltando)} mantidos como estão "
            "(dá para fixá-los em core/bypass.py)")


def construir_processador(client: notion.NotionClient, tmdb: TMDBClient,
                          csv_db: dict, modo: str, avisos: list):
    """
    Cria a função que ATUALIZA uma série já existente: combina CSV e TMDB, compara
    com o que já está no Notion e só grava quando há diferença (delta).
    Observações que não são falha (ex.: série ausente do TMDB) vão para `avisos`.
    """

    def processar_item(imdb_id: str, page: dict) -> tuple:
        dados = csv_db.get(imdb_id)
        if not dados:
            # Saiu da sua lista e você preferiu não remover (ou a trava barrou): não é erro.
            return runner.IGNORADO, "fora da lista do IMDb"

        props = page.get("properties", {})
        propriedades = {}
        mudancas = []  # cada item: "Campo: antigo → novo"

        # Colunas de dados (COMPLETA e PARCIAL) — usam o TMDB. No modo STATUS o
        # TMDB nem é consultado, pois só precisamos da nota (CSV) e do status atual.
        if modo in ("COMPLETA", "PARCIAL"):
            try:
                tmdb_data = tmdb.buscar_serie(imdb_id)
            except TMDBIndisponivel as erro:
                # Falha temporária: melhor não gravar nada do que gravar pela metade.
                return runner.FALHA, f"TMDB indisponível ({erro})"

            vals = _extrair_serie(imdb_id, dados, tmdb_data)
            if tmdb_data is None:
                aviso = _aviso_sem_tmdb(notion.ler_titulo(props, COLUNA_TITULO) or imdb_id, vals)
                if aviso:
                    avisos.append(aviso)

            propriedades.update(_payload_serie(vals, incluir_textuais=(modo == "COMPLETA")))
            for rotulo, coluna, chave in CAMPOS_NUMERICOS:
                if chave not in vals["manter"]:
                    diff.comparar_numero(mudancas, rotulo, vals[chave], notion.ler_numero(props, coluna))
            if vals["categoria"]:
                diff.comparar_texto(mudancas, "Categoria", vals["categoria"], notion.ler_select(props, "Categoria"))
            if modo == "COMPLETA":
                diff.comparar_texto(mudancas, "Título", vals["titulo"], notion.ler_titulo(props, COLUNA_TITULO))
                diff.comparar_texto(mudancas, "Título Orig.", vals["titulo_original"], notion.ler_rich_text(props, "Título Original"))
                diff.comparar_conjunto(mudancas, "Gêneros", vals["generos"], notion.ler_multi_select(props, "Gêneros"))

        # Coluna Status (COMPLETA e STATUS).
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


def construir_criador(client: notion.NotionClient, tmdb: TMDBClient, csv_db: dict,
                      icone: dict = None, avisos: list = None):
    """
    Cria a função que ADICIONA uma série nova ao Notion (página completa + URL),
    usada na sincronização. A URL garante que execuções futuras casem com este item.
    `icone` é reaproveitado de um item existente para padronizar o visual da base.

    Se o TMDB não conhecer a série (ou estiver fora do ar), ela é criada mesmo assim
    com os dados do CSV; temporadas/episódios entram quando o TMDB passar a tê-los.
    """
    avisos = avisos if avisos is not None else []

    def criar_item(imdb_id: str, dados: dict) -> tuple:
        try:
            tmdb_data = tmdb.buscar_serie(imdb_id)
        except TMDBIndisponivel:
            tmdb_data = None

        vals = _extrair_serie(imdb_id, dados, tmdb_data)
        propriedades = _payload_serie(vals, incluir_textuais=True)
        url = dados.get(csv_loader.COL_URL, "").strip() or f"https://www.imdb.com/title/{imdb_id}/"
        propriedades["URL"] = {"url": url}
        # Item novo não tem status anterior: decide só pela presença de nota.
        propriedades["Status"] = {"status": {"name": _status_desejado(dados, None)}}

        pagina = client.criar_pagina(propriedades, icone)
        if not pagina:
            return runner.FALHA, f"erro ao criar a página no Notion: {client.ultimo_erro}"
        if tmdb_data is None:
            aviso = _aviso_sem_tmdb(vals["titulo"] or imdb_id, vals)
            if aviso:
                avisos.append(aviso)
        return runner.SUCESSO, pagina

    return criar_item


def _sincronizar(client: notion.NotionClient, tmdb: TMDBClient, csv_db: dict, passo: int,
                 caminho_csv: str, avisos: list) -> runner.Sincronizacao:
    """
    PASSO de sincronização com a sua lista do IMDb, numa única leitura da base:

    1. religa as páginas cujo ID do IMDb mudou e oferece mover para a lixeira as
       séries que saíram da lista (ver core/reconciliacao.py);
    2. descobre as séries do CSV que faltam no Notion e, se houver, oferece
       adicioná-las.

    Devolve a base já atualizada em memória (para a atualização seguinte não
    precisar relê-la) e os registros do que foi feito.
    """
    print(f"\n[PASSO {passo}] Sincronizar com a sua lista do IMDb (novas, removidas e trocas de ID)")
    print("⏳ Mapeando a base do Notion...")
    base = client.carregar_base()

    sinc = runner.reconciliar_lista(
        client, base, csv_db, csv_loader.eh_serie, csv_loader.identidade,
        coluna_titulo=COLUNA_TITULO, coluna_ano="Ano de Início", prefixo="series",
        fonte_descricao=caminho_csv,
    )

    ids_notion = {notion.extrair_imdb_id(p) for p in sinc.paginas}
    candidatos = []
    for imdb_id, row in csv_db.items():
        if imdb_id in ids_notion or not csv_loader.eh_serie(row):
            continue
        titulo = row.get(csv_loader.COL_TITLE, "").strip() or "(sem título)"
        ano = row.get(csv_loader.COL_YEAR, "").strip()
        tipo = row.get(csv_loader.COL_CATEGORY, "").strip()
        candidatos.append((imdb_id, row, f"{titulo} ({ano}) — {tipo}"))
    candidatos.sort(key=lambda c: c[2].lower())

    if not candidatos:
        print("✔️  Nenhuma série nova. Seguindo para a atualização.")
        return sinc

    print(f"\n🆕 Encontrei {len(candidatos)} série(s) nova(s) no CSV.")
    if not cli.confirmar("Deseja revisá-las para adicionar agora?", chave_automatica="novos"):
        print("Pulando a adição. Seguindo para a atualização.")
        return sinc

    # O ícone (já obtido na varredura) padroniza o visual das séries novas.
    criar_item = construir_criador(client, tmdb, csv_db, base.icone, avisos)
    adicionados_log, ignorados, sync_falhas, criadas = runner.sincronizar_novos(criar_item, candidatos)
    cli.imprimir_relatorio_sincronizacao(len(adicionados_log), ignorados, sync_falhas)
    # As recém-adicionadas também entram na atualização (sem reler a base).
    sinc.paginas.extend(criadas)
    sinc.adicionados_log.extend(adicionados_log)
    sinc.falhas_log.extend(sync_falhas)
    return sinc


def main() -> None:
    config.validar_credenciais("NOTION_TOKEN", "NOTION_DB_SERIES", "TMDB_API_KEY")

    cli.exibir_cabecalho("📺 ATUALIZAÇÃO DE SÉRIES - NOTION (CSV do IMDb + TMDB)")
    bypass.avisar_problemas(BYPASS_SERIES, bypass.CHAVES_SERIES, "séries")
    caminho_csv = csv_loader.descobrir_arquivo_csv()
    csv_db = csv_loader.carregar_csv(caminho_csv)
    client = notion.NotionClient(config.NOTION_DB_SERIES)
    tmdb = TMDBClient(config.TMDB_API_KEY)
    # Valida a chave do TMDB já no início: falha cedo e com mensagem clara, em vez de
    # morrer no meio do laço (este script depende do TMDB para os dados das séries).
    tmdb.verificar_chave()

    avisos = []  # observações que não são falha (ex.: série sem dados no TMDB)

    # PASSO 1: sincronizar com a lista (trocas de ID, removidas e novas).
    try:
        sinc = _sincronizar(client, tmdb, csv_db, passo=1, caminho_csv=caminho_csv, avisos=avisos)
    except notion.NotionErro as erro:
        print(f"❌ ERRO: {erro}")
        sys.exit(1)

    # PASSO 2 e 3: tipo de atualização e como processar a fila.
    modo, pausar, tamanho_bloco, lista_ids = cli.menu_interativo(
        descricao_completa="Atualiza tudo: Títulos, Gêneros, Nota, Categoria, Temporadas, Episódios, Anos, Status",
        descricao_parcial="Atualiza: Nota, Categoria, Temporadas, Episódios e Anos",
        descricao_status="Atualiza apenas: Status (assistido / não assistido)",
        exemplo_ids="tt0903747, tt1475582",
        passo_inicial=2,
    )

    # Atualizar itens já existentes (reaproveita a base lida no PASSO 1).
    processar_item = construir_processador(client, tmdb, csv_db, modo, avisos)
    res = runner.processar_base(
        client, processar_item,
        pausar=pausar, tamanho_bloco=tamanho_bloco, lista_ids=lista_ids,
        nome_entidade="Série", coluna_titulo=COLUNA_TITULO, paginas=sinc.paginas,
    )

    # O log da execução reúne tudo: PASSO 1 (adicionadas, religadas, removidas) + atualização.
    caminho_log = log.salvar_execucao(
        f"Atualização de SÉRIES — modo {modo}", res.sucessos_log, sinc.falhas_log + res.falhas_log,
        prefixo="series", adicionados_log=sinc.adicionados_log,
        religados_log=sinc.religados_log, removidos_log=sinc.removidos_log,
        ignorados_log=res.ignorados_log, avisos_log=avisos, inalterados=res.inalterados,
        fonte=caminho_csv, interrompido=res.interrompido)
    cli.imprimir_relatorio(res.sucessos, res.inalterados, res.sucessos_log, res.falhas_log, caminho_log,
                           ignorados=res.ignorados_log, avisos=avisos, interrompido=res.interrompido)
    sys.exit(runner.codigo_de_saida(res, sinc))


if __name__ == "__main__":
    cli.configurar_por_argumentos()
    main()
