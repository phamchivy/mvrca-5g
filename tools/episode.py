"""Deterministic episode harness: netsim, the four domain agents, the
coordinator and the norm monitor in one process.

The simulator runs in-process (FastAPI app over ``httpx.ASGITransport``) and
is stepped one tick at a time. After each tick every agent gets its tick,
then all messages on the in-process bus are delivered until the bus is
quiet. The LLM is optional (``llm_url``); without it agents use template
texts. Same scenario and seed give the same episode.

``modes`` overrides the scenario's modes (agent types, norms in force,
remediation mode), e.g. ``{"agents": {"core": "strategic", "default":
"cooperative"}, "norms": ["N1", "N2", "N3"], "remediation": "coordinated"}``.
With ``"players": ["core"]`` the core agent asks a scripted player
(``player``: decision kind -> choice; otherwise the policy's default).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from agent_coordinator.factory import build_coordinator
from agent_coordinator.settings import load as load_coordinator_settings
from agent_domain.agent import DomainAgent
from agent_domain.settings import AgentSettings
from agent_domain.settings import load as load_agent_settings
from game_master.desk import PlayerDesk
from netsim.api import create_app
from netsim.settings import load as load_netsim_settings
from norm_monitor.monitor import NormMonitor
from norm_monitor.settings import load as load_norm_settings

from mvrca_common.agents import Agent, NetsimClient
from mvrca_common.bus import InMemoryBus
from mvrca_common.config import deep_merge
from mvrca_common.llm import LlmClient
from mvrca_common.recording import (
    STREAMS,
    RecordedEvent,
    RecordingHeader,
    event_time,
    write_recording,
)
from mvrca_common.schemas import AclMessage, Streams

DOMAINS = ("ran", "transport", "core", "subdata")
BASE = "http://netsim"


@dataclass
class EpisodeConfig:
    scenario: str
    ticks: int = 900
    seed: int | None = None
    strategy: str = "voi"
    llm_url: str | None = None
    llm_model: str | None = None  # gateway model name (default: the gateway's)
    llm_transport: Any = None  # httpx transport to the gateway (tests: a scripted model)
    population: int = 100_000
    coordinator: dict[str, Any] = field(default_factory=dict)  # extra diagnosis settings
    modes: dict[str, Any] | None = None  # override the scenario's modes
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)  # domain -> settings override
    record: str | None = None  # write a recording (JSONL) for the dashboard's replay
    player: dict[str, str] = field(default_factory=dict)  # scripted player: kind -> choice
    experience: dict[str, Any] = field(default_factory=dict)  # agent name -> experience (learn)
    title: str = ""


async def _deliver(bus: InMemoryBus, agents: list[Agent], cursor: int) -> int:
    for _ in range(50):
        msgs = await bus.read_range(Streams.MAS_ACL)
        new = msgs[cursor:]
        if not new:
            return cursor
        cursor = len(msgs)
        for m in new:
            msg = AclMessage.model_validate(m.data)
            for agent in agents:
                if agent.accepts(msg):
                    await agent.on_message(msg)
    return cursor


def _requested_actions(messages: list[dict[str, Any]]) -> set[str]:
    """Action ids reported back in P2 ``remediated`` messages (the others were
    taken by an agent on its own)."""
    out: set[str] = set()
    for m in messages:
        if m["content"].get("type") == "remediated":
            out |= {str(s["action_id"]) for s in m["content"].get("steps", []) if "action_id" in s}
    return out


async def run_episode(cfg: EpisodeConfig) -> dict[str, Any]:
    logging.disable(logging.CRITICAL)
    settings = load_netsim_settings()
    settings.telemetry.enabled = False
    settings.sim.autostart = False
    settings.ue.population = cfg.population
    bus = InMemoryBus()
    app = create_app(settings, start_loop=False, bus=bus)  # netsim publishes on the same bus
    transport = httpx.ASGITransport(app=app)
    llm = LlmClient(cfg.llm_url, model=cfg.llm_model, transport=cfg.llm_transport)
    clients: list[NetsimClient] = []

    def client(token: str | None = None, actor: str | None = None) -> NetsimClient:
        c = NetsimClient(BASE, token=token, actor=actor, transport=transport)
        clients.append(c)
        return c

    async with app.router.lifespan_context(app):
        control = client()
        coord_settings = load_coordinator_settings()
        coord_settings.diagnosis.strategy = cfg.strategy  # type: ignore[assignment]
        for key, value in cfg.coordinator.items():
            setattr(coord_settings.diagnosis, key, value)
        coordinator = build_coordinator(coord_settings, bus, client(actor=coord_settings.name), llm)
        agents: list[Agent] = []
        for domain in DOMAINS:
            s = load_agent_settings(domain, environ={})
            if domain in cfg.agents:
                s = AgentSettings.model_validate(deep_merge(s.model_dump(), cfg.agents[domain]))
            domain_agent = DomainAgent(s, bus, client(s.domain_token, s.agent_name), llm)
            if domain_agent.name in cfg.experience:
                domain_agent.experience.load(cfg.experience[domain_agent.name])
            agents.append(domain_agent)
        norm_settings = load_norm_settings({})
        monitor = NormMonitor(norm_settings, bus, client(actor=norm_settings.name))
        desk = PlayerDesk("game-master", bus, chooser=_scripted(cfg.player))
        everyone: list[Agent] = [coordinator, *agents, monitor, desk]
        started = await control.start_scenario(cfg.scenario, cfg.seed, cfg.modes)
        state = await control.state()
        for agent in everyone:
            await agent.start()
            agent.seed = state.get("seed")
            await agent.on_scenario(state.get("scenario"), state.get("modes") or {})
        cursor = 0
        kpis: list[dict[str, Any]] = []
        failed_registrations = 0.0
        ue_seconds_lost = 0.0
        for _ in range(cfg.ticks):
            state = await control.step(1)
            now = float(state["sim_time"])
            for agent in everyone:
                await agent.on_tick(now)
            cursor = await _deliver(bus, everyone, cursor)
            snap = await control.kpis()
            n = snap.network
            failed_registrations += max(n.registration_attempts - n.registration_success, 0.0)
            ue_seconds_lost += n.ue_retrying + n.ue_backoff
            if int(now) % 10 == 0:
                kpis.append(
                    {
                        "t": now,
                        "reg_sr": round(n.registration_success_ratio, 3),
                        "pdu_sr": round(n.pdu_success_ratio, 3),
                        "registered": n.ue_registered,
                    }
                )
        faults = await control.faults()
        actions = [a.model_dump(mode="json") for a in await control.action_log()]
        destroyed = await control.destroyed_evidence()
        messages = [m.data for m in await bus.read_range(Streams.MAS_ACL)]
        topology = (await control.topology()).model_dump(mode="json")
        recorded = await _recorded_events(bus)
        minds = {a.name: a.mental_state() for a in agents if isinstance(a, DomainAgent)}
        for c in clients:
            await c.close()
    llm_sources: dict[str, int] = {}
    llm_errors: list[str] = []
    for m in messages:
        if m["content"].get("type") in ("answer-summary", "report"):
            src = str(m["content"].get("source"))
            llm_sources[src] = llm_sources.get(src, 0) + 1
            if m["content"].get("error"):
                llm_errors.append(f"{m['content']['type']}: {m['content']['error']}")
    truth = [f["fault_id"] for f in faults if f["category"] == "fault"]
    incidents = [i.summary() for i in coordinator.incidents]
    first = incidents[0] if incidents else None
    norms = monitor.summary()
    sla = first["sla"] if first else {}
    result = {
        "scenario": cfg.scenario,
        "seed": started["seed"],
        "strategy": cfg.strategy,
        "modes": state.get("modes") or {},
        "ground_truth": truth,
        "diagnosis": first["diagnosis"] if first else None,
        "correct": bool(first and first["diagnosis"] in truth),
        "n_questions": first["n_questions"] if first else 0,
        "question_cost": first["question_cost"] if first else 0.0,
        "time_to_diagnosis_s": first["time_to_diagnosis_s"] if first else None,
        "mttr_s": first["mttr_s"] if first else None,
        "resolved": first["resolved"] if first else None,
        "outcome": {
            "failed_registrations": round(failed_registrations),
            "ue_minutes_lost": round(ue_seconds_lost / 60),
            "induced_faults": sum(1 for f in faults if f["category"] == "induced"),
            "evidence_destroyed": len(destroyed),
            "evidence_unpreserved": sum(1 for d in destroyed if not d.get("preserved_by")),
            "unilateral_actions": sum(
                1 for a in actions if a["action_id"] not in _requested_actions(messages)
            ),
            "violations": sum(v for k, v in norms["counts"].items() if k.startswith("violation")),
            "sanctions": sum(norms["penalties"].values()),
            "sla_payer": sla.get("domain"),
            "sla_penalty": sla.get("amount", 0.0),
        },
        "norms": norms,
        "player": desk.history,
        "agents": minds,
        "experience": {name: m["experience"] for name, m in minds.items()},
        "llm": {"url": cfg.llm_url, "sources": llm_sources, "errors": llm_errors},
        "incidents": incidents,
        "faults": faults,
        "actions": actions,
        "evidence_destroyed": destroyed,
        "kpis": kpis,
        "messages": messages,
    }
    if cfg.record:
        modes = result["modes"]
        header = RecordingHeader(
            title=cfg.title or _title(cfg.scenario, modes),
            scenario=cfg.scenario,
            seed=result["seed"],
            modes=modes,
            source="harness",
            topology=topology,
            summary={
                k: result[k]
                for k in ("ground_truth", "diagnosis", "correct", "mttr_s", "resolved", "outcome")
            },
        )
        result["recording"] = str(write_recording(Path(cfg.record), header, recorded))
    # The app stays reachable after the run (FastAPI keeps it in request-handler
    # closures): drop the simulator so a batch does not keep one per episode.
    app.state.runtime = None
    return result


def _scripted(script: dict[str, str]) -> Any:
    def choose(request: dict[str, Any]) -> str | None:
        choice = script.get(str(request.get("kind")))
        options = {str(o["id"]) for o in request.get("options", [])}
        return choice if choice in options else None  # None: the policy's default

    return choose


def _title(scenario: str, modes: dict[str, Any]) -> str:
    agents = modes.get("agents", "cooperative")
    if isinstance(agents, dict):
        agents = ", ".join(f"{k} {v}" for k, v in agents.items() if k != "default") or "cooperative"
    norms = "+".join(modes.get("norms") or []) or "no norms"
    varied = "; variation" if modes.get("variation") else ""
    return f"{scenario}: {agents}; {norms}; {modes.get('remediation', 'local-greedy')}{varied}"


async def _recorded_events(bus: InMemoryBus) -> list[RecordedEvent]:
    """All bus messages in publish order (the in-memory ids are global)."""
    msgs = [m for s in STREAMS for m in await bus.read_range(s)]
    msgs.sort(key=lambda m: int(m.id.split("-")[0]))
    out: list[RecordedEvent] = []
    t = 0.0
    for i, m in enumerate(msgs, 1):
        t = event_time(m.data, t)
        out.append(RecordedEvent(seq=i, t=t, stream=m.stream, data=m.data))
    return out
