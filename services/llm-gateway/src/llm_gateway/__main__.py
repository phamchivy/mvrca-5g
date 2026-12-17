"""Run the LLM gateway: ``python -m llm_gateway``."""

from __future__ import annotations

import uvicorn

from llm_gateway.api import create_app
from llm_gateway.settings import load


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
