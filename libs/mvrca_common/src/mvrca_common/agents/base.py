"""Base class of all agents.

An agent reacts to ACL messages addressed to it (or broadcast) and to a
periodic tick with the current simulated time. It sends messages by
publishing them on the ``mas.acl`` stream. The same agent object runs live
(``run_live``) or inside a deterministic episode harness that delivers
messages and ticks itself.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Coroutine
from typing import Any

from mvrca_common.bus import MessageBus
from mvrca_common.schemas import AclMessage, Performative, Protocol, Streams
from mvrca_common.schemas.acl import BROADCAST


class Agent(ABC):
    def __init__(self, name: str, bus: MessageBus) -> None:
        self.name = name
        self.bus = bus
        self.now = 0.0
        self.log = logging.getLogger(f"mvrca.agent.{name}")
        # Slow, non-decisive work (LLM texts) runs in the background when live,
        # inline in the deterministic harness.
        self.background = False
        self._tasks: set[asyncio.Task[None]] = set()
        self.scenario: str | None = None
        self.modes: dict[str, Any] = {}
        self.seed: int | None = None  # the run's seed (netsim /v1/state), set before on_scenario

    async def defer(self, coro: Coroutine[Any, Any, None]) -> None:
        if not self.background:
            await coro
            return
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.log.error("background task failed", exc_info=task.exception())

    def accepts(self, msg: AclMessage) -> bool:
        return msg.sender != self.name and msg.receiver in (self.name, BROADCAST)

    async def send(self, msg: AclMessage) -> AclMessage:
        msg.sim_time = self.now
        await self.bus.publish(Streams.MAS_ACL, msg)
        self.log.info(
            "%s -> %s %s %s",
            msg.sender,
            msg.receiver,
            msg.performative.value,
            msg.text or msg.content.get("type", ""),
        )
        return msg

    def message(
        self,
        protocol: Protocol,
        performative: Performative,
        receiver: str,
        content: dict[str, Any],
        text: str | None = None,
        **kwargs: Any,
    ) -> AclMessage:
        return AclMessage(
            protocol=protocol,
            performative=performative,
            sender=self.name,
            receiver=receiver,
            content=content,
            text=text,
            **kwargs,
        )

    async def start(self) -> None:  # noqa: B027 - optional hook
        """Called once before the first tick."""

    @abstractmethod
    async def on_message(self, msg: AclMessage) -> None:
        """Handle one message addressed to this agent."""

    async def on_scenario(self, scenario: str | None, modes: dict[str, Any]) -> None:
        """A scenario started: agent types, norms in force, remediation mode."""
        self.scenario = scenario
        self.modes = dict(modes)

    def mode_for(self, key: str, domain: str | None = None, default: Any = None) -> Any:
        """Look up a mode; ``agents`` may be a string or {domain: type, default: type}."""
        value = self.modes.get(key, default)
        if isinstance(value, dict) and domain is not None:
            return value.get(domain, value.get("default", default))
        return value

    @property
    def norms(self) -> set[str]:
        return set(self.modes.get("norms") or [])

    @property
    def coordinated(self) -> bool:
        return self.modes.get("remediation") == "coordinated"

    async def on_tick(self, now: float) -> None:
        """Periodic perception/deliberation; ``now`` is the simulated time."""
        self.now = now
