"""Message bus interface.

Messages are JSON objects. Pydantic models are serialised with
``model_dump(mode="json")``. Each published message gets an id that is
monotonic within a stream, so subscribers can resume and the dashboard can
replay a session.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

Payload = BaseModel | dict[str, Any]


@dataclass(frozen=True)
class BusMessage:
    stream: str
    id: str
    data: dict[str, Any]


def to_dict(payload: Payload) -> dict[str, Any]:
    if isinstance(payload, BaseModel):
        return payload.model_dump(mode="json")
    return dict(payload)


class MessageBus(ABC):
    """Publish/subscribe over named, append-only streams."""

    async def connect(self) -> None:  # noqa: B027 - optional hook
        """Open connections (no-op for the in-process backend)."""

    async def close(self) -> None:  # noqa: B027 - optional hook
        """Release resources."""

    @abstractmethod
    async def publish(self, stream: str, payload: Payload) -> str:
        """Append a message to ``stream`` and return its id."""

    @abstractmethod
    def subscribe(
        self, stream: str, *, from_start: bool = False, block_ms: int = 1000
    ) -> AsyncIterator[BusMessage]:
        """Yield new messages of ``stream`` (all retained ones if ``from_start``)."""

    @abstractmethod
    async def read_range(
        self, stream: str, start: str = "-", end: str = "+", count: int | None = None
    ) -> list[BusMessage]:
        """Return retained messages between two ids (inclusive), for replay."""

    async def __aenter__(self) -> MessageBus:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()
