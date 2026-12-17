import pytest
from pydantic import ValidationError

from mvrca_common.schemas import (
    AclMessage,
    EvidenceItem,
    EvidenceKind,
    EvidenceTier,
    Performative,
    Protocol,
    TopologySpec,
)


def test_acl_reply_keeps_conversation() -> None:
    q = AclMessage(
        protocol=Protocol.P1_DIAGNOSIS,
        performative=Performative.QUERY_REF,
        sender="coordinator",
        receiver="core",
        content={"observation": "amf.processing_time"},
    )
    r = q.reply(Performative.INFORM, sender="core", content={"value": 12.0}, confidence=0.9)
    assert r.conv_id == q.conv_id
    assert r.in_reply_to == q.msg_id
    assert r.receiver == "coordinator"
    assert AclMessage.model_validate_json(r.model_dump_json()) == r


def test_acl_rejects_bad_confidence() -> None:
    with pytest.raises(ValidationError):
        AclMessage(
            protocol=Protocol.P1_DIAGNOSIS,
            performative=Performative.INFORM,
            sender="a",
            confidence=1.5,
        )


def test_evidence_hash_is_stable() -> None:
    e = EvidenceItem(
        evidence_id="ev1",
        domain="core",
        nf="amf",
        kind=EvidenceKind.TRACE,
        tier=EvidenceTier.TIER2,
        created_at=10.0,
        data={"b": 2, "a": 1},
    )
    same = e.model_copy(update={"data": {"a": 1, "b": 2}})
    assert e.content_hash() == same.content_hash()
    assert e.available


def test_topology_rejects_unknown_domain() -> None:
    with pytest.raises(ValidationError):
        TopologySpec.model_validate(
            {
                "name": "t",
                "domains": [{"name": "core", "vendor": "C"}],
                "nfs": [
                    {
                        "name": "amf",
                        "nf_type": "AMF",
                        "domain": "ran",
                        "replicas": 1,
                        "capacity_per_replica": 10,
                        "base_latency_ms": 1,
                        "timeout_ms": 100,
                    }
                ],
                "gnbs": [],
                "links": [],
            }
        )


def test_scenario_and_fault_specs() -> None:
    from mvrca_common.schemas import FaultCategory, FaultSpec, ScenarioSpec

    f = FaultSpec.model_validate(
        {
            "id": "F1",
            "name": "amf-bad-upgrade",
            "title": "AMF degraded after upgrade",
            "owner_domain": "core",
            "kind": "nf_degradation",
            "targets": ["amf"],
        }
    )
    assert f.category is FaultCategory.FAULT
    s = ScenarioSpec.model_validate(
        {"scenario_id": "S1", "title": "t", "events": [{"at_s": 60, "fault": "F1"}]}
    )
    assert s.events[0].fault == "F1"
    assert s.events[0].targets is None
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate({"scenario_id": "S", "title": "t", "events": [{"at_s": -1}]})
