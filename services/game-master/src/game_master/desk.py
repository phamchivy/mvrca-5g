"""Player desk: decision requests of agents played by people (ADR-0010).

A domain agent whose domain is in the scenario's ``modes.players`` sends
every decision as ``REQUEST decision-request`` (protocol ``game``) to the
game master. The desk keeps them until the player chooses (``decide``),
then answers ``INFORM decision``. In the episode harness a ``chooser``
decides at once (scripted player).

Agents of type ``llm`` (ADR-0014) announce each deliberation
(``deliberation-started``) and its result (``deliberation``, with the
model's reasoning); the desk keeps the open ones in ``thinking`` so that the
game master can pause the run while the model thinks, and records the
results in the history (``by: llm``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from mvrca_common.agents import Agent
from mvrca_common.bus import MessageBus
from mvrca_common.schemas import AclMessage, Performative, Protocol

Chooser = Callable[[dict[str, Any]], str | None]


class DecisionError(Exception):
    pass


class PlayerDesk(Agent):
    def __init__(
        self,
        name: str,
        bus: MessageBus,
        chooser: Chooser | None = None,
        on_change: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(name, bus)
        self.chooser = chooser
        self.on_change = on_change
        self.pending: dict[str, dict[str, Any]] = {}
        self.thinking: dict[str, dict[str, Any]] = {}  # LLM deliberations under way
        self.history: list[dict[str, Any]] = []
        self._requests: dict[str, AclMessage] = {}

    def accepts(self, msg: AclMessage) -> bool:
        return msg.protocol == Protocol.GAME and msg.receiver == self.name

    async def on_scenario(self, scenario: str | None, modes: dict[str, Any]) -> None:
        await super().on_scenario(scenario, modes)
        self.pending.clear()
        self.thinking.clear()
        self._requests.clear()
        self.history.clear()
        await self._changed()

    async def on_tick(self, now: float) -> None:
        if now < self.now - 1.0 and (self.pending or self._requests or self.thinking):  # reset
            self.pending.clear()
            self._requests.clear()
            self.thinking.clear()
            await self._changed()
        self.now = now

    async def _changed(self) -> None:
        if self.on_change is not None:
            await self.on_change()

    async def on_message(self, msg: AclMessage) -> None:
        kind = msg.content.get("type")
        if msg.performative == Performative.REQUEST and kind == "decision-request":
            decision_id = str(msg.content["decision_id"])
            self.pending[decision_id] = {**msg.content, "requested_at": msg.sim_time}
            self._requests[decision_id] = msg
            if self.chooser is not None:
                choice = self.chooser(msg.content) or str(msg.content.get("default"))
                await self.decide(decision_id, choice, by="script")
                return
            await self._changed()
        elif kind == "deliberation-started":
            self.thinking[str(msg.content.get("decision_id"))] = {
                **msg.content,
                "requested_at": msg.sim_time,
            }
            await self._changed()
        elif kind == "deliberation":
            started = self.thinking.pop(str(msg.content.get("decision_id")), {})
            self.history.append({**started, **msg.content, "by": "llm", "decided_at": self.now})
            await self._changed()
        elif kind == "decision-expired":
            decision_id = str(msg.content.get("decision_id"))
            entry = self.pending.pop(decision_id, None)
            self._requests.pop(decision_id, None)
            if entry is not None:
                self.history.append({**entry, "choice": msg.content.get("choice"), "by": "timeout"})
                await self._changed()

    async def decide(self, decision_id: str, choice: str, by: str = "player") -> dict[str, Any]:
        entry = self.pending.get(decision_id)
        request = self._requests.get(decision_id)
        if entry is None or request is None:
            raise DecisionError(f"no pending decision {decision_id}")
        options = [str(o["id"]) for o in entry.get("options", [])]
        if choice not in options:
            raise DecisionError(f"{choice!r} is not one of {options}")
        del self.pending[decision_id]
        del self._requests[decision_id]
        label = next((o["label"] for o in entry["options"] if o["id"] == choice), choice)
        await self.send(
            request.reply(
                Performative.INFORM,
                self.name,
                {"type": "decision", "decision_id": decision_id, "choice": choice, "by": by},
                text=f"{'Player' if by == 'player' else by.capitalize()} chose: {label}",
            )
        )
        record = {**entry, "choice": choice, "by": by, "decided_at": self.now}
        self.history.append(record)
        await self._changed()
        return record
