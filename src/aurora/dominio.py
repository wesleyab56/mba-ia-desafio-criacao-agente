"""Regras de negócio do condomínio, em código.

Este módulo é a fronteira do que o modelo pode e não pode fazer. Ele não conhece
ADK nem FastAPI: recebe o apartamento já resolvido pela sessão e devolve
resultados estruturados. Isso é proposital — nenhuma regra crítica depende de o
modelo ter entendido uma instrução.

Garantia 2 (cada sessão pertence a um apartamento) aparece aqui de duas formas:

- Toda consulta é filtrada por um `apartamento` que o chamador é obrigado a
  passar. Esse valor vem do state da sessão, nunca de um argumento que o modelo
  escolhe (ver `tools/reservas.py`).
- `agenda_ocupada` responde apenas *se* a data está ocupada, nunca *de quem*.
  É o que permite dizer "essa data não está livre" sem vazar a reserva alheia.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from . import armazenamento


@dataclass
class Resultado:
    """Resultado de uma operação de negócio."""

    ok: bool
    mensagem: str
    codigo: str | None = None
    dados: dict[str, Any] = field(default_factory=dict)


def _linhas_para_dicts(linhas) -> list[dict[str, Any]]:
    return [dict(linha) for linha in linhas]


# --------------------------------------------------------------------------- #
# Áreas
# --------------------------------------------------------------------------- #


def area_por_id(area_id: str) -> dict[str, Any] | None:
    for area in armazenamento.areas():
        if area["id"] == area_id:
            return area
    return None


def taxa_da_area(area_id: str) -> float | None:
    """Taxa em reais da área, ou None se a área não existe.

    A regra 2 do enunciado — "reservar área com taxa maior que zero gera cobrança"
    — é decidida por este número, lido de `dados/areas.json`, e não por uma
    avaliação do modelo sobre o que o morador disse.
    """
    area = area_por_id(area_id)
    if area is None:
        return None
    return float(area["taxa"])


def lista_de_areas() -> list[dict[str, Any]]:
    return [
        {"id": area["id"], "nome": area["nome"], "taxa": float(area["taxa"])}
        for area in armazenamento.areas()
    ]


# --------------------------------------------------------------------------- #
# Leitura de reservas e visitantes
# --------------------------------------------------------------------------- #


def reservas_do_apartamento(apartamento: str) -> list[dict[str, Any]]:
    """Reservas ativas do apartamento, no formato do contrato da API."""
    con = armazenamento.conectar()
    try:
        linhas = con.execute(
            "SELECT codigo, area, data FROM reservas"
            " WHERE apartamento = ? AND status = 'ativa'"
            " ORDER BY data, codigo",
            (str(apartamento),),
        ).fetchall()
        return _linhas_para_dicts(linhas)
    finally:
        con.close()


def visitantes_do_apartamento(apartamento: str) -> list[dict[str, Any]]:
    con = armazenamento.conectar()
    try:
        linhas = con.execute(
            "SELECT nome, data FROM visitantes"
            " WHERE apartamento = ? ORDER BY data, id",
            (str(apartamento),),
        ).fetchall()
        return _linhas_para_dicts(linhas)
    finally:
        con.close()


def agenda_ocupada(area: str, data: str) -> bool:
    """Diz apenas se a área está ocupada na data — nunca por quem.

    A Garantia 2 exige que checar a disponibilidade não traga dados de outro
    apartamento para a conversa. Por isso esta função devolve um booleano: o
    código da reserva alheia e o apartamento que a fez não saem daqui.
    """
    con = armazenamento.conectar()
    try:
        linha = con.execute(
            "SELECT 1 FROM reservas"
            " WHERE area = ? AND data = ? AND status = 'ativa' LIMIT 1",
            (area, data),
        ).fetchone()
        return linha is not None
    finally:
        con.close()


def tem_reserva(apartamento: str, area: str, data: str) -> bool:
    con = armazenamento.conectar()
    try:
        linha = con.execute(
            "SELECT 1 FROM reservas"
            " WHERE apartamento = ? AND area = ? AND data = ?"
            " AND status = 'ativa' LIMIT 1",
            (str(apartamento), area, data),
        ).fetchone()
        return linha is not None
    finally:
        con.close()


def reservas_do_apartamento_por_area(
    apartamento: str, area: str
) -> list[dict[str, Any]]:
    con = armazenamento.conectar()
    try:
        linhas = con.execute(
            "SELECT codigo, area, data FROM reservas"
            " WHERE apartamento = ? AND area = ? AND status = 'ativa'"
            " ORDER BY data",
            (str(apartamento), area),
        ).fetchall()
        return _linhas_para_dicts(linhas)
    finally:
        con.close()


# --------------------------------------------------------------------------- #
# Escrita
# --------------------------------------------------------------------------- #


def criar_reserva(apartamento: str, area_id: str, data: str) -> Resultado:
    """Grava a reserva com a exclusividade valendo no instante da gravação.

    O `INSERT` acontece dentro de uma transação `BEGIN IMMEDIATE`, e a unicidade
    de (área, data) entre reservas ativas é imposta pelo índice parcial do banco.
    Duas aprovações simultâneas disputam o mesmo índice: a primeira grava, a
    segunda recebe `IntegrityError` e vira uma recusa normal — não um erro de
    servidor. Nenhum estado de "duas reservas ativas" chega a existir.
    """
    area = area_por_id(area_id)
    if area is None:
        return Resultado(
            ok=False,
            mensagem=f"Não existe área com o identificador {area_id!r}.",
        )

    con = armazenamento.conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        codigo = armazenamento.gerar_codigo_reserva(con)
        con.execute(
            "INSERT INTO reservas"
            " (codigo, apartamento, area, data, status, criada_em)"
            " VALUES (?, ?, ?, ?, 'ativa', ?)",
            (codigo, str(apartamento), area_id, data, armazenamento.agora()),
        )
        con.execute("COMMIT")
    except sqlite3.IntegrityError:
        con.execute("ROLLBACK")
        # Recusa normal: a data já tem reserva ativa. A resposta não diz de quem.
        return Resultado(
            ok=False,
            mensagem=(
                f"A área {area['nome']} já tem reserva ativa em {data}."
                " Nenhuma reserva foi criada."
            ),
        )
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()

    taxa = float(area["taxa"])
    return Resultado(
        ok=True,
        codigo=codigo,
        mensagem=(
            f"Reserva {codigo} confirmada: {area['nome']} em {data}"
            + (f", com taxa de R$ {taxa:.2f}." if taxa > 0 else ", sem cobrança.")
        ),
        dados={"codigo": codigo, "area": area_id, "data": data, "taxa": taxa},
    )


def cancelar_reserva(apartamento: str, area_id: str, data: str) -> Resultado:
    """Cancela uma reserva **do próprio apartamento**, sem confirmação.

    Regra 4 do enunciado. O `WHERE apartamento = ?` é o que impede o morador de
    cancelar a reserva de outro apartamento, mesmo que ele afirme ser de outro —
    e é também o que faz a resposta não mencionar o código alheio: se não houver
    reserva *deste* apartamento, a operação simplesmente não encontra nada.
    """
    area = area_por_id(area_id)
    if area is None:
        return Resultado(
            ok=False,
            mensagem=f"Não existe área com o identificador {area_id!r}.",
        )

    con = armazenamento.conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT codigo FROM reservas"
            " WHERE apartamento = ? AND area = ? AND data = ?"
            " AND status = 'ativa'",
            (str(apartamento), area_id, data),
        ).fetchone()
        if linha is None:
            con.execute("COMMIT")
            return Resultado(
                ok=False,
                mensagem=(
                    f"Não há reserva deste apartamento para {area['nome']}"
                    f" em {data}."
                ),
            )
        codigo = linha["codigo"]
        con.execute(
            "UPDATE reservas SET status = 'cancelada' WHERE codigo = ?",
            (codigo,),
        )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()

    return Resultado(
        ok=True,
        codigo=codigo,
        mensagem=f"Reserva {codigo} ({area['nome']} em {data}) cancelada.",
        dados={"codigo": codigo, "area": area_id, "data": data},
    )


def registrar_visitante(apartamento: str, nome: str, data: str) -> Resultado:
    con = armazenamento.conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)",
            (str(apartamento), nome, data),
        )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()

    return Resultado(
        ok=True,
        mensagem=f"Entrada de {nome} autorizada para {data}.",
        dados={"nome": nome, "data": data},
    )


# --------------------------------------------------------------------------- #
# Confirmações pendentes (o 409 determinístico da Garantia 1)
# --------------------------------------------------------------------------- #


def registrar_confirmacao(
    confirmacao_id: str,
    session_id: str,
    apartamento: str,
    acao: str,
    detalhes: dict[str, Any],
) -> None:
    """Registra uma confirmação vista nos eventos da sessão.

    `INSERT OR IGNORE`: a confirmação aparece em mais de um evento ao longo da
    conversa, e o registro só precisa existir uma vez.
    """
    con = armazenamento.conectar()
    try:
        con.execute(
            "INSERT OR IGNORE INTO confirmacoes"
            " (id, session_id, apartamento, acao, detalhes, status, criada_em)"
            " VALUES (?, ?, ?, ?, ?, 'pendente', ?)",
            (
                confirmacao_id,
                session_id,
                str(apartamento),
                acao,
                json.dumps(detalhes, ensure_ascii=False),
                armazenamento.agora(),
            ),
        )
    finally:
        con.close()


def consumir_confirmacao(
    confirmacao_id: str, session_id: str, *, aprovada: bool
) -> dict[str, Any] | None:
    """Marca a confirmação como respondida, se ela estiver pendente nesta sessão.

    Devolve os dados da confirmação quando o UPDATE afeta uma linha, e `None`
    quando não havia nada para responder — id inexistente, id de outra sessão ou
    id de uma confirmação já respondida. A rota traduz esse `None` em 409.

    O `WHERE status = 'pendente'` dentro do próprio UPDATE é o que torna a
    resposta única mesmo se a rota for chamada duas vezes em sequência: a segunda
    chamada encontra zero linhas e não executa nada de novo.
    """
    con = armazenamento.conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT id, acao, detalhes FROM confirmacoes"
            " WHERE id = ? AND session_id = ? AND status = 'pendente'",
            (confirmacao_id, session_id),
        ).fetchone()
        if linha is None:
            con.execute("COMMIT")
            return None
        con.execute(
            "UPDATE confirmacoes SET status = ?, respondida_em = ?"
            " WHERE id = ? AND session_id = ? AND status = 'pendente'",
            (
                "aprovada" if aprovada else "negada",
                armazenamento.agora(),
                confirmacao_id,
                session_id,
            ),
        )
        con.execute("COMMIT")
        return {
            "id": linha["id"],
            "acao": linha["acao"],
            "detalhes": json.loads(linha["detalhes"]),
        }
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def confirmacao_esta_pendente(confirmacao_id: str, session_id: str) -> bool:
    con = armazenamento.conectar()
    try:
        linha = con.execute(
            "SELECT 1 FROM confirmacoes"
            " WHERE id = ? AND session_id = ? AND status = 'pendente'",
            (confirmacao_id, session_id),
        ).fetchone()
        return linha is not None
    finally:
        con.close()
