"""Run the game master: ``python -m game_master``."""

from __future__ import annotations

import uvicorn

from game_master.api import create_app
from game_master.settings import load


def main() -> None:
    settings = load()
    uvicorn.run(
        create_app(settings),
        host=settings.server.host,
        port=settings.server.port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
