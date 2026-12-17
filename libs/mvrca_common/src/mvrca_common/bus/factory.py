"""Create the configured bus backend."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from mvrca_common.bus.base import MessageBus
from mvrca_common.bus.memory import InMemoryBus
from mvrca_common.bus.redis_streams import RedisStreamsBus


class BusSettings(BaseModel):
    backend: Literal["memory", "redis"] = "memory"
    redis_url: str = "redis://localhost:6379/0"
    maxlen: int | None = 100_000


def create_bus(settings: BusSettings) -> MessageBus:
    if settings.backend == "redis":
        return RedisStreamsBus(url=settings.redis_url, maxlen=settings.maxlen)
    return InMemoryBus(maxlen=settings.maxlen)
