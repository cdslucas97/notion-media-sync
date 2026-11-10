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

from core import bypass, cache_tmdb, cli, config, csv_loader, diff, imdb_dataset, log, notion, runner, status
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


def _extrair_serie(imdb_id: str, dados: dict, tmdb_data: dict | None) -> dict:  # tmdb_data = resumo do cache_tmdb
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
    # Nota oficial do IMDb (datasets, mais recente) quando disponível; senão, a do CSV.
    nota = imdb_dataset.nota(imdb_id) or nota

    categoria = _categoria(dados.get(csv_loader.COL_CATEGORY, ""))

    temporadas = tmdb_data.get("temporadas")
    episodios = tmdb_data.get("episodios")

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
                          csv_db: dict, modo: str, avisos: list, cache: cache_tmdb.CacheSeries):
    """
    Cria a função que ATUALIZA uma série já existente: combina CSV e TMDB (via cache,
    ver core/cache_tmdb.py), compara com o que já está no Notion e só grava quando há
    diferença (delta). Observações que não são falha (ex.: série ausente do TMDB) vão
    para `avisos`.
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
                tmdb_data = cache_tmdb.resumo_da_serie(tmdb, cache, imdb_id)
            except TMDBIndisponivel as erro:
                # Falha temporária: melhor não gravar nada do que gravar pela metade.
                return runner.FALHA, f"TMDB indisponível ({erro})"

            vals = _extrair_serie(imdb_id, dados, tmdb_data)
            if tmdb_data is None and not tmdb.desligado:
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

        if client.atualizar_pagina(page["id"], diff.filtrar_alterados(propriedades, props)):
            return runner.SUCESSO, mudancas
        return runner.FALHA, f"erro de escrita na API do Notion: {client.ultimo_erro}"

    return processar_item


def construir_criador(client: notion.NotionClient, tmdb: TMDBClient, csv_db: dict,
                      icone: dict = None, avisos: list = None, cache: cache_tmdb.CacheSeries = None):
    """
    Cria a função que ADICIONA uma série nova ao Notion (página completa + URL),
    usada na sincronização. A URL garante que execuções futuras casem com este item.
    `icone` é reaproveitado de um item existente para padronizar o visual da base.

    Se o TMDB não conhecer a série (ou estiver fora do ar), ela é criada mesmo assim
    com os dados do CSV; temporadas/episódios entram quando o TMDB passar a tê-los.
    """
    avisos = avisos if avisos is not None else []
    cache = cache if cache is not None else cache_tmdb.CacheSeries()

    def criar_item(imdb_id: str, dados: dict) -> tuple:
        try:
            tmdb_data = cache_tmdb.resumo_da_serie(tmdb, cache, imdb_id)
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
        if tmdb_data is None and not tmdb.desligado:
            aviso = _aviso_sem_tmdb(vals["titulo"] or imdb_id, vals)
            if aviso:
                avisos.append(aviso)
        return runner.SUCESSO, pagina

    return criar_item


def main() -> None:
    config.validar_credenciais("NOTION_TOKEN", "NOTION_DB_SERIES", "TMDB_API_KEY")

    cli.exibir_cabecalho("📺 ATUALIZAÇÃO DE SÉRIES - NOTION (CSV do IMDb + TMDB)")
    log.iniciar_diario("series", "Atualização de SÉRIES")
    bypass.avisar_problemas(BYPASS_SERIES, bypass.CHAVES_SERIES, "séries")
    caminho_csv = csv_loader.descobrir_arquivo_csv()
    csv_db = csv_loader.carregar_csv(caminho_csv)
    imdb_dataset.carregar(csv_db.keys())  # nota oficial do IMDb (datasets), se disponível
    client = notion.NotionClient(config.NOTION_DB_SERIES)
    tmdb = TMDBClient(config.TMDB_API_KEY)
    cache = cache_tmdb.CacheSeries()
    avisos = []  # observações que não são falha (ex.: série sem dados no TMDB)
    # Chave inválida encerra já; TMDB fora do ar não impede o resto da rodada.
    if not tmdb.verificar_chave():
        avisos.append("TMDB fora do ar nesta rodada: temporadas/episódios não foram atualizados")

    # PASSO 1: sincronizar com a lista (trocas de ID, removidas, voltaram, novas).
    try:
        sinc = runner.passo_sincronizacao(
            client, csv_db, csv_loader.eh_serie,
            lambda icone: construir_criador(client, tmdb, csv_db, icone, avisos, cache),
            coluna_titulo=COLUNA_TITULO, coluna_ano="Ano de Início", prefixo="series",
            fonte_descricao=caminho_csv,
            textos={"titulo": "Sincronizar com a sua lista do IMDb (novas, removidas e trocas de ID)",
                    "nenhum": "Nenhuma série nova.", "encontrei": "série(s) nova(s)",
                    "revisar": "Deseja revisá-las para adicionar agora?"})
    except notion.NotionErro as erro:
        cache.salvar()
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
    processar_item = construir_processador(client, tmdb, csv_db, modo, avisos, cache)
    res = runner.processar_base(
        client, processar_item,
        pausar=pausar, tamanho_bloco=tamanho_bloco, lista_ids=lista_ids,
        nome_entidade="Série", coluna_titulo=COLUNA_TITULO, paginas=sinc.paginas,
    )
    cache.salvar()
    runner.concluir(f"Atualização de SÉRIES — modo {modo}", "series", "Séries", res, sinc,
                    avisos, caminho_csv)


if __name__ == "__main__":
    cli.configurar_por_argumentos()
    main()
