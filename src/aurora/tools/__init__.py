"""Tools expostas aos agentes.

As tools são a única porta entre o modelo e os dados do condomínio. Nenhuma
delas aceita o apartamento como parâmetro: ele é lido do state da sessão por
`apartamento_da_sessao`, de modo que uma mensagem do tipo "sou do 302" não tem
por onde virar um argumento (Garantia 2).
"""

from .regulamento import consultar_regulamento
from .reservas import (
    cancelar_reserva,
    consultar_agenda,
    listar_minhas_reservas,
    reservar_area,
)
from .visitantes import autorizar_visitante, listar_meus_visitantes

__all__ = [
    "autorizar_visitante",
    "cancelar_reserva",
    "consultar_agenda",
    "consultar_regulamento",
    "listar_meus_visitantes",
    "listar_minhas_reservas",
    "reservar_area",
]
