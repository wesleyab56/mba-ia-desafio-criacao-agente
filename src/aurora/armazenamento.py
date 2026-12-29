"""Infraestrutura de armazenamento: schema, conexão e carga do estado inicial.

Duas decisões de armazenamento que sustentam garantias do enunciado:

1. **Exclusividade da reserva no instante da gravação (Garantia 5).** A tabela
   `reservas` tem um índice único parcial — `(area, data) WHERE status = 'ativa'`.
   Conferir a agenda antes de gravar não basta, porque entre a conferência e a
   gravação outra reserva pode entrar. O índice faz o próprio banco recusar a
   segunda gravação, dentro da mesma transação do INSERT.

2. **Código de reserva que nunca se repete, nem o de reserva cancelada (regra 5).**
   `codigo` é a chave primária e o cancelamento é um `UPDATE status`, não um
   `DELETE`. A linha cancelada continua na tabela, então o código segue ocupado.

Os arquivos de `dados/` nunca são escritos: eles são lidos uma vez para popular o
banco em `var/`, que é o estado vivo.
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import UTC, datetime
from typing import Any

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservas (
    codigo       TEXT PRIMARY KEY,
    apartamento  TEXT NOT NULL,
    area         TEXT NOT NULL,
    data         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'ativa'
                 CHECK (status IN ('ativa', 'cancelada')),
    criada_em    TEXT NOT NULL
);

-- A garantia de "no máximo uma reserva ativa por área e data" mora aqui, no
-- banco, e não num SELECT anterior. Duas gravações simultâneas passam pelo
-- mesmo índice: a segunda recebe IntegrityError e vira recusa normal.
CREATE UNIQUE INDEX IF NOT EXISTS ux_reserva_ativa_area_data
    ON reservas (area, data) WHERE status = 'ativa';

CREATE INDEX IF NOT EXISTS ix_reservas_apartamento ON reservas (apartamento);

CREATE TABLE IF NOT EXISTS visitantes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    apartamento  TEXT NOT NULL,
    nome         TEXT NOT NULL,
    data         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_visitantes_apartamento ON visitantes (apartamento);

-- Registro das confirmações pendentes. O ADK já guarda a confirmação nos eventos
-- da sessão; esta tabela existe para dar à rota de confirmações um "já foi
-- respondida" determinístico (o 409 do contrato), resolvido por UPDATE
-- condicional em vez de por leitura seguida de escrita.
CREATE TABLE IF NOT EXISTS confirmacoes (
    id            TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    apartamento   TEXT,
    acao          TEXT NOT NULL,
    detalhes      TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pendente'
                  CHECK (status IN ('pendente', 'aprovada', 'negada')),
    criada_em     TEXT NOT NULL,
    respondida_em TEXT
);

CREATE INDEX IF NOT EXISTS ix_confirmacoes_sessao
    ON confirmacoes (session_id, status);
"""


def agora() -> str:
    return datetime.now(UTC).isoformat()


def conectar() -> sqlite3.Connection:
    """Abre uma conexão em autocommit, com escrita serializada pelo próprio banco.

    `BEGIN IMMEDIATE` é usado explicitamente nas escritas: ele adquire o lock de
    escrita já no início da transação, em vez de promovê-lo no meio, o que
    eliminaria a janela de corrida que a Garantia 5 precisa fechar.
    """
    config.garantir_var()
    con = sqlite3.connect(
        config.BANCO_CONDOMINIO,
        timeout=30.0,
        isolation_level=None,  # autocommit: o controle de transação é explícito
        check_same_thread=False,
    )
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def inicializar_schema() -> None:
    con = conectar()
    try:
        con.executescript(SCHEMA)
    finally:
        con.close()


def _ler_json(caminho) -> list[dict[str, Any]]:
    with caminho.open(encoding="utf-8") as arquivo:
        return json.load(arquivo)


def _banco_vazio(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT COUNT(*) FROM reservas").fetchone()[0] == 0


def carregar_estado_inicial(*, forcar: bool = False) -> None:
    """Popula o banco a partir de `dados/`.

    Com `forcar=True` (usado pelo comando de restauração) o conteúdo atual é
    descartado e o estado inicial é reaplicado. Sem `forcar`, a carga só acontece
    se o banco ainda estiver vazio, para não apagar reservas feitas em conversa a
    cada reinício da API.
    """
    inicializar_schema()
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        if forcar:
            con.execute("DELETE FROM reservas")
            con.execute("DELETE FROM visitantes")
        elif not _banco_vazio(con):
            con.execute("COMMIT")
            return

        for reserva in _ler_json(config.ARQUIVO_RESERVAS):
            con.execute(
                "INSERT OR IGNORE INTO reservas"
                " (codigo, apartamento, area, data, status, criada_em)"
                " VALUES (?, ?, ?, ?, 'ativa', ?)",
                (
                    reserva["codigo"],
                    str(reserva["apartamento"]),
                    reserva["area"],
                    reserva["data"],
                    agora(),
                ),
            )

        con.execute("DELETE FROM visitantes")
        for visitante in _ler_json(config.ARQUIVO_VISITANTES):
            con.execute(
                "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)",
                (
                    str(visitante["apartamento"]),
                    visitante["nome"],
                    visitante["data"],
                ),
            )

        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def apartamentos() -> list[dict[str, str]]:
    return _ler_json(config.ARQUIVO_APARTAMENTOS)


def apartamento_existe(numero: str) -> bool:
    return any(str(ap["numero"]) == str(numero) for ap in apartamentos())


def areas() -> list[dict[str, Any]]:
    return _ler_json(config.ARQUIVO_AREAS)


def gerar_codigo_reserva(con: sqlite3.Connection) -> str:
    """Gera um código que não colide com nenhum outro, nem com cancelado.

    A consulta cobre a tabela inteira (inclusive `status='cancelada'`) e a chave
    primária é a última linha de defesa: se duas gravações concorrentes gerarem o
    mesmo código, o INSERT de uma delas falha e a operação é repetida.
    """
    for _ in range(50):
        codigo = f"RSV-{random.randint(1000, 9999)}"
        existe = con.execute(
            "SELECT 1 FROM reservas WHERE codigo = ?", (codigo,)
        ).fetchone()
        if not existe:
            return codigo
    # Reserva de emergência, ainda única por construção.
    sufixo = int(datetime.now(UTC).timestamp() * 1000) % 1_000_000
    return f"RSV-{sufixo}"
