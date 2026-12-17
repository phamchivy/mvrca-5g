"""Run the norm monitor live: ``python -m norm_monitor``."""

from __future__ import annotations

import asyncio

from mvrca_common.agents import NetsimClient, run_live
from mvrca_common.bus import create_bus
from mvrca_common.telemetry import setup_logging
from norm_monitor.monitor import NormMonitor
from norm_monitor.settings import load


async def _main() -> None:
    settings = load()
    setup_logging(settings.name, settings.log_level)
    bus = create_bus(settings.bus)
    await bus.connect()
    netsim = NetsimClient(settings.netsim_url, actor=settings.name)
    monitor = NormMonitor(settings, bus, netsim)
    try:
        await run_live(monitor, bus, netsim.state, settings.poll_s)
    finally:
        await netsim.close()
        await bus.close()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
