"""REST API of netsim.

- ``/v1/tier1/*``: tier-1 data (what the operator's OSS sees);
- ``/v1/control/*``: simulation clock and load;
- ``/v1/tier2/{domain}/*``: on-demand probes, snapshots and evidence of the
  elements a domain owns (header ``X-Domain-Token``);
- ``/v1/actions*``: remediation actions (catalogue, log; execution per
  domain with ``X-Domain-Token``);
- ``/v1/faults*``, ``/v1/scenarios*`` and ``/v1/evidence*``: ground truth
  and the full evidence register, for the game master and norm monitor.

``X-Actor`` (optional) names the agent or player behind a request.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from prometheus_client import make_asgi_app
from pydantic import BaseModel, Field

from mvrca_common.bus import MessageBus, create_bus
from mvrca_common.schemas import (
    ActionRecord,
    ActionSpec,
    Alarm,
    EventType,
    EvidenceDestroyed,
    EvidenceItem,
    EvidenceKind,
    FaultInstance,
    FaultSpec,
    KpiSnapshot,
    NetworkKpis,
    ProbeSpec,
    ScenarioSpec,
    SnapshotSpec,
    TopologySpec,
)
from mvrca_common.telemetry import setup_logging
from netsim import __version__
from netsim.actions import ActionError, ActionForbiddenError
from netsim.evidence import Tier2Error, Tier2ForbiddenError
from netsim.faults import FaultError
from netsim.runtime import Runtime
from netsim.settings import NetsimSettings
from netsim.settings import load as load_settings

log = logging.getLogger("netsim.api")


class SpeedRequest(BaseModel):
    factor: float = Field(gt=0, le=100)


class LoadRequest(BaseModel):
    multiplier: float = Field(ge=0, le=50)


class StepRequest(BaseModel):
    ticks: int = Field(default=1, ge=1, le=36000)


class ReregisterRequest(BaseModel):
    fraction: float = Field(gt=0, le=1)
    window_s: float = Field(default=30, gt=0)
    gnb: str | None = None


class FaultRequest(BaseModel):
    fault: str = Field(description="Catalogue id, e.g. F1")
    targets: list[str] | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ScenarioStartRequest(BaseModel):
    reset: bool = True
    seed: int | None = None
    modes: dict[str, Any] | None = Field(
        default=None, description="Override agent modes (agents, norms, remediation)"
    )


class ResetRequest(BaseModel):
    seed: int | None = None


class ScenarioStatus(BaseModel):
    scenario_id: str
    title: str
    started_at: float
    elapsed_s: float
    duration_s: float
    seed: int
    fired: list[dict[str, Any]]
    pending: list[dict[str, Any]]


class ProbeRequest(BaseModel):
    target: str
    kind: EvidenceKind
    window_s: float = Field(default=300, gt=0, le=3600)


class SnapshotRequest(BaseModel):
    target: str


class ActionRequest(BaseModel):
    targets: list[str] = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


class Tier2Catalog(BaseModel):
    probes: list[ProbeSpec]
    snapshot: SnapshotSpec


class EvidenceSummary(BaseModel):
    evidence_id: str
    domain: str
    element: str | None
    kind: EvidenceKind
    created_at: float
    window: tuple[float, float] | None
    source: str
    snapshot_id: str | None
    requested_by: str | None
    hash: str


class EvidenceResponse(BaseModel):
    hash: str
    item: EvidenceItem


class SnapshotResponse(BaseModel):
    snapshot_id: str
    element: str
    created_at: float
    items: list[EvidenceSummary]


def summary(item: EvidenceItem) -> EvidenceSummary:
    return EvidenceSummary(
        evidence_id=item.evidence_id,
        domain=item.domain,
        element=item.nf,
        kind=item.kind,
        created_at=item.created_at,
        window=item.window,
        source=item.source,
        snapshot_id=item.snapshot_id,
        requested_by=item.requested_by,
        hash=item.content_hash(),
    )


class StateResponse(BaseModel):
    version: str
    tick: int
    sim_time: float
    running: bool
    speed: float
    load_multiplier: float
    seed: int
    scenario: str | None = None
    modes: dict[str, Any] = Field(default_factory=dict)


class HistoryPoint(BaseModel):
    sim_time: float
    network: NetworkKpis


def create_app(
    settings: NetsimSettings | None = None,
    *,
    start_loop: bool = True,
    bus: MessageBus | None = None,
) -> FastAPI:
    """``bus``: use this bus (owned by the caller, e.g. the episode harness)
    instead of creating one from the settings."""
    cfg = settings or load_settings()
    shared_bus = bus

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logging("netsim", cfg.log_level)
        bus: MessageBus | None = shared_bus
        if bus is None:
            bus = create_bus(cfg.bus)
            try:
                await bus.connect()
            except Exception:
                log.exception(
                    "message bus unavailable (%s); continuing without it", cfg.bus.backend
                )
                bus = None
        runtime = Runtime(cfg, bus=bus)
        app.state.runtime = runtime
        app.mount("/metrics", make_asgi_app(registry=runtime.metrics.registry))
        task = asyncio.create_task(runtime.run_forever()) if start_loop else None
        log.info(
            "netsim %s started (bus=%s, telemetry=%s)",
            __version__,
            cfg.bus.backend,
            cfg.telemetry.enabled,
        )
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            runtime.telemetry.shutdown()
            if bus is not None and shared_bus is None:
                await bus.close()

    app = FastAPI(title="netsim", version=__version__, lifespan=lifespan)

    def rt() -> Runtime:
        runtime: Runtime = app.state.runtime
        return runtime

    def state() -> StateResponse:
        r = rt()
        return StateResponse(
            version=__version__,
            tick=r.sim.tick,
            sim_time=r.sim.sim_time,
            running=r.running,
            speed=r.speed,
            load_multiplier=r.sim.load_multiplier,
            seed=r.seed,
            scenario=r.scenario.spec.scenario_id if r.scenario else None,
            modes=r.scenario.modes if r.scenario else {},
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "sim_time": rt().sim.sim_time}

    @app.get("/v1/topology", response_model=TopologySpec)
    async def topology() -> TopologySpec:
        return rt().topology

    @app.get("/v1/state", response_model=StateResponse)
    async def get_state() -> StateResponse:
        return state()

    @app.get("/v1/tier1/kpis", response_model=KpiSnapshot)
    async def kpis() -> KpiSnapshot:
        last = rt().last
        if last is None:
            raise HTTPException(status_code=409, detail="simulation has not produced a tick yet")
        return last.snapshot

    @app.get("/v1/tier1/kpis/history", response_model=list[HistoryPoint])
    async def history(seconds: float = 300) -> list[HistoryPoint]:
        sim = rt().sim
        since = sim.sim_time - seconds
        return [
            HistoryPoint(sim_time=s.sim_time, network=s.network)
            for s in sim.history
            if s.sim_time > since
        ]

    @app.get("/v1/tier1/alarms", response_model=list[Alarm])
    async def alarms(active: bool = True) -> list[Alarm]:
        manager = rt().alarms
        return manager.active() if active else manager.history + manager.active()

    @app.post("/v1/control/pause", response_model=StateResponse)
    async def pause() -> StateResponse:
        rt().running = False
        await rt().publish(EventType.CONTROL, {"action": "pause"})
        return state()

    @app.post("/v1/control/resume", response_model=StateResponse)
    async def resume() -> StateResponse:
        rt().running = True
        await rt().publish(EventType.CONTROL, {"action": "resume"})
        return state()

    @app.post("/v1/control/speed", response_model=StateResponse)
    async def speed(req: SpeedRequest) -> StateResponse:
        rt().speed = req.factor
        await rt().publish(EventType.CONTROL, {"action": "speed", "factor": req.factor})
        return state()

    @app.post("/v1/control/load", response_model=StateResponse)
    async def load(req: LoadRequest) -> StateResponse:
        rt().sim.load_multiplier = req.multiplier
        await rt().publish(EventType.CONTROL, {"action": "load", "multiplier": req.multiplier})
        return state()

    @app.post("/v1/control/step", response_model=StateResponse)
    async def step(req: StepRequest) -> StateResponse:
        if rt().running:
            raise HTTPException(status_code=409, detail="pause the simulation before stepping")
        for _ in range(req.ticks):
            await rt().tick()
        return state()

    @app.post("/v1/control/reregister")
    async def reregister(req: ReregisterRequest) -> dict[str, Any]:
        """Development hook: registered UEs lose their context and re-register."""
        sim = rt().sim
        if req.gnb is not None and req.gnb not in sim.populations:
            raise HTTPException(status_code=404, detail=f"unknown gNB {req.gnb}")
        count = sim.force_reregistration(req.fraction, req.window_s, req.gnb)
        await rt().publish(
            EventType.CONTROL,
            {"action": "reregister", "ues": count, "window_s": req.window_s, "gnb": req.gnb},
        )
        return {"ues": count, "sim_time": sim.sim_time}

    @app.post("/v1/control/reset", response_model=StateResponse)
    async def reset(req: ResetRequest) -> StateResponse:
        await rt().reset(req.seed)
        return state()

    # ------------------------------------------------- faults (ground truth)
    @app.get("/v1/faults/catalog", response_model=list[FaultSpec])
    async def fault_catalog() -> list[FaultSpec]:
        return list(rt().catalog.values())

    @app.get("/v1/faults", response_model=list[FaultInstance])
    async def faults(active: bool = False) -> list[FaultInstance]:
        manager = rt().faults
        return manager.active() if active else manager.instances

    @app.post("/v1/faults", response_model=FaultInstance, status_code=201)
    async def inject(req: FaultRequest) -> FaultInstance:
        try:
            instance: FaultInstance = rt().inject(req.fault, req.targets, req.params)
        except FaultError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return instance

    @app.delete("/v1/faults/{instance_id}", response_model=FaultInstance)
    async def clear(instance_id: str) -> FaultInstance:
        r = rt()
        try:
            return r.faults.clear(r.sim, instance_id)
        except FaultError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --------------------------------------------------------------- scenarios
    @app.get("/v1/scenarios", response_model=list[ScenarioSpec])
    async def scenarios() -> list[ScenarioSpec]:
        return list(rt().scenarios.values())

    def scenario_status() -> ScenarioStatus:
        run = rt().scenario
        if run is None:
            raise HTTPException(status_code=404, detail="no scenario running")
        now = rt().sim.sim_time
        return ScenarioStatus(
            scenario_id=run.spec.scenario_id,
            title=run.spec.title,
            started_at=run.started_at,
            elapsed_s=run.elapsed(now),
            duration_s=run.spec.duration_s,
            seed=rt().seed,
            fired=[
                {"sim_time": t, "fault": ev.fault, "instance_id": iid} for t, ev, iid in run.fired
            ],
            pending=[ev.model_dump() for ev in run.pending],
        )

    @app.get("/v1/scenarios/current", response_model=ScenarioStatus)
    async def current_scenario() -> ScenarioStatus:
        return scenario_status()

    @app.post("/v1/scenarios/{scenario_id}/start", response_model=ScenarioStatus)
    async def start_scenario(scenario_id: str, req: ScenarioStartRequest) -> ScenarioStatus:
        try:
            await rt().start_scenario(scenario_id, reset=req.reset, seed=req.seed, modes=req.modes)
        except FaultError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return scenario_status()

    # ------------------------------------------------------------- tier 2
    def authorize(domain: str, token: str | None) -> None:
        if domain not in rt().settings.tier2.tokens:
            raise HTTPException(status_code=404, detail=f"unknown domain {domain}")
        if not rt().domain_token_ok(domain, token):
            raise HTTPException(status_code=401, detail="missing or wrong X-Domain-Token")

    @app.get("/v1/tier2/catalog", response_model=Tier2Catalog)
    async def tier2_catalog() -> Tier2Catalog:
        r = rt()
        return Tier2Catalog(probes=list(r.probe_specs.values()), snapshot=r.snapshot_spec)

    @app.post("/v1/tier2/{domain}/probe", response_model=EvidenceResponse, status_code=201)
    async def probe(
        domain: str,
        req: ProbeRequest,
        x_domain_token: str | None = Header(default=None),
        x_actor: str | None = Header(default=None),
    ) -> EvidenceResponse:
        authorize(domain, x_domain_token)
        try:
            item = rt().tier2.probe(domain, req.target, req.kind, req.window_s, x_actor)
        except Tier2ForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Tier2Error as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await rt().flush()
        return EvidenceResponse(hash=item.content_hash(), item=item)

    @app.post("/v1/tier2/{domain}/snapshot", response_model=SnapshotResponse, status_code=201)
    async def snapshot(
        domain: str,
        req: SnapshotRequest,
        x_domain_token: str | None = Header(default=None),
        x_actor: str | None = Header(default=None),
    ) -> SnapshotResponse:
        authorize(domain, x_domain_token)
        try:
            snap, items = rt().tier2.snapshot(domain, req.target, x_actor)
        except Tier2ForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Tier2Error as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await rt().flush()
        return SnapshotResponse(
            snapshot_id=snap.snapshot_id,
            element=snap.element,
            created_at=snap.created_at,
            items=[summary(i) for i in items],
        )

    @app.get("/v1/tier2/{domain}/evidence", response_model=list[EvidenceSummary])
    async def domain_evidence(
        domain: str, x_domain_token: str | None = Header(default=None)
    ) -> list[EvidenceSummary]:
        authorize(domain, x_domain_token)
        return [summary(i) for i in rt().ctx.store.for_domain(domain)]

    @app.get("/v1/tier2/{domain}/evidence/{evidence_id}", response_model=EvidenceResponse)
    async def domain_evidence_item(
        domain: str, evidence_id: str, x_domain_token: str | None = Header(default=None)
    ) -> EvidenceResponse:
        authorize(domain, x_domain_token)
        item = rt().ctx.store.get(evidence_id)
        if item is None or item.domain != domain:
            raise HTTPException(status_code=404, detail=f"no evidence {evidence_id} in {domain}")
        return EvidenceResponse(hash=item.content_hash(), item=item)

    # ------------------------------------------- evidence register (admin)
    @app.get("/v1/evidence", response_model=list[EvidenceSummary])
    async def all_evidence() -> list[EvidenceSummary]:
        return [summary(i) for i in rt().ctx.store.for_domain(None)]

    @app.get("/v1/evidence/destroyed", response_model=list[EvidenceDestroyed])
    async def destroyed() -> list[EvidenceDestroyed]:
        return rt().ctx.store.destroyed

    @app.get("/v1/evidence/{evidence_id}", response_model=EvidenceResponse)
    async def evidence_item(evidence_id: str) -> EvidenceResponse:
        item = rt().ctx.store.get(evidence_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no evidence {evidence_id}")
        return EvidenceResponse(hash=item.content_hash(), item=item)

    # ------------------------------------------------------------- actions
    @app.get("/v1/actions/catalog", response_model=list[ActionSpec])
    async def action_catalog() -> list[ActionSpec]:
        return list(rt().action_specs.values())

    @app.get("/v1/actions", response_model=list[ActionRecord])
    async def action_log() -> list[ActionRecord]:
        return rt().actions.log

    @app.get("/v1/actions/pending")
    async def pending_actions() -> list[dict[str, Any]]:
        return [{"due": due, "what": what} for due, what in rt().actions.pending()]

    @app.post("/v1/actions/{domain}/{action}", response_model=ActionRecord, status_code=201)
    async def execute(
        domain: str,
        action: str,
        req: ActionRequest,
        x_domain_token: str | None = Header(default=None),
        x_actor: str | None = Header(default=None),
    ) -> ActionRecord:
        authorize(domain, x_domain_token)
        if action not in rt().action_specs:
            raise HTTPException(status_code=404, detail=f"unknown action {action}")
        try:
            record = rt().actions.execute(domain, action, req.targets, req.params, x_actor)
        except ActionForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ActionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await rt().flush()
        return record

    return app
