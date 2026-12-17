"""Live recorder: every bus message, split into sessions (one per scenario
start), kept in memory for the dashboard and written to a recording file.

Each stream is followed by its own subscriber, so messages of different
streams may arrive out of order. They are buffered for ``order_window_s``
and released sorted by bus id (Redis: time-seq; in-memory: a global
sequence), which restores the publish order."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mvrca_common.agents import NetsimClient
from mvrca_common.bus import MessageBus
from mvrca_common.recording import (
    STREAMS,
    RecordedEvent,
    RecordingHeader,
    RecordingWriter,
    event_time,
)

log = logging.getLogger("game_master.recorder")


@dataclass
class Session:
    session_id: str
    header: RecordingHeader
    events: list[RecordedEvent] = field(default_factory=list)
    file: str | None = None
    dropped: int = 0  # events removed from memory (max_events)

    def info(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "title": self.header.title,
            "scenario": self.header.scenario,
            "seed": self.header.seed,
            "modes": self.header.modes,
            "file": self.file,
            "events": self.dropped + len(self.events),
        }


def _title(scenario: str | None, modes: dict[str, Any]) -> str:
    agents = modes.get("agents", "cooperative")
    if isinstance(agents, dict):
        agents = ", ".join(f"{k} {v}" for k, v in agents.items() if k != "default")
    norms = "+".join(modes.get("norms") or []) or "no norms"
    players = modes.get("players") or []
    played = f"; played: {', '.join(players)}" if players else ""
    remediation = modes.get("remediation", "local-greedy")
    varied = "; variation" if modes.get("variation") else ""
    return f"{scenario}: {agents or 'cooperative'}; {norms}; {remediation}{played}{varied}"


class LiveRecorder:
    def __init__(
        self,
        bus: MessageBus,
        netsim: NetsimClient,
        directory: Path,
        max_events: int = 200_000,
        order_window_s: float = 0.25,
    ) -> None:
        self.bus = bus
        self.netsim = netsim
        self.directory = directory
        self.max_events = max_events
        self.session = Session("idle", RecordingHeader(title="no scenario", source="live"))
        self._writer: RecordingWriter | None = None
        self._seq = 0
        self._lock = asyncio.Lock()
        self._sessions = 0
        self.order_window_s = order_window_s
        self._buffer: list[tuple[tuple[int, ...], float, str, dict[str, Any]]] = []

    async def run(self) -> None:
        await asyncio.gather(*(self._follow(s) for s in STREAMS), self._release())

    async def _follow(self, stream: str) -> None:
        async for m in self.bus.subscribe(stream, from_start=False, block_ms=1000):
            key = tuple(int(x) for x in m.id.split("-"))
            self._buffer.append((key, time.monotonic(), stream, m.data))

    async def _release(self) -> None:
        while True:
            await asyncio.sleep(self.order_window_s / 2)
            await self.flush(time.monotonic() - self.order_window_s)

    async def flush(self, arrived_before: float | None = None) -> None:
        """Record buffered messages (all, or those that arrived before a time)."""
        if arrived_before is None:
            ready, self._buffer = self._buffer, []
        else:
            ready = [b for b in self._buffer if b[1] <= arrived_before]
            self._buffer = [b for b in self._buffer if b[1] > arrived_before]
        for _, _, stream, data in sorted(ready, key=lambda b: b[0]):
            try:
                await self.add(stream, data)
            except Exception:  # pragma: no cover - recording must never stop the bus
                log.exception("failed to record a %s message", stream)

    async def add(self, stream: str, data: dict[str, Any]) -> RecordedEvent:
        if stream == "sim.truth" and data.get("type") == "scenario-started":
            await self.new_session(data)
        async with self._lock:
            last = self.session.events[-1].t if self.session.events else 0.0
            self._seq += 1
            event = RecordedEvent(seq=self._seq, t=event_time(data, last), stream=stream, data=data)
            self.session.events.append(event)
            if len(self.session.events) > self.max_events:
                drop = len(self.session.events) - self.max_events
                del self.session.events[:drop]
                self.session.dropped += drop
            if self._writer is not None:
                self._writer.write(event)
            return event

    async def new_session(self, started: dict[str, Any]) -> Session:
        payload = started.get("payload") or {}
        spec = payload.get("scenario") or {}
        try:
            state = await self.netsim.state()
            topology = (await self.netsim.topology()).model_dump(mode="json")
        except Exception:  # pragma: no cover - netsim briefly unreachable
            state, topology = {}, {}
        modes = state.get("modes") or spec.get("modes") or {}
        scenario = spec.get("scenario_id") or state.get("scenario")
        header = RecordingHeader(
            title=_title(scenario, modes),
            scenario=scenario,
            seed=payload.get("seed"),
            modes=modes,
            source="live",
            topology=topology,
        )
        async with self._lock:
            self.close()
            self._sessions += 1
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = f"{stamp}-{scenario}-live.jsonl"
            self.session = Session(f"{stamp}-{self._sessions}", header, file=name)
            self._seq = 0
            try:
                self._writer = RecordingWriter(self.directory / name, header)
            except OSError:
                log.exception("cannot write %s; recording in memory only", name)
                self._writer = None
                self.session.file = None
        log.info("session %s: %s", self.session.session_id, header.title)
        return self.session

    def since(self, seq: int, limit: int = 2000) -> list[RecordedEvent]:
        events = self.session.events
        if not events or seq >= events[-1].seq:
            return []
        # seq is dense within a session: index directly when possible
        start = max(seq - (events[0].seq - 1), 0)
        return events[start : start + limit]

    def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            self._writer = None


def list_recordings(directory: Path) -> list[dict[str, Any]]:
    from mvrca_common.recording import read_header

    out = []
    for path in sorted(directory.glob("*.jsonl"), reverse=True):
        try:
            header = read_header(path)
        except ValueError:
            continue
        out.append(
            {
                "name": path.name,
                "title": header.title,
                "scenario": header.scenario,
                "seed": header.seed,
                "source": header.source,
                "created": header.created,
                "size": path.stat().st_size,
                "summary": header.summary,
            }
        )
    return out
