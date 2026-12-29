"""Sobe a API com uvicorn.

Uso:
    uv run python -m aurora.servidor
"""

from __future__ import annotations

import uvicorn

from . import config


def main() -> None:
    print(f"Assistente do Residencial Aurora em http://{config.HOST}:{config.PORT}")
    uvicorn.run(
        "aurora.api:app",
        host=config.HOST,
        port=config.PORT,
        log_level="info",
    )


if __name__ == "__main__":
    main()
