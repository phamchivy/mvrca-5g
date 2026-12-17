"""Run the coordinator live: ``python -m agent_coordinator``."""

from __future__ import annotations

import asyncio

from agent_coordinator.factory import build_coordinator
from agent_coordinator.settings import load
from mvrca_common.agents import NetsimClient, run_live
from mvrca_common.bus import create_bus
from mvrca_common.llm import LlmClient
from mvrca_common.telemetry import setup_logging


async def _main() -> None:
    settings = load()
    setup_logging(settings.name, settings.log_level)
    bus = create_bus(settings.bus)
    await bus.connect()
    netsim = NetsimClient(settings.netsim_url, actor=settings.name)
    llm = LlmClient(settings.llm.url, settings.llm.timeout_s, settings.llm.model)
    coordinator = build_coordinator(settings, bus, netsim, llm)

    try:
        await run_live(coordinator, bus, netsim.state, settings.poll_s)
    finally:
        await netsim.close()
        await bus.close()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
