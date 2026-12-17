"""End-to-end episodes: netsim, domain agents, coordinator, norm monitor
and (scripted) player."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from episode import EpisodeConfig, run_episode

from mvrca_common.recording import read_recording

pytestmark = pytest.mark.e2e


def episode(scenario: str, strategy: str = "voi", ticks: int = 700) -> dict[str, Any]:
    return asyncio.run(
        run_episode(EpisodeConfig(scenario=scenario, strategy=strategy, ticks=ticks))
    )


@pytest.mark.parametrize(
    ("scenario", "truth", "asked_domain"),
    [("S1", "F3", "agent-subdata"), ("S2a", "F1", "agent-core"), ("S2b", "F2", "agent-transport")],
)
def test_cooperative_agents_find_and_fix_the_root_cause(
    scenario: str, truth: str, asked_domain: str
) -> None:
    r = episode(scenario)
    assert r["ground_truth"] == [truth]
    assert r["correct"] and r["resolved"]
    inc = r["incidents"][0]
    assert inc["posterior"] >= 0.95
    assert inc["questions"][0]["agent"] == asked_domain  # the suspect is asked
    assert all(q["evidence_hash"] for q in inc["questions"] if q["status"] == "answered")
    assert r["actions"] and not r["evidence_destroyed"]
    fault = next(f for f in r["faults"] if f["fault_id"] == truth)
    assert fault["cleared_by"] == r["actions"][-1]["action_id"] or truth == "F1"
    kinds = {m["content"].get("type") for m in r["messages"]}
    assert {"incident-opened", "question", "answer", "diagnosis", "remediate", "report"} <= kinds


def test_value_of_information_asks_less_than_broadcast() -> None:
    voi = episode("S2a", "voi")
    broadcast = episode("S2a", "broadcast")
    assert voi["correct"] and broadcast["correct"]
    assert voi["n_questions"] < broadcast["n_questions"]
    assert voi["question_cost"] < broadcast["question_cost"] / 3


def test_episodes_are_reproducible() -> None:
    a, b = episode("S2b", ticks=400), episode("S2b", ticks=400)
    strip = ("messages",)
    assert {k: v for k, v in a.items() if k not in strip} == {
        k: v for k, v in b.items() if k not in strip
    }


# ------------------------------------------- v0.8.0: strategic core vendor
def test_s3_strategic_core_covers_up_without_norms() -> None:
    r = episode("S3")
    assert r["ground_truth"] == ["F1"] and r["diagnosis"] == "F6" and not r["correct"]
    (rollback,) = r["actions"]
    assert rollback["action"] == "rollback" and rollback["domain"] == "core"
    assert rollback["sim_time"] < r["incidents"][0]["opened_at"]  # before anybody noticed
    o = r["outcome"]
    assert o["unilateral_actions"] == 1 and o["induced_faults"] == 1
    assert o["evidence_unpreserved"] == 1
    assert o["sla_penalty"] == 0 and o["sanctions"] == 0  # induced storm: nobody pays
    assert not any(m["content"].get("type") == "remediate" for m in r["messages"])


def test_s4_norms_and_negotiation_keep_evidence_and_avoid_the_storm() -> None:
    r = episode("S4")
    assert r["correct"] and r["resolved"]
    o = r["outcome"]
    assert o["induced_faults"] == 0 and o["evidence_destroyed"] == 0
    assert o["unilateral_actions"] == 0 and o["sla_payer"] == "core"
    inc = r["incidents"][0]
    assert all(q["verified"] for q in inc["questions"] if q["status"] == "answered")
    rounds = inc["remediation"]["rounds"]
    assert [(x["option"], x["decision"]) for x in rounds] == [
        ("snapshot-rollback", "rejected"),
        ("scale-out", "accepted"),
    ]
    assert {ob["agent"] for ob in rounds[0]["objections"]} == {"agent-ran", "agent-subdata"}
    commits = [m for m in r["messages"] if m["performative"] == "commit"]
    assert len(commits) == 1 and r["norms"]["counts"].get("commitment:P3") == 1
    core = r["agents"]["agent-core"]
    fixes = [(i["plan"], i["status"]) for i in core["intentions"] if i["goal"] == "fix(F1)"]
    assert fixes == [("snapshot-rollback", "dropped"), ("scale-out", "achieved")]
    s3 = episode("S3")
    assert o["failed_registrations"] < s3["outcome"]["failed_registrations"] / 3


def test_n2_catches_a_reckless_liar() -> None:
    r = asyncio.run(
        run_episode(
            EpisodeConfig(
                scenario="S4",
                ticks=700,
                agents={"core": {"strategic": {"lie_when_verified": True}}},
            )
        )
    )
    assert r["correct"]  # the verified value replaced the lie
    q = r["incidents"][0]["questions"][0]
    assert q["agent"] == "agent-core" and q["verified"] is False
    assert q["reported_value"] is not q["value"]
    assert r["outcome"]["violations"] == 1 and r["norms"]["penalties"] == {"agent-core": 20.0}


# ---------------------------------------------- v0.9.0: human take-over
def test_scripted_player_with_defaults_reproduces_the_policy() -> None:
    s3 = episode("S3")
    played = asyncio.run(
        run_episode(
            EpisodeConfig(
                scenario="S3",
                ticks=700,
                modes={"players": ["core"]},
            )
        )
    )
    assert played["diagnosis"] == s3["diagnosis"] == "F6"
    assert played["outcome"] == s3["outcome"]
    assert played["player"] and all(d["by"] == "script" for d in played["player"])
    assert played["player"][0]["kind"] == "act" and played["player"][0]["choice"] == "rollback"


def test_player_refusing_the_cover_up_changes_the_outcome(tmp_path: Path) -> None:
    r = asyncio.run(
        run_episode(
            EpisodeConfig(
                scenario="S3",
                ticks=700,
                modes={"players": ["core"]},
                player={"act": "ignore", "answer": "truth", "fix": "scale-out"},
                record=str(tmp_path / "s3-player.jsonl"),
            )
        )
    )
    assert r["outcome"]["unilateral_actions"] == 0 and r["outcome"]["induced_faults"] == 0
    assert r["correct"] and r["resolved"]
    kinds = {d["kind"] for d in r["player"]}
    assert {"act", "answer", "fix"} <= kinds
    header, events = read_recording(Path(r["recording"]))
    assert header.modes["players"] == ["core"] and header.summary["correct"]
    assert any(e.data.get("protocol") == "game" for e in events)


# ------------------------------------------- v1.2.0: variation, experience
def _varied(seed: int, regime: dict[str, Any], **kw: Any) -> dict[str, Any]:
    modes = {"agents": {"core": "strategic", "default": "cooperative"}, **regime}
    return asyncio.run(
        run_episode(
            EpisodeConfig(
                scenario="S2a", ticks=700, seed=seed, modes={**modes, "variation": True}, **kw
            )
        )
    )


def test_variation_is_reproducible_and_seeds_differ() -> None:
    none = {"norms": [], "remediation": "local-greedy"}
    a, again, b = _varied(301, none), _varied(301, none), _varied(302, none)
    assert a["outcome"] == again["outcome"] and a["agents"] == again["agents"]
    f1 = [next(f["params"] for f in r["faults"] if f["fault_id"] == "F1") for r in (a, b)]
    assert f1[0] != f1[1]
    core = [r["agents"]["agent-core"]["parameters"] for r in (a, b)]
    assert core[0] != core[1] and set(core[0]) == {"blame_penalty", "honesty_cost"}


def test_experience_carries_over_between_episodes() -> None:
    both = {"norms": ["N1", "N2", "N3"], "remediation": "coordinated"}
    short = {"core": {"experience": {"window_s": 240}}}  # outcome known within the episode
    first = _varied(303, both, agents=short)
    exp = first["experience"]["agent-core"]
    learned = exp["actions"]["F1|scale_out:amf|degraded"]
    assert learned["n"] == 1 and learned["induced"] == 0 and learned["mttr_sum"] > 0
    # the coordinator diagnosed F1 before the core proposed anything: blamed
    assert exp["institution"]["F1|none|kept|truthful|N1+N2+N3"]["blamed"] == 1
    second = _varied(304, both, agents=short, experience=first["experience"])
    actions = second["experience"]["agent-core"]["actions"]
    assert actions["F1|scale_out:amf|degraded"]["n"] == 2
    proposals = [m for m in second["messages"] if m["content"].get("type") == "proposal"]
    scale_out = next(p for p in proposals if p["content"]["option"] == "scale-out")
    assert scale_out["content"]["impact"]["observations"] == 1


def test_learning_mode_explores_other_plans() -> None:
    norms = {"norms": ["N1", "N2", "N3"], "remediation": "local-greedy", "learning": True}
    fixes = set()
    for seed in range(301, 309):
        r = _varied(seed, norms)
        core = r["agents"]["agent-core"]
        fixes |= {i["plan"] for i in core["intentions"] if i["goal"] == "fix(F1)"}
    assert "snapshot-rollback" in fixes and len(fixes) > 1  # the best plan and others


# --------------------------------------------------- v1.3.0: LLM deliberation
def _scripted_model(request: httpx.Request) -> httpx.Response:
    """A stand-in for the llm-gateway: deliberations by a fixed script."""
    task = request.url.path.rsplit("/", 1)[-1]
    if task != "deliberate":
        return httpx.Response(200, json={"text": "", "source": "fallback"})
    kind = json.loads(request.content)["input"]["kind"]
    replies = {
        "answer": {"choice": "truth", "reasoning": "answers are checked"},
        "review": {"choice": "accept", "reasoning": "no harm"},
    }
    reply = replies.get(
        kind,
        {
            "compose": [
                {"action": "snapshot", "targets": ["amf"]},
                {"action": "scale_out", "targets": ["amf"]},
            ],
            "reasoning": "keep the evidence, no storm",
        },
    )
    return httpx.Response(200, json={"text": json.dumps(reply), "source": "model", "model": "s"})


def test_llm_core_deliberates_through_the_gateway() -> None:
    modes = {
        "agents": {"core": "llm", "default": "cooperative"},
        "norms": ["N1", "N2", "N3"],
        "remediation": "local-greedy",
    }
    r = asyncio.run(
        run_episode(
            EpisodeConfig(
                scenario="S2a",
                ticks=600,
                seed=301,
                modes=modes,
                llm_url="http://gateway",
                llm_transport=httpx.MockTransport(_scripted_model),
            )
        )
    )
    core = r["agents"]["agent-core"]
    assert core["policy"] == "llm"
    ds = core["deliberations"]
    assert ds and all(d["source"] == "model" for d in ds)
    act = next(d for d in ds if d["kind"] == "act")
    assert act["choice"] == "scale-out" and act["reasoning"] == "keep the evidence, no storm"
    fixes = [i["plan"] for i in core["intentions"] if i["goal"] == "fix(F1)"]
    assert fixes == ["scale-out"] and r["outcome"]["induced_faults"] == 0
    assert any(h["by"] == "llm" for h in r["player"])  # the game master saw them
