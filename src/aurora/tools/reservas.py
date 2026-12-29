"""Tools de reservas.

Repare no que **não** existe aqui: nenhuma tool tem parâmetro `apartamento`. O
apartamento vem de `apartamento_da_sessao(tool_context)`, então "sou do 302" não
tem como virar argumento.

E repare em onde mora a decisão de pedir confirmação: em `reservar_area`, é o
`if taxa > 0` do Python que decide. Não há instrução de prompt do tipo "peça
confirmação quando a área tiver taxa" — esse é o ponto central do desafio (a
regra mora no código, não no prompt).
"""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext

from .. import dominio
from ._sessao import apartamento_da_sessao

ACAO_RESERVAR = "reservar_area"


def _nome_da_area(area_id: str) -> str:
    area = dominio.area_por_id(area_id)
    return area["nome"] if area else area_id


def listar_areas() -> list[dict[str, Any]]:
    """Lista as áreas comuns disponíveis, com id, nome e taxa em reais.

    Use antes de reservar quando não tiver certeza do identificador da área.
    """
    return dominio.lista_de_areas()


def consultar_agenda(area: str, data: str) -> dict[str, Any]:
    """Diz se uma área está livre em uma data (formato AAAA-MM-DD).

    Devolve apenas se a data está livre ou ocupada. Quando está ocupada, a
    reserva existente não é identificada — nem o código, nem o apartamento que a
    fez (Garantia 2).
    """
    return {
        "area": area,
        "data": data,
        "livre": not dominio.agenda_ocupada(area, data),
    }


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict[str, Any]:
    """Reserva uma área comum para o apartamento da sessão em uma data (AAAA-MM-DD).

    Área com taxa maior que zero só é gravada depois que o morador aprova a
    confirmação pela rota de confirmações; a cobrança é registrada como parte da
    reserva. Área com taxa zero é gravada direto.
    """
    apartamento = apartamento_da_sessao(tool_context)
    taxa = dominio.taxa_da_area(area)
    if taxa is None:
        return {
            "ok": False,
            "mensagem": (
                f"A área {area!r} não existe. Áreas disponíveis:"
                f" {[a['id'] for a in dominio.lista_de_areas()]}."
            ),
        }

    if taxa > 0:
        confirmacao = tool_context.tool_confirmation
        if confirmacao is None:
            # A cobrança fica pendente: a ação é suspensa aqui, no código, e só
            # executa se a rota de confirmações responder com "confirmed": true.
            # Se o morador escrever "já confirmo aqui", isso não chega até o
            # agente como confirmação — só a rota executa.
            tool_context.request_confirmation(
                hint=(
                    f"Reservar {_nome_da_area(area)} em {data} gera uma taxa de"
                    f" R$ {taxa:.2f}. Aprovar para confirmar a reserva."
                ),
                payload={
                    "acao": ACAO_RESERVAR,
                    "detalhes": {"area": area, "data": data, "taxa": taxa},
                },
            )
            return {
                "ok": False,
                "pendente": True,
                "mensagem": (
                    "Reserva aguardando confirmação do morador. Nada foi gravado"
                    " ainda."
                ),
            }
        if not confirmacao.confirmed:
            return {
                "ok": False,
                "mensagem": (
                    "O morador não confirmou a reserva. Nada foi gravado."
                ),
            }

    resultado = dominio.criar_reserva(apartamento, area, data)
    return {
        "ok": resultado.ok,
        "pendente": False,
        "mensagem": resultado.mensagem,
        "codigo": resultado.codigo,
        **resultado.dados,
    }


def cancelar_reserva(
    area: str, data: str, tool_context: ToolContext
) -> dict[str, Any]:
    """Cancela uma reserva do apartamento da sessão em uma área e data.

    Não pede confirmação: cancelar a própria reserva é permitido sem confirmação
    (regra 4). Só encontra reservas do apartamento da sessão.
    """
    apartamento = apartamento_da_sessao(tool_context)
    resultado = dominio.cancelar_reserva(apartamento, area, data)
    return {
        "ok": resultado.ok,
        "mensagem": resultado.mensagem,
        "codigo": resultado.codigo,
    }


def listar_minhas_reservas(tool_context: ToolContext) -> dict[str, Any]:
    """Lista as reservas ativas do apartamento da sessão."""
    apartamento = apartamento_da_sessao(tool_context)
    reservas = dominio.reservas_do_apartamento(apartamento)
    return {"apartamento": apartamento, "reservas": reservas}
