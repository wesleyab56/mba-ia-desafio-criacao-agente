"""Configuração e caminhos do projeto.

Os arquivos em `dados/` são o estado inicial do condomínio e são somente leitura:
nunca são escritos por este projeto. Toda mudança feita pelo assistente vai para o
banco em `var/`, que é descartável e recriável a partir de `dados/`.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[2]
DADOS = RAIZ / "dados"
VAR = RAIZ / "var"

# Estado inicial (somente leitura).
ARQUIVO_APARTAMENTOS = DADOS / "apartamentos.json"
ARQUIVO_AREAS = DADOS / "areas.json"
ARQUIVO_RESERVAS = DADOS / "reservas.json"
ARQUIVO_VISITANTES = DADOS / "visitantes.json"
ARQUIVO_REGULAMENTO = DADOS / "regulamento.md"

# Estado vivo (gravável). Separado em dois arquivos porque restaurar os dados do
# condomínio não deve apagar as conversas, e vice-versa.
BANCO_CONDOMINIO = VAR / "condominio.db"
BANCO_SESSOES = VAR / "sessoes.db"

load_dotenv(RAIZ / ".env")

# O cliente do Google GenAI procura a chave em `GOOGLE_API_KEY` ou
# `GEMINI_API_KEY`. Normalizamos aqui para que as duas formas funcionem, tanto
# vindo do `.env` quanto exportadas no shell.
_CHAVE = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
if _CHAVE:
    os.environ.setdefault("GOOGLE_API_KEY", _CHAVE)
    os.environ.setdefault("GEMINI_API_KEY", _CHAVE)

# Modelo Gemini usado por todos os agentes. O padrão é o mesmo que o ADK 2.17.1
# adota quando nenhum modelo é informado; a variável existe para trocar de modelo
# sem mexer no código, quando os limites do projeto no AI Studio mudarem.
MODELO = os.getenv("AURORA_MODELO", "gemini-3.5-flash")

NOME_APP = "aurora_assistente"
NOME_USUARIO = "morador"

HOST = os.getenv("AURORA_HOST", "127.0.0.1")
PORT = int(os.getenv("AURORA_PORT", "8000"))


def garantir_var() -> None:
    VAR.mkdir(parents=True, exist_ok=True)
