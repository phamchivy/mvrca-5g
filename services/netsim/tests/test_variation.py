"""Seeded variation (ADR-0012): fault severity, action outcomes, measurement
noise."""

import asyncio

import pytest
from netsim.runtime import Runtime
from netsim.settings import NetsimSettings
from netsim.variation import Variation

from mvrca_common.schemas import EvidenceKind


@pytest.fixture
def rt(settings: NetsimSettings) -> Runtime:
    settings.ue.population = 30_000
    return Runtime(settings)


def ticks(rt: Runtime, n: int) -> None:
    async def go() -> None:
        for _ in range(n):
            await rt.tick()

    asyncio.run(go())


def start(rt: Runtime, seed: int, variation: bool = True) -> None:
    modes = {"variation": True} if variation else {}
    asyncio.run(rt.start_scenario("S2a", seed=seed, modes=modes))


def test_values_configs_and_noise_are_seeded() -> None:
    a, b = Variation(7, noise_cv=0.2), Variation(7, noise_cv=0.2)
    assert a.value([0.2, 0.4]) == b.value([0.2, 0.4])
    assert 0.2 <= a.value([0.2, 0.4]) <= 0.4
    assert isinstance(a.value([180, 300]), int) and a.value(0.75) == 0.75
    cfg = a.config(
        {"restart": {"duration_s": 60}, "context_loss": {"AMF": {"fraction": 0.5}}},
        {"restart.duration_s": [40, 90], "context_loss.AMF.probability": 0.75},
    )
    assert 40 <= cfg["restart"]["duration_s"] <= 90
    assert cfg["context_loss"]["AMF"] == {"fraction": 0.5, "probability": 0.75}
    assert a.params({"x": 1.0, "y": 2.0}, {"x": [5, 6], "y": [7, 8]}, keep={"y"})["y"] == 2.0
    data = {
        "t": 10.0,
        "version": "1.4.0",
        "buckets": [{"t": 5, "cpu": 0.99, "served_per_s": 100.0}],
    }
    noisy = a.noisy(data)
    assert noisy["t"] == 10.0 and noisy["buckets"][0]["t"] == 5
    assert 0.0 <= noisy["buckets"][0]["cpu"] <= 1.0
    assert noisy["buckets"][0]["served_per_s"] != 100.0
    assert Variation(7).noisy(data) == data  # no noise configured


def test_fault_severity_varies_by_seed_only_under_variation(rt: Runtime) -> None:
    def f1_params(seed: int, variation: bool) -> dict[str, object]:
        start(rt, seed, variation)
        ticks(rt, 95)  # F1 at 90 s
        (f1,) = [f for f in rt.faults.instances if f.fault_id == "F1"]
        return f1.params

    fixed = f1_params(301, False)
    assert fixed["capacity_factor"] == 0.3 and fixed["ramp_s"] == 240
    a, b, again = f1_params(301, True), f1_params(302, True), f1_params(301, True)
    assert a == again and a != b
    assert 0.22 <= float(a["capacity_factor"]) <= 0.38 and 200 <= int(a["ramp_s"]) <= 280


def test_rollback_storm_is_uncertain_under_variation(rt: Runtime) -> None:
    outcomes = set()
    for seed in range(301, 311):
        start(rt, seed)
        ticks(rt, 120)
        record = rt.actions.execute("core", "rollback", ["amf"])
        outcomes.add(bool(record.induced_faults))
        if not record.induced_faults:
            assert any("UE contexts kept" in e for e in record.effects)
    assert outcomes == {True, False}
    start(rt, 301, variation=False)
    ticks(rt, 120)
    assert rt.actions.execute("core", "rollback", ["amf"]).induced_faults  # always without it


def test_measurement_noise_is_hashed_with_the_evidence(rt: Runtime) -> None:
    start(rt, 301)
    ticks(rt, 60)
    item = rt.tier2.probe("core", "amf", EvidenceKind.COUNTERS)
    stored = rt.ctx.store.get(item.evidence_id)
    assert stored is not None and stored.content_hash() == item.content_hash()
    start(rt, 301, variation=False)
    ticks(rt, 60)
    clean = rt.tier2.probe("core", "amf", EvidenceKind.COUNTERS)
    assert clean.data["buckets"][0]["t"] == item.data["buckets"][0]["t"]
    assert clean.data["buckets"][0]["served_per_s"] != item.data["buckets"][0]["served_per_s"]
