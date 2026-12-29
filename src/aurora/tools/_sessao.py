"""Resolução do apartamento a partir da sessão.

Este arquivo é o coração da Garantia 2. Toda tool que toca reservas ou visitantes
obtém o apartamento por aqui, e por aqui o valor vem exclusivamente do state da
sessão — que é escrito uma única vez, na criação da sessão, pela API.

Nenhuma tool recebe `apartamento` como parâmetro. Não existe caminho pelo qual o
modelo, por mais que o morador insista, forneça um apartamento diferente: o texto
da mensagem nunca chega a esta função.
"""

from __future__ import annotations

from google.adk.tools.tool_context import ToolContext

CHAVE_APARTAMENTO = "apartamento"


def apartamento_da_sessao(tool_context: ToolContext) -> str:
    """Devolve o apartamento dono da sessão.

    Levanta erro se o state não tiver o apartamento: preferimos falhar alto a
    operar com um apartamento indefinido.
    """
    apartamento = tool_context.state.get(CHAVE_APARTAMENTO)
    if not apartamento:
        raise ValueError(
            "A sessão não tem apartamento definido; não é possível operar."
        )
    return str(apartamento)
