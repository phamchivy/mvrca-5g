"""Run one domain agent live: ``AGENT_DOMAIN=core python -m agent_domain``."""

from __future__ import annotations

import asyncio

from agent_domain.agent import DomainAgent
from agent_domain.settings import load
from mvrca_common.agents import NetsimClient, run_live
from mvrca_common.bus import create_bus
from mvrca_common.llm import LlmClient
from mvrca_common.telemetry import setup_logging


async def _main() -> None:
    settings = load()
    setup_logging(settings.agent_name, settings.log_level)
    bus = create_bus(settings.bus)
    await bus.connect()
    netsim = NetsimClient(
        settings.netsim_url, token=settings.domain_token, actor=settings.agent_name
    )
    llm = LlmClient(settings.llm.url, settings.llm.timeout_s, settings.llm.model)
    agent = DomainAgent(settings, bus, netsim, llm)

    try:
        await run_live(agent, bus, netsim.state, settings.poll_s)
    finally:
        await netsim.close()
        await bus.close()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
