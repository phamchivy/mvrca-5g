import asyncio

import fakeredis
import pytest

from mvrca_common.bus import (
    BusMessage,
    BusSettings,
    InMemoryBus,
    MessageBus,
    RedisStreamsBus,
    create_bus,
)
from mvrca_common.schemas import AclMessage, Performative, Protocol


@pytest.fixture(params=["memory", "redis"])
async def bus(request: pytest.FixtureRequest) -> MessageBus:
    if request.param == "memory":
        return InMemoryBus()
    client = fakeredis.FakeAsyncRedis()
    return RedisStreamsBus.from_client(client)


async def _collect(bus: MessageBus, stream: str, n: int, from_start: bool) -> list[BusMessage]:
    out: list[BusMessage] = []
    async for msg in bus.subscribe(stream, from_start=from_start, block_ms=50):
        out.append(msg)
        if len(out) == n:
            break
    return out


async def test_publish_and_subscribe_in_order(bus: MessageBus) -> None:
    task = asyncio.create_task(_collect(bus, "s", 3, from_start=False))
    await asyncio.sleep(0.05)
    for i in range(3):
        await bus.publish("s", {"i": i})
    got = await asyncio.wait_for(task, timeout=2)
    assert [m.data["i"] for m in got] == [0, 1, 2]


async def test_from_start_and_read_range(bus: MessageBus) -> None:
    ids = [await bus.publish("s", {"i": i}) for i in range(5)]
    got = await asyncio.wait_for(_collect(bus, "s", 5, from_start=True), timeout=2)
    assert [m.id for m in got] == ids
    window = await bus.read_range("s", ids[1], ids[3])
    assert [m.data["i"] for m in window] == [1, 2, 3]


async def test_two_subscribers_receive_everything(bus: MessageBus) -> None:
    t1 = asyncio.create_task(_collect(bus, "s", 2, from_start=False))
    t2 = asyncio.create_task(_collect(bus, "s", 2, from_start=False))
    await asyncio.sleep(0.05)
    await bus.publish("s", {"x": 1})
    await bus.publish("s", {"x": 2})
    r1, r2 = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2)
    assert [m.data for m in r1] == [m.data for m in r2] == [{"x": 1}, {"x": 2}]


async def test_pydantic_models_round_trip(bus: MessageBus) -> None:
    msg = AclMessage(
        protocol=Protocol.P1_DIAGNOSIS,
        performative=Performative.QUERY_REF,
        sender="coordinator",
        receiver="core",
    )
    await bus.publish("mas.acl", msg)
    [got] = await bus.read_range("mas.acl")
    assert AclMessage.model_validate(got.data) == msg


def test_factory_selects_backend() -> None:
    assert isinstance(create_bus(BusSettings(backend="memory")), InMemoryBus)
    assert isinstance(create_bus(BusSettings(backend="redis")), RedisStreamsBus)


async def test_memory_bus_trims() -> None:
    bus = InMemoryBus(maxlen=3)
    for i in range(5):
        await bus.publish("s", {"i": i})
    assert [m.data["i"] for m in await bus.read_range("s")] == [2, 3, 4]
