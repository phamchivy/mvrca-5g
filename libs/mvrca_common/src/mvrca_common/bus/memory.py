"""In-process bus for development and tests: all agents in one event loop."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from mvrca_common.bus.base import BusMessage, MessageBus, Payload, to_dict


def _id_key(msg_id: str) -> tuple[int, int]:
    ms, seq = msg_id.split("-")
    return int(ms), int(seq)


class InMemoryBus(MessageBus):
    def __init__(self, maxlen: int | None = 100_000) -> None:
        self._streams: dict[str, list[BusMessage]] = {}
        self._cond = asyncio.Condition()
        self._seq = 0
        self._maxlen = maxlen
        self._offset: dict[str, int] = {}  # number of trimmed messages per stream

    async def publish(self, stream: str, payload: Payload) -> str:
        data: dict[str, Any] = to_dict(payload)
        async with self._cond:
            self._seq += 1
            msg = BusMessage(stream=stream, id=f"{self._seq}-0", data=data)
            log = self._streams.setdefault(stream, [])
            log.append(msg)
            if self._maxlen is not None and len(log) > self._maxlen:
                drop = len(log) - self._maxlen
                del log[:drop]
                self._offset[stream] = self._offset.get(stream, 0) + drop
            self._cond.notify_all()
        return msg.id

    async def subscribe(
        self, stream: str, *, from_start: bool = False, block_ms: int = 1000
    ) -> AsyncIterator[BusMessage]:
        async with self._cond:
            log = self._streams.setdefault(stream, [])
            cursor = self._offset.get(stream, 0) + (0 if from_start else len(log))
        while True:
            async with self._cond:
                while True:
                    log = self._streams[stream]
                    base = self._offset.get(stream, 0)
                    idx = max(cursor - base, 0)
                    if idx < len(log):
                        batch = log[idx:]
                        cursor = base + len(log)
                        break
                    await self._cond.wait()
            for msg in batch:
                yield msg

    async def read_range(
        self, stream: str, start: str = "-", end: str = "+", count: int | None = None
    ) -> list[BusMessage]:
        log = self._streams.get(stream, [])
        lo = (0, 0) if start == "-" else _id_key(start)
        hi = (2**63, 0) if end == "+" else _id_key(end)
        out = [m for m in log if lo <= _id_key(m.id) <= hi]
        return out[:count] if count is not None else out
