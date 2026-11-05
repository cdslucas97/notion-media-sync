"""
MIGRAÇÃO ÚNICA — envia suas NOTAS pessoais do IMDb para o Trakt.

O importador oficial do Trakt cobre histórico e watchlist, mas NÃO importa notas
(ratings). Este script preenche esse gap: lê o CSV mais recente exportado do IMDb
(pasta data/) e envia suas notas ao Trakt via POST /sync/ratings, usando o código
IMDb (ex.: tt0903747) como identificador estável.

Salvaguardas (operação única, não código de produção):
- DRY-RUN é o PADRÃO: sem `--executar`, o script só mostra o que faria e não envia
  nada (nem precisa de token — dá para prever antes mesmo de autorizar o app).
- Envio real exige DUAS travas: a flag `--executar` E uma confirmação digitada.
- Respeita 1 POST/segundo (throttle em trakt_client) e trata HTTP 429 com backoff.
- Usa o endpoint BULK: poucas requisições (lotes), não uma por título.

Uso:
    python scripts/migracao_notas_trakt.py                 # DRY-RUN (padrão)
    python scripts/migracao_notas_trakt.py --executar      # envio real (com confirmação)

Rode a partir da raiz do projeto (a descoberta do CSV usa o caminho data/).
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

# Permite importar o núcleo `core` (raiz do projeto) e o helper `trakt_client`
# (mesma pasta). Importar `core` cedo também força a saída em UTF-8 no Windows.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import csv_loader  # noqa: E402
import trakt_client  # noqa: E402

# Coluna do CSV do IMDb com a data em que você avaliou o título.
COL_DATE_RATED = "Date Rated"

# Tamanho do lote enviado por POST. O /sync/ratings é bulk; lotes moderados dão
# feedback de progresso e mantêm cada requisição pequena.
TAMANHO_LOTE = 100

# Onde registrar o resultado do envio real (pasta data/ é ignorada pelo git).
ARQUIVO_RESULTADO = os.path.join("data", "migracao_notas_resultado.json")


def _nota_trakt(valor) -> int | None:
    """Converte a 'Your Rating' do IMDb (1–10) numa nota válida do Trakt (1–10)."""
    try:
        nota = int(float(valor))
    except (ValueError, TypeError):
        return None
    return nota if 1 <= nota <= 10 else None


def _rated_at(data_rated: str) -> str | None:
    """Converte 'Date Rated' (AAAA-MM-DD) do IMDb em ISO 8601 UTC para o Trakt."""
    data_rated = (data_rated or "").strip()
    if not data_rated:
        return None
    try:
        dt = datetime.strptime(data_rated[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def coletar_notas(csv_db: dict) -> tuple:
    """
    Percorre o CSV e separa as notas em filmes e séries.

    Só entram títulos COM nota pessoal ('Your Rating' preenchida). Devolve
    (filmes, series, sem_nota, sem_tipo), onde filmes/series são listas de tuplas
    (imdb_id, titulo, item) e `item` é o dicionário pronto para o payload do Trakt.
    """
    filmes, series = [], []
    sem_nota = 0
    sem_tipo = []

    for imdb_id, row in csv_db.items():
        nota = _nota_trakt(row.get(csv_loader.COL_YOUR_RATING))
        if nota is None:
            sem_nota += 1
            continue

        item = {"rating": nota, "ids": {"imdb": imdb_id}}
        rated_at = _rated_at(row.get(COL_DATE_RATED))
        if rated_at:
            item["rated_at"] = rated_at

        titulo = (row.get(csv_loader.COL_TITLE) or "").strip() or "(sem título)"
        registro = (imdb_id, titulo, item)

        if csv_loader.eh_serie(row):
            series.append(registro)
        elif csv_loader.eh_filme(row):
            filmes.append(registro)
        else:
            # Título sem 'Title Type' reconhecível: não dá para classificar.
            sem_tipo.append(f"{titulo} [{imdb_id}]")

    return filmes, series, sem_nota, sem_tipo


def _lotes(itens: list, tamanho: int):
    """Divide uma lista em blocos de no máximo `tamanho` elementos."""
    for inicio in range(0, len(itens), tamanho):
        yield itens[inicio:inicio + tamanho]


def _resumo(filmes: list, series: list, sem_nota: int, sem_tipo: list) -> None:
    """Imprime o resumo do que será (ou seria) enviado."""
    print("\n" + "=" * 60)
    print("📊  RESUMO DAS NOTAS A MIGRAR")
    print("=" * 60)
    print(f"  Filmes com nota .............. {len(filmes)}")
    print(f"  Séries com nota .............. {len(series)}")
    print(f"  Total a enviar ............... {len(filmes) + len(series)}")
    print(f"  Ignorados (sem nota pessoal) . {sem_nota}")
    print(f"  Ignorados (tipo indefinido) .. {len(sem_tipo)}")
    total_lotes = (len(list(_lotes(filmes, TAMANHO_LOTE)))
                   + len(list(_lotes(series, TAMANHO_LOTE))))
    print(f"  Requisições POST previstas ... {total_lotes} (lotes de até {TAMANHO_LOTE})")

    amostra = (filmes[:3] + series[:3])
    if amostra:
        print("\n  Amostra:")
        for imdb_id, titulo, item in amostra:
            quando = item.get("rated_at", "sem data")
            print(f"    - {titulo} [{imdb_id}] → nota {item['rating']} ({quando})")
    if sem_tipo:
        print(f"\n  ⚠️  {len(sem_tipo)} título(s) sem 'Title Type' foram descartados "
              f"(ex.: {sem_tipo[0]}).")
    print("=" * 60)


def _enviar(client, filmes: list, series: list) -> dict:
    """
    Envia as notas ao Trakt em lotes e acumula 'added' e 'not_found'.

    Cada lote é um POST /sync/ratings com o array 'movies' OU 'shows'. Devolve um
    dicionário agregado {'added': {...}, 'not_found': {'movies': [...], 'shows': [...]}}.
    """
    total_adicionadas = 0
    nao_encontrados = {"movies": [], "shows": []}

    planos = [("movies", filmes), ("shows", series)]
    numero_lote = 0
    for chave, itens in planos:
        for lote in _lotes(itens, TAMANHO_LOTE):
            numero_lote += 1
            payload = {chave: [item for _id, _titulo, item in lote]}
            print(f"  → Lote {numero_lote} ({chave}, {len(lote)} item(ns))...", end=" ", flush=True)

            resposta = client.request("POST", "/sync/ratings", json_body=payload)
            if resposta.status_code not in (200, 201):
                print(f"[Falha HTTP {resposta.status_code}: {resposta.text[:150]}]")
                # Não aborta a migração inteira por um lote; segue e registra.
                continue

            corpo = resposta.json()
            adicionadas = corpo.get("added", {})
            total_adicionadas += adicionadas.get("movies", 0) + adicionadas.get("shows", 0)
            for tipo in ("movies", "shows"):
                for obj in corpo.get("not_found", {}).get(tipo, []):
                    nao_encontrados[tipo].append(obj.get("ids", {}).get("imdb") or obj)
            print("[ok]")

    return {"added": total_adicionadas, "not_found": nao_encontrados}


def _registrar_resultado(resultado: dict) -> None:
    """Grava o resultado do envio real em data/ (fora do versionamento)."""
    os.makedirs("data", exist_ok=True)
    resultado = {**resultado, "quando": datetime.now(timezone.utc).isoformat()}
    with open(ARQUIVO_RESULTADO, "w", encoding="utf-8") as arquivo:
        json.dump(resultado, arquivo, indent=2, ensure_ascii=False)
    print(f"\n📄 Resultado salvo em {ARQUIVO_RESULTADO}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migra as notas pessoais do IMDb (CSV) para o Trakt (DRY-RUN por padrão).")
    parser.add_argument("--executar", action="store_true",
                        help="Envia de verdade ao Trakt (exige confirmação digitada). "
                             "Sem esta flag, roda em DRY-RUN.")
    args = parser.parse_args()

    print("=" * 60)
    print("🎯 MIGRAÇÃO DE NOTAS IMDb → TRAKT" + ("" if args.executar else "  (DRY-RUN)"))
    print("=" * 60)

    csv_db = csv_loader.carregar_csv(csv_loader.descobrir_arquivo_csv())
    filmes, series, sem_nota, sem_tipo = coletar_notas(csv_db)
    _resumo(filmes, series, sem_nota, sem_tipo)

    if not filmes and not series:
        print("\nNada a migrar (nenhuma nota pessoal encontrada no CSV).")
        return

    # ---- Trava 1: a flag --executar ----
    if not args.executar:
        print("\n🧪 DRY-RUN: nada foi enviado ao Trakt.")
        print("   Para enviar de verdade: python scripts/migracao_notas_trakt.py --executar")
        return

    # ---- Trava 2: confirmação digitada ----
    print("\n⚠️  Você está prestes a ESCREVER notas na sua conta do Trakt.")
    confirmacao = input('   Para confirmar, digite exatamente ENVIAR (qualquer outra coisa cancela): ').strip()
    if confirmacao != "ENVIAR":
        print("Cancelado. Nada foi enviado.")
        return

    client = trakt_client.autenticar()
    print("\n🚀 Enviando notas ao Trakt...")
    resultado = _enviar(client, filmes, series)

    print("\n" + "=" * 60)
    print("📊  RESULTADO DO ENVIO")
    print("=" * 60)
    print(f"  Notas adicionadas/atualizadas: {resultado['added']}")
    nao_achados = resultado["not_found"]["movies"] + resultado["not_found"]["shows"]
    print(f"  Não encontrados no Trakt ....: {len(nao_achados)}")
    if nao_achados:
        print("   (IMDb IDs que o Trakt não reconheceu — confira na auditoria):")
        for item in nao_achados[:20]:
            print(f"     - {item}")
        if len(nao_achados) > 20:
            print(f"     ... e mais {len(nao_achados) - 20}.")
    print("=" * 60)
    _registrar_resultado(resultado)
    print("\n👉 Rode a auditoria para validar: python scripts/auditoria_migracao.py")


if __name__ == "__main__":
    main()
