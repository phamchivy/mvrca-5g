"""Redis Streams backend: each agent is a separate process or container.

Messages are stored as a single field ``data`` holding JSON. Streams are
trimmed approximately to ``maxlen`` entries (Redis must use
``maxmemory-policy noeviction``, see deploy/redis/redis.conf).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import redis.asyncio as redis

from mvrca_common.bus.base import BusMessage, MessageBus, Payload, to_dict


def _decode(stream: str, entry_id: Any, fields: dict[Any, Any]) -> BusMessage:
    raw = fields.get(b"data", fields.get("data"))
    if isinstance(raw, bytes):
        raw = raw.decode()
    ident = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
    return BusMessage(stream=stream, id=ident, data=json.loads(raw or "{}"))


class RedisStreamsBus(MessageBus):
    def __init__(self, url: str = "redis://localhost:6379/0", maxlen: int | None = 100_000) -> None:
        self._url = url
        self._maxlen = maxlen
        self._client: redis.Redis | None = None

    @classmethod
    def from_client(cls, client: redis.Redis, maxlen: int | None = 100_000) -> RedisStreamsBus:
        """Use an existing client (e.g. fakeredis in tests)."""
        bus = cls(maxlen=maxlen)
        bus._client = client
        return bus

    @property
    def client(self) -> redis.Redis:
        if self._client is None:
            raise RuntimeError("RedisStreamsBus is not connected; call connect() first")
        return self._client

    async def connect(self) -> None:
        if self._client is None:
            self._client = redis.from_url(self._url)
            await self._client.ping()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def publish(self, stream: str, payload: Payload) -> str:
        data = json.dumps(to_dict(payload), separators=(",", ":"))
        kwargs: dict[str, Any] = {}
        if self._maxlen is not None:
            kwargs = {"maxlen": self._maxlen, "approximate": True}
        entry_id = await self.client.xadd(stream, {"data": data}, **kwargs)
        return entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)

    async def subscribe(
        self, stream: str, *, from_start: bool = False, block_ms: int = 1000
    ) -> AsyncIterator[BusMessage]:
        last_id = "0-0" if from_start else "$"
        if last_id == "$":
            # Resolve "$" once so that messages published between reads are not lost.
            info = (
                await self.client.xinfo_stream(stream) if await self.client.exists(stream) else None
            )
            last_id = info["last-generated-id"] if info else "0-0"
            if isinstance(last_id, bytes):
                last_id = last_id.decode()
        while True:
            response: Any = await self.client.xread({stream: last_id}, block=block_ms, count=100)
            for _name, entries in response or []:
                for entry_id, fields in entries:
                    msg = _decode(stream, entry_id, fields)
                    last_id = msg.id
                    yield msg

    async def read_range(
        self, stream: str, start: str = "-", end: str = "+", count: int | None = None
    ) -> list[BusMessage]:
        entries: Any = await self.client.xrange(stream, min=start, max=end, count=count)
        return [_decode(stream, eid, fields) for eid, fields in entries or []]
