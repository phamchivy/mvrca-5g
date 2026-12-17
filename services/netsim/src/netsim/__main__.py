"""Run the netsim API server: ``python -m netsim``."""

from __future__ import annotations

import uvicorn

from netsim.api import create_app
from netsim.settings import load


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
