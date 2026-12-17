import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from dashboard.board import describe_modes
from dashboard.charts import belief_option, kpi_option, topology_option
from dashboard.client import GameMasterClient, GameMasterError
from dashboard.settings import load
from dashboard.view import EpisodeView, build_view, session_controls
from episode import EpisodeConfig, run_episode

from mvrca_common.recording import read_recording


@pytest.fixture(scope="module")
def recordings(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tmp = tmp_path_factory.mktemp("rec")
    runs = {
        "S3": EpisodeConfig(scenario="S3", ticks=600),
        "S4": EpisodeConfig(scenario="S4", ticks=600),
        "S3p": EpisodeConfig(
            scenario="S3",
            ticks=600,
            modes={"players": ["core"]},
            player={"act": "ignore", "answer": "truth", "fix": "scale-out"},
        ),
    }
    for name, cfg in runs.items():
        cfg.record = str(tmp / f"{name}.jsonl")
        result = asyncio.run(run_episode(cfg))
        header, events = read_recording(Path(result["recording"]))
        view = build_view(header.model_dump(mode="json"), [e.model_dump() for e in events])
        out[name] = (result, view)
    return out


def test_s4_view(recordings: dict[str, Any]) -> None:
    result, view = recordings["S4"]
    inc = view.incident
    assert inc is not None and inc.diagnosis == "F1" and inc.state == "closed"
    assert [(r.option, r.decision) for r in inc.rounds] == [
        ("snapshot-rollback", "rejected"),
        ("scale-out", "accepted"),
    ]
    assert {o["agent"] for o in inc.rounds[0].objections} == {"agent-ran", "agent-subdata"}
    assert all(q.verified for q in inc.questions.values())
    assert inc.beliefs[0][0] == "tier1" and inc.tier1["t1_amf_overloaded"]
    assert inc.report and inc.report_source == "local"
    o = view.outcome()
    assert o["induced_faults"] == 0 and o["own_actions"] == 0 and o["sla_payer"] == "core"
    exact = result["outcome"]["failed_registrations"]
    assert abs(o["failed_registrations"] - exact) < 0.15 * exact  # sampled every 5 ticks
    assert view.truth() == ["F1"] and "amf" in view.nfs and view.kpi
    assert any(e["type"] == "commitment" for e in view.norm_events)


def test_s3_view(recordings: dict[str, Any]) -> None:
    _, view = recordings["S3"]
    o = view.outcome()
    assert o["diagnosis"] == "F6" and o["own_actions"] == 1
    assert o["evidence_lost"] == 1 and o["induced_faults"] == 1 and o["sla_payer"] is None
    assert view.actions[0]["action"] == "rollback"


def test_player_view(recordings: dict[str, Any]) -> None:
    result, view = recordings["S3p"]
    assert view.players == ["core"] and view.decisions == {}
    kinds = [d["kind"] for d in view.decided]
    assert "act" in kinds and "answer" in kinds
    assert all(d["by"] == "script" for d in view.decided)
    assert view.outcome()["own_actions"] == 0 and result["correct"]


def test_charts(recordings: dict[str, Any]) -> None:
    _, view = recordings["S3"]
    kpi = kpi_option(view)
    assert kpi["series"][0]["data"] and kpi["series"][0]["markLine"]["data"][0]["name"] == (
        "core: rollback"
    )
    truth = kpi_option(view, show_truth=True)
    assert len(truth["series"][0]["markLine"]["data"]) > len(kpi["series"][0]["markLine"]["data"])
    topo = topology_option(view, show_truth=True)["series"][0]
    assert {n["name"] for n in topo["data"]} >= {"amf", "udr", "gnb-1"}
    assert len(topo["data"]) == 12 and topo["links"]
    belief = belief_option(view.incident)
    assert {s["name"] for s in belief["series"]} == {"F1", "F2", "F3", "F6"}
    assert belief_option(None)["series"] == []
    empty = topology_option(EpisodeView())
    assert empty["series"][0]["data"] == []


def test_describe_modes() -> None:
    text = describe_modes(
        {
            "agents": {"core": "strategic", "default": "cooperative"},
            "norms": ["N1"],
            "remediation": "coordinated",
            "players": ["core"],
        }
    )
    assert "core: strategic" in text and "N1" in text and "played by a person: core" in text
    assert "norms none" in describe_modes({})


def test_settings() -> None:
    s = load({"DASH_GAME_MASTER_URL": "http://gm:8200", "DASH_PORT": "9080"})
    assert s.game_master_url == "http://gm:8200" and s.port == 9080


def test_client_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/decisions/x":
            return httpx.Response(409, json={"detail": "no pending decision x"})
        return httpx.Response(200, json={"pending": [], "history": []})

    async def go() -> None:
        c = GameMasterClient("http://gm", transport=httpx.MockTransport(handler))
        assert (await c.decisions())["pending"] == []
        with pytest.raises(GameMasterError, match="no pending decision"):
            await c.decide("x", "truth")
        await c.close()

    asyncio.run(go())


def test_pages_register() -> None:
    from dashboard.app import build

    client = build(load({}))
    assert isinstance(client, GameMasterClient)


def test_reloaded_page_shows_the_running_session() -> None:
    """v1.4.1: the controls of a reloaded page came back as 'from scenario'."""
    from mvrca_common.config import load_presets

    presets = load_presets()
    header = {
        "seed": 302,
        "modes": {
            "agents": presets["agents"]["llm-core"],
            "norms": ["N3", "N1", "N2"],
            "remediation": "coordinated",
            "players": [],
            "variation": True,
        },
    }
    assert session_controls(header, presets) == {
        "agents": "llm-core",
        "regime": "both",
        "seed": 302,
        "variation": True,
    }
    assert session_controls({}, presets) == {
        "agents": "",
        "regime": "",
        "seed": None,
        "variation": False,
    }
