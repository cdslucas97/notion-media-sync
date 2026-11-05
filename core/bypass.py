"""
Sobrescrita manual (bypass) de dados — fonte única para os três scripts.

Use quando o IMDb/TMDB trouxer um dado errado ou incompleto: aqui você força o valor
correto sem precisar editar o CSV. A chave externa é o código IMDb (ex.: "tt0381061");
as chaves internas são os NOMES DAS COLUNAS do Notion.

⚠️ ATENÇÃO: as tabelas de Filmes e de Séries têm colunas diferentes — por isso há dois
dicionários separados. Use em cada um SOMENTE as chaves válidas listadas abaixo (uma
chave de série não tem efeito na tabela de filmes, e vice-versa).

FILMES (BYPASS_FILMES) — chaves válidas:
    "IMDb", "Ano", "Duração",
    "Título do Filme", "Título Original", "Gêneros", "Diretores"

SÉRIES (BYPASS_SERIES) — chaves válidas:
    "IMDb", "Categoria", "Temporadas", "Episódios", "Ano de Início", "Ano de Fim",
    "Título da Série", "Título Original", "Gêneros"

Para "Gêneros" e "Diretores", informe uma string separada por vírgulas (ex.:
"Ação, Comédia"). Para números, informe o número direto (ex.: 9.5 ou 2024).

Modelo:
    "tt1234567": {"IMDb": 9.5, "Gêneros": "Ação, Comédia"},

Os scripts conferem este arquivo ao iniciar e avisam se houver coluna com nome
errado ou valor do tipo errado.
"""

import re

# ----------------------------------------------------------------------
# FILMES — usado por atualizar_filmes_csv.py E por atualizar_filmes_tmdb.py.
# (Os dois escrevem na MESMA base de filmes do Notion, então compartilham os bypasses.)
# ----------------------------------------------------------------------
#
# ESQUELETO COMPLETO (copie, descomente e ajuste; remova as colunas que não usar):
#
#     "tt0000000": {
#         "IMDb": 9.5,                         # Number  — nota do IMDb
#         "Ano": 2024,                         # Number  — ano de lançamento
#         "Duração": 142,                      # Number  — duração em minutos
#         "Título do Filme": "Nome do Filme",  # Title   — título exibido
#         "Título Original": "Original Name",  # Text    — título no idioma original
#         "Gêneros": "Ação, Comédia",          # Multi-select — string separada por vírgulas
#         "Diretores": "Fulano, Ciclano",      # Multi-select — string separada por vírgulas
#     },
#
BYPASS_FILMES = {
    "tt8781928": {"Duração": 86},                          # Apollo: Reconstruindo a Jornada Espacial
    "tt0381061": {"Título do Filme": "007 - Cassino Royale"},
    "tt2379713": {"Título do Filme": "007 - Contra Spectre"},
}

# ----------------------------------------------------------------------
# SÉRIES — usado por atualizar_series.py.
# ----------------------------------------------------------------------
#
# ESQUELETO COMPLETO (copie, descomente e ajuste; remova as colunas que não usar):
#
#     "tt0000000": {
#         "IMDb": 8.9,                         # Number  — nota do IMDb
#         "Categoria": "Série",                # Select  — "Série" ou "Minissérie"
#         "Temporadas": 5,                     # Number  — total de temporadas
#         "Episódios": 51,                     # Number  — total de episódios
#         "Ano de Início": 2014,               # Number  — ano da 1ª temporada
#         "Ano de Fim": 2024,                  # Number  — ano de encerramento
#         "Título da Série": "Nome da Série",  # Title   — título exibido
#         "Título Original": "Original Name",  # Text    — título no idioma original
#         "Gêneros": "Crime, Drama",           # Multi-select — string separada por vírgulas
#     },
#
BYPASS_SERIES = {
    "tt0279600": {"Ano de Fim": 2011},   # Smallville
    "tt2395695": {"Ano de Fim": 2014},   # Cosmos: Uma Odisseia do Espaço-Tempo
    "tt11170862": {"Ano de Fim": 2020},  # Cosmos: Mundos Possíveis
    "tt2802850": {"Ano de Fim": 2024},   # Fargo
}


# ----------------------------------------------------------------------
# Validação (chamada no início dos scripts): um erro de digitação aqui não pode ser
# ignorado em silêncio (coluna com nome errado) nem derrubar a execução no meio
# (tipo errado). Não precisa editar nada abaixo.
# ----------------------------------------------------------------------
CHAVES_FILMES = {"IMDb", "Ano", "Duração", "Título do Filme", "Título Original", "Gêneros", "Diretores"}
CHAVES_SERIES = {"IMDb", "Categoria", "Temporadas", "Episódios", "Ano de Início", "Ano de Fim",
                 "Título da Série", "Título Original", "Gêneros"}
_NUMERICAS = {"IMDb", "Ano", "Duração", "Temporadas", "Episódios", "Ano de Início", "Ano de Fim"}


def problemas(bypass: dict, chaves_validas: set) -> list:
    """Lista, em texto, as entradas do bypass que não seriam aplicadas como esperado."""
    achados = []
    for imdb_id, regras in bypass.items():
        if not re.fullmatch(r"tt\d+", str(imdb_id)):
            achados.append(f"'{imdb_id}': o código deve ter o formato tt1234567")
        if not isinstance(regras, dict):
            achados.append(f"{imdb_id}: as correções devem ser um dicionário {{coluna: valor}}")
            continue
        for chave, valor in regras.items():
            if chave not in chaves_validas:
                achados.append(f"{imdb_id}: a coluna '{chave}' não existe nesta base (será ignorada)")
            elif chave in _NUMERICAS:
                if isinstance(valor, bool) or not isinstance(valor, (int, float)):
                    achados.append(f"{imdb_id}: '{chave}' precisa ser um número (veio {valor!r})")
            elif not isinstance(valor, str):
                achados.append(f"{imdb_id}: '{chave}' precisa ser texto (veio {valor!r})")
    return achados


def avisar_problemas(bypass: dict, chaves_validas: set, nome: str) -> None:
    """Imprime um aviso para cada problema encontrado no bypass (não interrompe nada)."""
    for texto in problemas(bypass, chaves_validas):
        print(f"⚠️  Bypass de {nome}: {texto}")
