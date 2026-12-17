import asyncio
import contextlib
from typing import Any

from mvrca_common.agents import Agent, run_live
from mvrca_common.bus import InMemoryBus
from mvrca_common.schemas import AclMessage


class Recorder(Agent):
    def __init__(self, bus: InMemoryBus) -> None:
        super().__init__("probe", bus)
        self.scenarios: list[tuple[str | None, float]] = []
        self.ticks: list[float] = []

    async def on_scenario(self, scenario: str | None, modes: dict[str, Any]) -> None:
        await super().on_scenario(scenario, modes)
        self.scenarios.append((scenario, self.now))

    async def on_tick(self, now: float) -> None:
        self.now = now
        self.ticks.append(now)

    async def on_message(self, msg: AclMessage) -> None:
        pass


def test_run_live_signals_new_and_restarted_scenarios() -> None:
    states = iter(
        [
            {"sim_time": 10, "scenario": None},
            {"sim_time": 100, "scenario": "S4", "modes": {"norms": ["N1"]}},
            {"sim_time": 110, "scenario": "S4", "modes": {"norms": ["N1"]}},
            {"sim_time": 60, "scenario": "S4", "modes": {"norms": ["N1"]}},  # started again
            {"sim_time": 61, "scenario": "S4", "modes": {"norms": ["N1"]}},
        ]
    )
    last: dict[str, Any] = {}

    async def state() -> dict[str, Any]:
        nonlocal last
        last = next(states, last)
        return last

    async def go() -> Recorder:
        agent = Recorder(InMemoryBus())
        task = asyncio.create_task(run_live(agent, agent.bus, state, poll_s=0.01))
        await asyncio.sleep(0.2)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return agent

    agent = asyncio.run(go())
    assert [s for s, _ in agent.scenarios] == [None, "S4", "S4"]
    assert agent.ticks[:5] == [10, 100, 110, 60, 61]
    assert agent.background and agent.norms == {"N1"}
