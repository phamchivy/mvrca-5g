import math

import pytest

from mvrca_common.diagnosis import (
    TIER2_FEATURES,
    Belief,
    LikelihoodModel,
    Question,
    entropy,
    extract,
    question_cost,
    tier1_features,
)
from mvrca_common.schemas import (
    EvidenceKind,
    KpiSnapshot,
    LinkMetrics,
    NetworkKpis,
    NfMetrics,
    ProbeSpec,
)

MODEL = LikelihoodModel(
    hypotheses=["F1", "F2", "F3"],
    features={
        "a": {"F1": 0.98, "F2": 0.02, "F3": 0.02},
        "b": {"F1": 0.5, "F2": 0.5, "F3": 0.5},
        "c": {"F1": 0.98, "F2": 0.98, "F3": 0.02},
    },
)


def test_entropy() -> None:
    assert entropy([0.5, 0.5]) == pytest.approx(1.0)
    assert entropy([1.0, 0.0]) == 0.0


def test_bayes_update_and_trust() -> None:
    b = Belief(MODEL)
    assert b.entropy == pytest.approx(math.log2(3))
    b.update("a", True)
    h, p = b.top()
    assert h == "F1" and p > 0.95
    weak = Belief(MODEL)
    weak.update("a", True, trust=0.5)
    assert weak.p["F1"] < p
    ignored = Belief(MODEL)
    ignored.update("a", True, trust=0.0)
    assert ignored.p["F1"] == pytest.approx(1 / 3)
    b.update("unknown-feature", True)  # ignored
    assert len(b.observed) == 1


def test_value_of_information() -> None:
    b = Belief(MODEL)
    assert b.voi("b") == pytest.approx(0.0, abs=1e-9)  # uninformative
    assert b.voi("a") > 0.5
    assert b.voi("a", trust=0.3) < b.voi("a")
    b.update("a", True)
    assert b.voi("c") < 0.1  # F1 already explains it


def test_likelihood_roundtrip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "lk.json"
    MODEL.save(path)
    assert LikelihoodModel.load(path) == MODEL


def _snap(t: float, amf_cpu: float, amf_drop: float, version: str = "1.3.2") -> KpiSnapshot:
    def nf(name: str, cpu: float = 0.3, drop: float = 0.0, lat: float = 20.0) -> NfMetrics:
        return NfMetrics(
            nf=name,
            nf_type=name.upper(),
            domain="core",
            vendor="v",
            replicas=2,
            capacity=1000,
            offered=100,
            served=100,
            dropped=0,
            drop_ratio=drop,
            cpu_utilization=cpu,
            latency_ms=lat,
            version=version if name == "amf" else "1",
        )

    nfs = {n: nf(n) for n in ("udm", "smf", "ausf", "pcf", "udr")}
    nfs["amf"] = nf("amf", amf_cpu, amf_drop)
    net = NetworkKpis(
        registration_attempts=50,
        registration_success=40,
        registration_success_ratio=0.8,
        pdu_attempts=100,
        pdu_success=90,
        pdu_success_ratio=0.9,
        ue_registered=90,
        ue_registered_ratio=0.9,
        ue_deregistered=5,
        ue_retrying=3,
        ue_backoff=2,
        pdu_sessions_active=80,
        n3_throughput_mbps=10,
    )
    links = {"n2-gnb-1": LinkMetrics(link="n2-gnb-1", interface="N2", gnb="gnb-1", messages=1)}
    return KpiSnapshot(sim_time=t, tick=int(t), network=net, nfs=nfs, links=links)


def test_tier1_features() -> None:
    window = [_snap(t, 0.99, 0.3, "1.4.0") for t in range(10)]
    f = tier1_features(window, {"amf": "1.3.2"})
    assert f["t1_amf_overloaded"] and f["t1_amf_version_changed"]
    assert not f["t1_amf_drops_low_cpu"] and not f["t1_ng_resets"]
    blocked = tier1_features([_snap(t, 0.4, 0.3) for t in range(10)])
    assert blocked["t1_amf_drops_low_cpu"] and not blocked["t1_amf_version_changed"]
    assert tier1_features([]) == {}


def test_tier2_extractors() -> None:
    assert extract("amf_heap_growth", {"heap_growth_mb_per_min": 480}, 0)
    assert extract("n2_loss", {"buckets": [{"loss_ratio": 0.0}, {"loss_ratio": 0.5}]}, 0)
    trace = {"spans": [{"processing_ms": 15, "waiting_on_ms": {"udm": 1500.0}}]}
    assert extract("amf_waits_dependency", trace, 0)
    assert not extract("amf_processing_slow", trace, 0)
    hist = {
        "history": [
            {"t": 0, "key": "route", "change": "initial"},
            {"t": 100, "key": "route", "change": "CR-1"},
        ]
    }
    assert extract("n2_route_changed", hist, 200)
    assert not extract("n2_route_changed", hist, 5000)
    assert extract("gnb_sctp_retx", {"lines": ["[t=1s] WARN  sctp: 12 retransmissions/s"]}, 0)
    with pytest.raises(KeyError):
        extract("nope", {}, 0)
    assert len(TIER2_FEATURES) >= 8


def test_question_cost() -> None:
    q = Question(
        id="q", domain="core", element="amf", kind=EvidenceKind.DEBUG_LOG, feature="x", text="?"
    )
    probes = {
        "debug-log": ProbeSpec.model_validate(
            {
                "kind": "debug-log",
                "title": "t",
                "applies_to": ["nf"],
                "cost": {"capacity_factor": 0.85, "duration_s": 120},
            }
        )
    }
    assert question_cost(q, probes) == pytest.approx(0.05 + 0.15 * 2)
    assert question_cost(q, {}) == pytest.approx(0.05)
