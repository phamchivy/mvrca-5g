"""Run the dashboard: ``python -m dashboard``."""

from __future__ import annotations

from nicegui import ui

from dashboard.app import build
from dashboard.settings import load
from mvrca_common.telemetry import setup_logging


def main() -> None:
    settings = load()
    setup_logging("dashboard", settings.log_level)
    build(settings)
    ui.run(
        host=settings.host,
        port=settings.port,
        title=settings.title,
        reload=False,
        show=False,
        favicon="📡",
        uvicorn_logging_level=settings.log_level.lower(),
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
