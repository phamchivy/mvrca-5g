"""Game master REST API (consumed by the dashboard).

- ``GET  /v1/catalog``                 scenarios, presets, domains
- ``GET  /v1/state``                   netsim state, session, pending decisions
- ``POST /v1/session/start``           start a scenario with presets and players
- ``POST /v1/control/{pause,resume}``, ``POST /v1/control/speed``
- ``GET  /v1/live/events?since=N``     events of the current session
- ``GET  /v1/decisions``, ``POST /v1/decisions/{id}``   human take-over
- ``GET  /v1/recordings``, ``GET /v1/recordings/{name}`` replay
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from game_master import __version__
from game_master.desk import DecisionError, PlayerDesk
from game_master.recorder import LiveRecorder, list_recordings
from game_master.settings import GameSettings, load
from mvrca_common.agents import NetsimClient, NetsimError, run_live
from mvrca_common.bus import MessageBus, create_bus
from mvrca_common.config import build_modes, load_presets
from mvrca_common.recording import read_recording
from mvrca_common.telemetry import setup_logging

log = logging.getLogger("game_master")
DOMAINS = ["ran", "transport", "core", "subdata"]


class StartRequest(BaseModel):
    scenario: str
    seed: int | None = None
    agents: str | None = Field(default=None, description="agents preset, e.g. strategic-core")
    regime: str | None = Field(default=None, description="none | norms | coordinated | both")
    players: list[str] = Field(default_factory=list, description="domains played by people")
    speed: float | None = Field(default=None, gt=0)
    variation: bool = Field(default=False, description="seeded variation (ADR-0012)")


class SpeedRequest(BaseModel):
    factor: float = Field(gt=0, le=100)


class DecisionRequest(BaseModel):
    choice: str


class GameMaster:
    """Desk, recorder and netsim control behind the API."""

    def __init__(self, settings: GameSettings, bus: MessageBus, netsim: NetsimClient) -> None:
        self.settings = settings
        self.bus = bus
        self.netsim = netsim
        self.desk = PlayerDesk(settings.name, bus, on_change=self._on_decisions)
        self.recorder = LiveRecorder(
            bus,
            netsim,
            Path(settings.recordings_dir),
            settings.max_events,
            settings.order_window_s,
        )
        self.paused_for_player = False
        self.presets = load_presets()

    async def _on_decisions(self) -> None:
        if not self.settings.pause_on_decision:
            return
        waiting = bool(self.desk.pending or self.desk.thinking)  # a player or an LLM
        try:
            if waiting and not self.paused_for_player:
                await self.netsim.pause()
                self.paused_for_player = True
            elif not waiting and self.paused_for_player:
                await self.netsim.resume()
                self.paused_for_player = False
        except NetsimError:
            log.warning("could not pause/resume netsim for the player")

    async def start(self, req: StartRequest) -> dict[str, Any]:
        unknown = [d for d in req.players if d not in DOMAINS]
        if unknown:
            raise HTTPException(status_code=422, detail=f"unknown domain(s) {unknown}")
        try:
            modes = build_modes(req.agents, req.regime, req.players, self.presets)
        except KeyError as exc:
            raise HTTPException(status_code=422, detail=f"unknown preset {exc}") from exc
        if req.variation:
            modes["variation"] = True
        self.paused_for_player = False
        status: dict[str, Any] = await self.netsim.start_scenario(req.scenario, req.seed, modes)
        if req.speed is not None:
            await self.netsim.set_speed(req.speed)
        await self.netsim.resume()
        return {"scenario": status, "modes": modes}


def create_app(
    settings: GameSettings | None = None,
    *,
    bus: MessageBus | None = None,
    netsim: NetsimClient | None = None,
    background: bool = True,
) -> FastAPI:
    """``bus``/``netsim`` may be given by tests; ``background`` runs the desk
    and the recorder on the bus."""
    cfg = settings or load()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logging(cfg.name, cfg.log_level)
        own_bus = bus is None
        b = bus or create_bus(cfg.bus)
        if own_bus:
            await b.connect()
        client = netsim or NetsimClient(cfg.netsim_url, actor=cfg.name)
        gm = GameMaster(cfg, b, client)
        app.state.gm = gm
        tasks: list[asyncio.Task[None]] = []
        if background and cfg.live:
            tasks = [
                asyncio.create_task(run_live(gm.desk, b, client.state, cfg.poll_s)),
                asyncio.create_task(gm.recorder.run()),
            ]
        log.info("game-master %s started (recordings in %s)", __version__, cfg.recordings_dir)
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
            gm.recorder.close()
            if netsim is None:
                await client.close()
            if own_bus:
                await b.close()

    app = FastAPI(title="game-master", version=__version__, lifespan=lifespan)

    def gm() -> GameMaster:
        g: GameMaster = app.state.gm
        return g

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/v1/catalog")
    async def catalog() -> dict[str, Any]:
        try:
            scenarios = await gm().netsim.scenarios()
        except NetsimError as exc:
            raise HTTPException(status_code=502, detail=f"netsim: {exc.detail}") from exc
        return {
            "scenarios": [
                {
                    "id": s["scenario_id"],
                    "title": s["title"],
                    "description": s.get("description", ""),
                    "modes": s.get("modes", {}),
                }
                for s in scenarios
            ],
            "agents": list(gm().presets["agents"]),
            "regimes": list(gm().presets["regimes"]),
            "presets": gm().presets,
            "domains": DOMAINS,
        }

    @app.get("/v1/state")
    async def state() -> dict[str, Any]:
        g = gm()
        try:
            sim = await g.netsim.state()
        except NetsimError as exc:
            sim = {"error": exc.detail}
        return {
            "sim": sim,
            "session": g.recorder.session.info(),
            "pending": len(g.desk.pending),
            "paused_for_player": g.paused_for_player,
        }

    @app.post("/v1/session/start")
    async def start(req: StartRequest) -> dict[str, Any]:
        try:
            return await gm().start(req)
        except NetsimError as exc:
            raise HTTPException(status_code=exc.status or 502, detail=exc.detail) from exc

    @app.post("/v1/control/{action}")
    async def control(action: str) -> dict[str, Any]:
        if action not in ("pause", "resume"):
            raise HTTPException(status_code=404, detail=f"unknown control {action}")
        g = gm()
        if action == "pause":
            return await g.netsim.pause()
        g.paused_for_player = False
        return await g.netsim.resume()

    @app.post("/v1/control/speed")
    async def speed(req: SpeedRequest) -> dict[str, Any]:
        return await gm().netsim.set_speed(req.factor)

    @app.get("/v1/live/events")
    async def live_events(since: int = 0, limit: int = 2000) -> dict[str, Any]:
        rec = gm().recorder
        events = rec.since(since, limit)
        return {
            "session": rec.session.info(),
            "header": rec.session.header.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in events],
            "next": events[-1].seq if events else since,
        }

    @app.get("/v1/decisions")
    async def decisions() -> dict[str, Any]:
        d = gm().desk
        return {"pending": list(d.pending.values()), "history": d.history[-50:]}

    @app.post("/v1/decisions/{decision_id}")
    async def decide(decision_id: str, req: DecisionRequest) -> dict[str, Any]:
        try:
            return await gm().desk.decide(decision_id, req.choice)
        except DecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/v1/recordings")
    async def recordings() -> list[dict[str, Any]]:
        return list_recordings(Path(cfg.recordings_dir))

    @app.get("/v1/recordings/{name}")
    async def recording(name: str) -> dict[str, Any]:
        directory = Path(cfg.recordings_dir).resolve()
        path = (directory / name).resolve()
        if path.parent != directory or not path.is_file() or path.suffix != ".jsonl":
            raise HTTPException(status_code=404, detail=f"no recording {name}")
        try:
            header, events = read_recording(path)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "header": header.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in events],
        }

    return app
