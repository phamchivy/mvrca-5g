"""Live runner: one agent, messages from the bus, ticks from the netsim clock."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from mvrca_common.agents.base import Agent
from mvrca_common.bus import MessageBus
from mvrca_common.schemas import AclMessage, Streams

log = logging.getLogger("mvrca.agent.runner")


async def run_live(
    agent: Agent,
    bus: MessageBus,
    state: Callable[[], Awaitable[dict[str, Any]]],
    poll_s: float = 1.0,
) -> None:
    """Run until cancelled. ``state`` returns netsim's /v1/state (simulated
    time, current scenario and its agent modes)."""
    agent.background = True
    await agent.start()

    async def consume() -> None:
        async for m in bus.subscribe(Streams.MAS_ACL, from_start=False, block_ms=1000):
            try:
                msg = AclMessage.model_validate(m.data)
            except ValueError:
                log.warning("ignoring malformed message %s", m.id)
                continue
            if agent.accepts(msg):
                try:
                    await agent.on_message(msg)
                except Exception:
                    log.exception("%s failed on message %s", agent.name, msg.msg_id)

    async def ticker() -> None:
        current: tuple[Any, Any] | None = None
        last_t = -1.0
        while True:
            try:
                st = await state()
                now = float(st["sim_time"])
                scenario = (st.get("scenario"), st.get("modes") or {})
                # a new scenario, or the same one started again (time went back)
                if scenario != current or now < last_t - 1.0:
                    current = scenario
                    agent.seed = st.get("seed")
                    await agent.on_scenario(scenario[0], scenario[1])
                last_t = now
                await agent.on_tick(now)
            except Exception:
                log.exception("%s tick failed", agent.name)
            await asyncio.sleep(poll_s)

    await asyncio.gather(consume(), ticker())
