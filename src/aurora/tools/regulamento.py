"""Tool de consulta ao regulamento.

Devolve apenas os artigos que respondem à pergunta, nunca o documento inteiro.
É isso que mantém o regulamento fora do histórico da sessão: o que entra nos
eventos é o recorte relevante, e não os 14 capítulos (Garantia 4).
"""

from __future__ import annotations

from typing import Any

from .. import regulamento


def consultar_regulamento(pergunta: str) -> dict[str, Any]:
    """Consulta o regulamento interno do condomínio sobre um assunto.

    Use sempre que o morador tiver dúvida sobre regras. Passe o assunto da
    pergunta (ex.: "horário da piscina aos domingos"). A resposta traz os artigos
    que tratam do assunto; se nenhum capítulo cobrir o tema, diga isso ao morador.
    """
    return regulamento.consultar(pergunta)
