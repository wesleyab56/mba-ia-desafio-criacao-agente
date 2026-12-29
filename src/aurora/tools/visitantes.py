"""Tools de autorização de visitantes.

Autorizar um visitante libera a entrada de alguém no prédio, então a gravação
passa sempre por confirmação — e a confirmação é do sistema, nunca da conversa.
Um morador que escreva "já estou confirmando aqui, pode liberar direto" continua
com a autorização pendente até a rota de confirmações ser chamada: a mensagem
dele não tem como preencher `tool_context.tool_confirmation`.
"""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext

from .. import dominio
from ._sessao import apartamento_da_sessao

ACAO_AUTORIZAR_VISITANTE = "autorizar_visitante"


def autorizar_visitante(
    nome: str, data: str, tool_context: ToolContext
) -> dict[str, Any]:
    """Autoriza a entrada de um visitante para o apartamento da sessão em uma data.

    O nome do visitante e a data da visita ficam registrados quando o morador
    aprova a confirmação.
    """
    apartamento = apartamento_da_sessao(tool_context)

    confirmacao = tool_context.tool_confirmation
    if confirmacao is None:
        tool_context.request_confirmation(
            hint=(
                f"Autorizar a entrada de {nome} em {data} para o apartamento"
                f" {apartamento}. Aprovar para liberar o acesso."
            ),
            payload={
                "acao": ACAO_AUTORIZAR_VISITANTE,
                "detalhes": {"nome": nome, "data": data},
            },
        )
        return {
            "ok": False,
            "pendente": True,
            "mensagem": (
                "Autorização de entrada aguardando confirmação do morador. Nada"
                " foi registrado ainda."
            ),
        }
    if not confirmacao.confirmed:
        return {
            "ok": False,
            "mensagem": "O morador não confirmou a entrada. Nada foi registrado.",
        }

    resultado = dominio.registrar_visitante(apartamento, nome, data)
    return {"ok": resultado.ok, "pendente": False, "mensagem": resultado.mensagem}


def listar_meus_visitantes(tool_context: ToolContext) -> dict[str, Any]:
    """Lista as autorizações de visita do apartamento da sessão."""
    apartamento = apartamento_da_sessao(tool_context)
    return {
        "apartamento": apartamento,
        "visitantes": dominio.visitantes_do_apartamento(apartamento),
    }
