"""
AUDITORIA DA MIGRAÇÃO — compara Trakt × Notion × CSV.

Cruza as três fontes por código IMDb e gera um relatório de divergências em
`data/auditoria.md`, para validar o critério de aceite da fase: 100% dos itens do
CSV presentes no Trakt (ou divergências explicadas e aceitas, uma a uma).

Fontes e o que "presente" significa em cada uma:
- CSV  (data/): fonte histórica; separa filmes/séries e marca quais têm nota pessoal.
- Trakt: união de watched ∪ watchlist ∪ ratings por domínio (o que existe na conta).
- Notion: IDs já cadastrados nas bases de Filmes e de Séries (LEITURA apenas).

⚠️ Este script NÃO escreve em nenhuma fonte externa (nem Notion, nem Trakt). Só lê
e produz o arquivo local `data/auditoria.md`.

Uso:
    python scripts/auditoria_migracao.py

Requer o token do Trakt já autorizado (rode antes: python scripts/trakt_client.py).
Rode a partir da raiz do projeto.
"""

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config, csv_loader, notion  # noqa: E402
import trakt_client  # noqa: E402

ARQUIVO_RELATORIO = os.path.join("data", "auditoria.md")

# Endpoints do Trakt cuja união define "presente na conta", por domínio. Cada
# entrada é (caminho, chave_do_objeto): filmes vêm sob "movie", séries sob "show".
FONTES_TRAKT = {
    "filmes": [("/sync/watched/movies", "movie"),
               ("/sync/watchlist/movies", "movie"),
               ("/sync/ratings/movies", "movie")],
    "series": [("/sync/watched/shows", "show"),
               ("/sync/watchlist/shows", "show"),
               ("/sync/ratings/shows", "show")],
}


# ----------------------------------------------------------------------
# Coleta por fonte
# ----------------------------------------------------------------------
def coletar_csv(csv_db: dict) -> dict:
    """
    Devolve, por domínio, os conjuntos de IDs e os títulos.

    Estrutura: {"filmes": {"ids": set, "com_nota": set, "titulos": {id: titulo}},
                "series": {...}}
    """
    resultado = {
        "filmes": {"ids": set(), "com_nota": set(), "titulos": {}},
        "series": {"ids": set(), "com_nota": set(), "titulos": {}},
    }
    for imdb_id, row in csv_db.items():
        if csv_loader.eh_serie(row):
            dominio = "series"
        elif csv_loader.eh_filme(row):
            dominio = "filmes"
        else:
            continue  # tipo indefinido: fora da comparação por domínio

        resultado[dominio]["ids"].add(imdb_id)
        resultado[dominio]["titulos"][imdb_id] = (row.get(csv_loader.COL_TITLE) or "").strip()
        if (row.get(csv_loader.COL_YOUR_RATING) or "").strip():
            resultado[dominio]["com_nota"].add(imdb_id)
    return resultado


def coletar_notion() -> dict:
    """Lê os IDs IMDb já cadastrados no Notion (Filmes e Séries). Só leitura."""
    print("⏳ Lendo o Notion (somente leitura)...")
    filmes_ids, _total_f, _icone_f = notion.NotionClient(config.NOTION_DB_MOVIES).mapear_base()
    series_ids, _total_s, _icone_s = notion.NotionClient(config.NOTION_DB_SERIES).mapear_base()
    return {"filmes": filmes_ids, "series": series_ids}


def coletar_trakt(client) -> dict:
    """
    Lê o Trakt e devolve, por domínio, os conjuntos de IDs.

    `presentes` = união de watched/watchlist/ratings; `ratings` = só os avaliados
    (para checar especificamente a migração de notas).
    """
    print("⏳ Lendo o Trakt (watched + watchlist + ratings)...")
    resultado = {}
    for dominio, fontes in FONTES_TRAKT.items():
        presentes, com_nota = set(), set()
        for caminho, chave in fontes:
            itens = client.coletar(caminho)
            ids = _extrair_ids(itens, chave)
            presentes |= ids
            if caminho.startswith("/sync/ratings"):
                com_nota |= ids
        resultado[dominio] = {"presentes": presentes, "com_nota": com_nota}
    return resultado


def _extrair_ids(itens: list, chave: str) -> set:
    """Extrai os códigos IMDb de uma resposta do Trakt (objetos sob `chave`)."""
    ids = set()
    for item in itens:
        obj = item.get(chave) or {}
        imdb = (obj.get("ids") or {}).get("imdb")
        if imdb:
            ids.add(imdb)
    return ids


# ----------------------------------------------------------------------
# Relatório
# ----------------------------------------------------------------------
def _bloco_lista(titulo: str, ids: set, titulos: dict) -> list:
    """Monta as linhas markdown de uma lista de IDs (com título quando houver)."""
    linhas = [f"### {titulo} ({len(ids)})", ""]
    if not ids:
        linhas.append("_Nenhum._")
        linhas.append("")
        return linhas
    for imdb_id in sorted(ids):
        nome = titulos.get(imdb_id, "")
        linhas.append(f"- `{imdb_id}`" + (f" — {nome}" if nome else ""))
    linhas.append("")
    return linhas


def gerar_relatorio(csv_d: dict, notion_d: dict, trakt_d: dict, arquivo_csv: str) -> str:
    """Monta o relatório de auditoria em markdown e devolve o texto."""
    linhas = [
        "# Auditoria da migração — Trakt × Notion × CSV",
        "",
        f"Gerado em {datetime.now():%d/%m/%Y %H:%M:%S}",
        f"CSV de referência: `{arquivo_csv}`",
        "",
        "> Critério de aceite: **100% dos itens do CSV presentes no Trakt** "
        "(ou divergências explicadas e aceitas, uma a uma).",
        "",
        "## Contagens por domínio",
        "",
        "| Domínio | CSV | CSV c/ nota | Trakt (presentes) | Trakt (ratings) | Notion |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for dominio, rotulo in (("filmes", "Filmes"), ("series", "Séries")):
        linhas.append(
            f"| {rotulo} "
            f"| {len(csv_d[dominio]['ids'])} "
            f"| {len(csv_d[dominio]['com_nota'])} "
            f"| {len(trakt_d[dominio]['presentes'])} "
            f"| {len(trakt_d[dominio]['com_nota'])} "
            f"| {len(notion_d[dominio])} |")
    linhas.append("")

    # Diagnóstico principal e por domínio.
    total_ausentes = 0
    for dominio, rotulo in (("filmes", "Filmes"), ("series", "Séries")):
        ids_csv = csv_d[dominio]["ids"]
        titulos = csv_d[dominio]["titulos"]
        presentes_trakt = trakt_d[dominio]["presentes"]
        ratings_trakt = trakt_d[dominio]["com_nota"]

        ausentes_trakt = ids_csv - presentes_trakt
        notas_ausentes = csv_d[dominio]["com_nota"] - ratings_trakt
        ausentes_notion = ids_csv - notion_d[dominio]
        extra_trakt = presentes_trakt - ids_csv
        extra_notion = notion_d[dominio] - ids_csv
        total_ausentes += len(ausentes_trakt)

        linhas.append(f"## {rotulo}")
        linhas.append("")
        linhas += _bloco_lista("🔴 No CSV mas AUSENTES no Trakt (bloqueia o aceite)",
                               ausentes_trakt, titulos)
        linhas += _bloco_lista("🟠 Com nota no CSV mas SEM rating no Trakt (valida a migração de notas)",
                               notas_ausentes, titulos)
        linhas += _bloco_lista("🟡 No CSV mas ausentes no Notion (informativo)",
                               ausentes_notion, titulos)
        linhas += _bloco_lista("⚪ No Trakt mas fora do CSV (informativo)",
                               extra_trakt, titulos)
        linhas += _bloco_lista("⚪ No Notion mas fora do CSV (informativo)",
                               extra_notion, titulos)

    veredito = ("✅ **APROVADO**: todos os itens do CSV estão presentes no Trakt."
                if total_ausentes == 0
                else f"❌ **PENDENTE**: {total_ausentes} item(ns) do CSV ausente(s) no Trakt "
                     "(ver seções 🔴 acima).")
    linhas.insert(6, f"**Veredito:** {veredito}")
    linhas.insert(7, "")

    return "\n".join(linhas)


def main() -> None:
    config.validar_credenciais("NOTION_TOKEN", "NOTION_DB_MOVIES", "NOTION_DB_SERIES")

    print("=" * 60)
    print("🔎 AUDITORIA DA MIGRAÇÃO (Trakt × Notion × CSV)")
    print("=" * 60)

    arquivo_csv = csv_loader.descobrir_arquivo_csv()
    csv_db = csv_loader.carregar_csv(arquivo_csv)

    csv_d = coletar_csv(csv_db)
    notion_d = coletar_notion()
    client = trakt_client.autenticar()
    trakt_d = coletar_trakt(client)

    relatorio = gerar_relatorio(csv_d, notion_d, trakt_d, arquivo_csv)
    os.makedirs("data", exist_ok=True)
    with open(ARQUIVO_RELATORIO, "w", encoding="utf-8") as arquivo:
        arquivo.write(relatorio)

    ausentes = sum(len(csv_d[d]["ids"] - trakt_d[d]["presentes"]) for d in ("filmes", "series"))
    print(f"\n📄 Relatório salvo em {ARQUIVO_RELATORIO}")
    if ausentes == 0:
        print("✅ APROVADO: 100% dos itens do CSV presentes no Trakt.")
    else:
        print(f"❌ PENDENTE: {ausentes} item(ns) do CSV ausente(s) no Trakt — veja o relatório.")


if __name__ == "__main__":
    main()
