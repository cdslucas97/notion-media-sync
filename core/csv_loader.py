"""
Leitura do arquivo CSV exportado do IMDb.

Responsável por localizar o arquivo `.csv` do projeto (trazendo-o sozinho da pasta
Downloads, se for o caso), validá-lo e carregá-lo em memória como um dicionário
indexado pelo código IMDb (coluna `Const`), o que permite buscas instantâneas (O(1))
durante o processamento.

Os nomes das colunas seguem o padrão do export do IMDb e estão centralizados aqui
para facilitar ajustes caso o formato mude.
"""

import csv
import glob
import os
import re
import shutil
import sys
from datetime import datetime

from core.config import RAIZ_PROJETO

# Pasta recomendada para guardar o histórico de exportações do IMDb.
PASTA_DADOS = os.path.join(RAIZ_PROJETO, "data")

# Pasta onde o navegador salva os downloads. Um export da SUA lista que estiver ali e
# for mais novo que o último de data/ é movido para data/ automaticamente — você só
# precisa exportar e baixar no IMDb. (Mude para False para desligar.)
IMPORTAR_DE_DOWNLOADS = True
PASTA_DOWNLOADS = os.path.join(os.path.expanduser("~"), "Downloads")
# Colunas que só o export de LISTA tem (o de avaliações não tem 'Position'/'Created').
COLUNAS_EXPORT_LISTA = ("Position", "Const", "Created", "Modified", "Title", "Title Type", "Your Rating")
# "É a mesma lista?": o export novo precisa conter ao menos esta fração dos títulos
# do export anterior. Outra lista do IMDb (ex.: um Top 250) teria pouco em comum.
FRACAO_MINIMA_EM_COMUM = 0.5

# ----------------------------------------------------------------------
# Nomes das colunas no CSV do IMDb (padrão da exportação)
# ----------------------------------------------------------------------
COL_ID = "Const"               # Identificador IMDb (ex.: tt0903747) — chave do dicionário
COL_TITLE = "Title"            # Título (traduzido conforme a região do IMDb)
COL_ORIGINAL_TITLE = "Original Title"
COL_RATING = "IMDb Rating"
COL_YEAR = "Year"
COL_RUNTIME = "Runtime (mins)"
COL_GENRES = "Genres"
COL_DIRECTORS = "Directors"
COL_CATEGORY = "Title Type"    # Filme, Série de TV, Minissérie etc.
COL_URL = "URL"                # Link do título no IMDb (usado ao criar a página no Notion)
COL_YOUR_RATING = "Your Rating"  # Sua nota no IMDb — se preenchida, você assistiu

# Colunas sem as quais o CSV não pode ser usado (todas são lidas pelos scripts).
COLUNAS_OBRIGATORIAS = (
    COL_ID, COL_TITLE, COL_ORIGINAL_TITLE, COL_RATING, COL_YEAR, COL_RUNTIME,
    COL_GENRES, COL_DIRECTORS, COL_CATEGORY, COL_URL, COL_YOUR_RATING,
)

# Valores de "Title Type" (em PT e EN) que identificam uma SÉRIE no CSV do IMDb.
# (Além destes, qualquer rótulo com "série"/"series" também conta — ver eh_serie.)
TIPOS_SERIE = {
    "série de tv", "tv series",
    "minissérie de tv", "tv mini series", "mini-series", "minissérie de televisão",
    "minissérie", "série",
}

# Tipos que não são filme NEM série (episódio avulso, jogo, podcast, clipe musical):
# ficam fora das duas bases. Comparação por trecho, em minúsculas.
TRECHOS_FORA_DAS_BASES = ("episód", "episode", "jogo", "game", "podcast", "music", "clipe")


def _tipo(row: dict) -> str:
    return (row.get(COL_CATEGORY) or "").strip().lower()


def _fora_das_bases(tipo: str) -> bool:
    return any(trecho in tipo for trecho in TRECHOS_FORA_DAS_BASES)


def eh_serie(row: dict) -> bool:
    """Indica se a linha do CSV é uma série (ou minissérie), pelo 'Title Type'."""
    tipo = _tipo(row)
    if not tipo or _fora_das_bases(tipo):
        return False
    return tipo in TIPOS_SERIE or "série" in tipo or "series" in tipo


def eh_filme(row: dict) -> bool:
    """
    Indica se a linha do CSV é um filme: qualquer tipo que não seja série nem um dos
    tipos fora das bases (filme, filme para TV, curta, vídeo, especial de TV...).
    """
    tipo = _tipo(row)
    return bool(tipo) and not eh_serie(row) and not _fora_das_bases(tipo)


def _ids_do_export_de_lista(caminho: str):
    """IDs de um CSV, se ele for um export de LISTA do IMDb; senão, None."""
    try:
        with open(caminho, mode="r", encoding="utf-8-sig", newline="") as arquivo:
            leitor = csv.DictReader(arquivo)
            if not all(coluna in (leitor.fieldnames or []) for coluna in COLUNAS_EXPORT_LISTA):
                return None
            return {(linha.get(COL_ID) or "").strip() for linha in leitor} - {""}
    except (OSError, UnicodeDecodeError, csv.Error):
        return None


def importar_de_downloads() -> list:
    """
    Move para data/ os exports da SUA lista que estejam em Downloads e sejam mais
    novos que o último de data/. Devolve os caminhos importados.

    Só move o que for, com segurança, a mesma lista: precisa ser export de LISTA do
    IMDb e conter ao menos FRACAO_MINIMA_EM_COMUM dos títulos do export anterior.
    Na primeira vez (data/ vazia) não move nada — não há referência de qual é a lista.
    """
    if not IMPORTAR_DE_DOWNLOADS or not os.path.isdir(PASTA_DOWNLOADS):
        return []
    existentes = glob.glob(os.path.join(PASTA_DADOS, "*.csv"))
    if not existentes:
        return []

    referencia = max(existentes, key=os.path.getmtime)
    ids_referencia = _ids_do_export_de_lista(referencia) or set()
    limite = os.path.getmtime(referencia)

    importados = []
    for caminho in sorted(glob.glob(os.path.join(PASTA_DOWNLOADS, "*.csv")), key=os.path.getmtime):
        if os.path.getmtime(caminho) <= limite:
            continue
        ids = _ids_do_export_de_lista(caminho)
        if not ids:
            continue  # não é export de lista do IMDb
        nome = os.path.basename(caminho)
        if ids_referencia and len(ids & ids_referencia) < FRACAO_MINIMA_EM_COMUM * len(ids_referencia):
            print(f"ℹ️  Em Downloads, '{nome}' parece ser OUTRA lista do IMDb — não foi importado.")
            continue
        destino = os.path.join(PASTA_DADOS, nome)
        if os.path.exists(destino):
            continue
        try:
            shutil.move(caminho, destino)
        except OSError as erro:
            print(f"⚠️  Não consegui mover '{nome}' de Downloads para data/: {erro}")
            continue
        importados.append(destino)
        print(f"📥 Export da sua lista trazido da pasta Downloads: {nome} → data/")
    return importados


def descobrir_arquivo_csv() -> str:
    """
    Localiza o CSV mais recente a ser usado como fonte de dados.

    Antes, traz da pasta Downloads um export novo da sua lista (ver
    `importar_de_downloads`). Depois procura na pasta `data/` (local recomendado
    para guardar o histórico de exportações do IMDb) e, como fallback, na raiz do
    projeto. Havendo vários arquivos, escolhe automaticamente o mais recente (pela
    data de modificação) e informa qual foi selecionado.
    """
    os.makedirs(PASTA_DADOS, exist_ok=True)
    importar_de_downloads()

    # Prioriza a subpasta data/; só olha a raiz se a subpasta estiver vazia.
    arquivos = (glob.glob(os.path.join(PASTA_DADOS, "*.csv"))
                or glob.glob(os.path.join(RAIZ_PROJETO, "*.csv")))

    if not arquivos:
        print("❌ ERRO: nenhum arquivo .csv foi encontrado.")
        print("👉 Exporte sua lista do IMDb e salve o .csv na pasta 'data/' do projeto.")
        print("   (Veja a seção 'Exportar o CSV do IMDb' no README.md.)")
        sys.exit(1)

    # Seleciona o arquivo modificado mais recentemente.
    mais_recente = max(arquivos, key=os.path.getmtime)
    data_mod = datetime.fromtimestamp(os.path.getmtime(mais_recente)).strftime("%d/%m/%Y %H:%M")
    print(f"✔️  CSV mais recente detectado: '{os.path.relpath(mais_recente, RAIZ_PROJETO)}' "
          f"(modificado em {data_mod})")
    dias = idade_do_export(mais_recente)
    if dias > DIAS_EXPORT_ANTIGO:
        print(f"⚠️  Esse export tem {dias} dias: o que você adicionou/removeu na lista do IMDb desde")
        print("   então ainda não chegou ao Notion. Exporte a lista de novo quando puder.")
    return mais_recente


# Export com mais dias que isto gera um aviso (e entra na notificação do fim da execução).
DIAS_EXPORT_ANTIGO = 14


def idade_do_export(caminho: str) -> int:
    """Idade do arquivo, em dias inteiros."""
    return int((datetime.now().timestamp() - os.path.getmtime(caminho)) // 86400)


def validar_colunas(colunas, caminho: str) -> None:
    """
    Encerra com mensagem clara se o CSV não tiver as colunas que os scripts usam.

    Sem esta checagem, um arquivo errado (outro CSV qualquer, ou um export cujo
    formato o IMDb mudou) seria lido "com sucesso" e geraria escritas erradas: sem
    'Your Rating', por exemplo, todo título viraria "Não Assistido"; sem 'Directors',
    os diretores seriam apagados.
    """
    faltando = [nome for nome in COLUNAS_OBRIGATORIAS if nome not in (colunas or [])]
    if faltando:
        print(f"❌ ERRO: '{os.path.relpath(caminho, RAIZ_PROJETO)}' não parece um export de lista do IMDb.")
        print(f"   Colunas ausentes: {', '.join(faltando)}")
        print("👉 Exporte a lista de novo no IMDb (menu ••• → Export) e salve o .csv na pasta "
              f"'{PASTA_DADOS}/'. Nada foi alterado no Notion.")
        sys.exit(1)


def carregar_csv(caminho: str) -> dict:
    """
    Lê o CSV e devolve um dicionário {imdb_id: linha} para buscas rápidas.

    Usa o encoding 'utf-8-sig' para lidar com o BOM que o Excel costuma inserir.
    Valida o cabeçalho antes de usar (ver `validar_colunas`).
    """
    base = {}
    print(f"\n⏳ Lendo o banco de dados local: {os.path.relpath(caminho, RAIZ_PROJETO)}...")

    with open(caminho, mode="r", encoding="utf-8-sig", newline="") as arquivo:
        leitor = csv.DictReader(arquivo)
        validar_colunas(leitor.fieldnames, caminho)
        for linha in leitor:
            imdb_id = (linha.get(COL_ID) or "").strip()
            if imdb_id:
                base[imdb_id] = linha

    if not base:
        print(f"❌ ERRO: '{os.path.relpath(caminho, RAIZ_PROJETO)}' não tem nenhum título. Nada foi alterado no Notion.")
        sys.exit(1)

    print(f"✔️  Base local carregada: {len(base)} registros indexados.")
    fora = [linha for linha in base.values() if not eh_filme(linha) and not eh_serie(linha)]
    if fora:
        exemplos = ", ".join(f"{(l.get(COL_TITLE) or '').strip()} ({(l.get(COL_CATEGORY) or '?').strip()})"
                             for l in fora[:5])
        print(f"ℹ️  {len(fora)} título(s) da lista não são filme nem série e ficam fora das bases: {exemplos}")
    return base


def identidade(linha: dict) -> tuple:
    """
    (título, título original, ano, url) de uma linha — o que a reconciliação usa
    para reconhecer que um título só trocou de ID no IMDb (ver core/reconciliacao.py).
    """
    achado = re.search(r"\d{4}", linha.get(COL_YEAR) or "")
    return (
        (linha.get(COL_TITLE) or "").strip(),
        (linha.get(COL_ORIGINAL_TITLE) or "").strip(),
        int(achado.group(0)) if achado else None,
        (linha.get(COL_URL) or "").strip(),
    )
