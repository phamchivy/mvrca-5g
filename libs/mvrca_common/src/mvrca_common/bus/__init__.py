"""Message bus: one interface, two backends (in-process and Redis Streams)."""

from mvrca_common.bus.base import BusMessage, MessageBus
from mvrca_common.bus.factory import BusSettings, create_bus
from mvrca_common.bus.memory import InMemoryBus
from mvrca_common.bus.redis_streams import RedisStreamsBus

__all__ = [
    "BusMessage",
    "BusSettings",
    "InMemoryBus",
    "MessageBus",
    "RedisStreamsBus",
    "create_bus",
]
