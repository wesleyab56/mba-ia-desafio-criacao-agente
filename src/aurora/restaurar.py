"""Restaura o condomínio ao estado inicial de `dados/`.

Volta reservas e visitantes ao conteúdo de `dados/reservas.json` e
`dados/visitantes.json`, e descarta as confirmações registradas — elas apontam
para ações pendentes sobre um estado que deixou de existir.

As **sessões não são apagadas**: elas vivem em `var/sessoes.db`, separado do
banco do condomínio. Restaurar dados e apagar conversas são operações
independentes (o enunciado deixa essa escolha em aberto).

Uso:
    uv run python -m aurora.restaurar
"""

from __future__ import annotations

from . import armazenamento


def main() -> None:
    armazenamento.carregar_estado_inicial(forcar=True)

    con = armazenamento.conectar()
    try:
        con.execute("DELETE FROM confirmacoes")
    finally:
        con.close()

    reservas = armazenamento._ler_json(armazenamento.config.ARQUIVO_RESERVAS)
    visitantes = armazenamento._ler_json(armazenamento.config.ARQUIVO_VISITANTES)
    print(
        "Estado inicial restaurado:"
        f" {len(reservas)} reservas e {len(visitantes)} autorizações de visita."
    )
    print(f"Banco do condomínio: {armazenamento.config.BANCO_CONDOMINIO}")
    print("As sessões foram preservadas.")


if __name__ == "__main__":
    main()
