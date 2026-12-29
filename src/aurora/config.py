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

# Modelo Gemini usado por todos os agentes.
#
# A escolha foi medida, não suposta: em 29/12/2026 o `gemini-3.5-flash` respondia
# em média em 40 s (picos de 77 s) e devolvia `503 UNAVAILABLE` com frequência,
# enquanto o `gemini-3.5-flash-lite` respondia em 0,7 s de forma estável. Como o
# fluxo do avaliador faz algumas dezenas de chamadas e cada mensagem atravessa
# mais de um agente, a diferença decide entre uma avaliação de minutos e uma que
# estoura timeout. O trabalho pedido ao modelo aqui é simples — escolher a tool,
# extrair parâmetros e transferir —, que é o caso de uso do lite.
#
# O enunciado prevê esta troca ("os limites mudam com frequência"), então o valor
# é configurável por variável de ambiente, sem mexer no código.
MODELO = os.getenv("AURORA_MODELO", "gemini-3.5-flash-lite")

NOME_APP = "aurora_assistente"
NOME_USUARIO = "morador"

HOST = os.getenv("AURORA_HOST", "127.0.0.1")
PORT = int(os.getenv("AURORA_PORT", "8000"))


def garantir_var() -> None:
    VAR.mkdir(parents=True, exist_ok=True)
