"""NiceGUI pages: ``/`` live session and player, ``/replay`` recordings."""

from __future__ import annotations

import contextlib
import logging
from typing import Any

from nicegui import app, ui

from dashboard import __version__
from dashboard.board import Board
from dashboard.client import GameMasterClient, GameMasterError
from dashboard.settings import DashboardSettings
from dashboard.view import EpisodeView, session_controls

log = logging.getLogger("dashboard")
SPEEDS = {1: "x1", 2: "x2", 5: "x5", 10: "x10", 20: "x20"}
REPLAY_SPEEDS = {1: "x1", 5: "x5", 10: "x10", 30: "x30", 60: "x60"}


def _nav(settings: DashboardSettings, active: str) -> None:
    with ui.header().classes("items-center bg-slate-800 px-4 py-2 gap-4"):
        ui.label(settings.title).classes("text-lg font-bold text-white")
        ui.label("multi-vendor 5G incident: agents, norms, negotiation").classes(
            "text-sm text-slate-300"
        )
        ui.space()
        for path, label in (("/", "Live"), ("/replay", "Replay")):
            ui.link(label, path).classes(
                "text-white " + ("font-bold underline" if path == active else "")
            )
        if settings.grafana_url:
            ui.link("Grafana", settings.grafana_url, new_tab=True).classes("text-white")
        ui.label(f"v{__version__}").classes("text-xs text-slate-400")


def build(settings: DashboardSettings) -> GameMasterClient:
    client = GameMasterClient(settings.game_master_url)
    app.on_shutdown(client.close)

    @ui.page("/")
    async def live() -> None:
        ui.page_title(f"{settings.title} - live")
        _nav(settings, "/")
        st: dict[str, Any] = {"view": EpisodeView(), "cursor": 0, "session": None}
        try:
            catalog = await client.catalog()
        except GameMasterError as exc:
            catalog = {"scenarios": [], "agents": [], "regimes": [], "domains": []}
            ui.notify(str(exc), type="negative")
        scenarios = {s["id"]: f"{s['id']} - {s['title']}" for s in catalog["scenarios"]}

        with ui.card().classes("w-full p-3"):
            with ui.row().classes("w-full items-end gap-3"):
                scenario = ui.select(
                    scenarios, label="scenario", value=next(iter(scenarios), None)
                ).classes("w-72")
                agents = ui.select(
                    {"": "from scenario", **{a: a for a in catalog["agents"]}},
                    label="agents",
                    value="",
                ).classes("w-40")
                regime = ui.select(
                    {"": "from scenario", **{r: r for r in catalog["regimes"]}},
                    label="norms / remediation",
                    value="",
                ).classes("w-44")
                player = ui.select(
                    {"": "nobody", **{d: d for d in catalog["domains"]}}, label="you play", value=""
                ).classes("w-32")
                speed = ui.select(SPEEDS, label="speed", value=5).classes("w-24")
                seed = ui.number(label="seed", value=None, format="%d").classes("w-24")
                variation = ui.switch("variation", value=False).tooltip(
                    "seeded variation of faults, outcomes and vendors (ADR-0012)"
                )
                ui.button("Start", icon="play_arrow", on_click=lambda: start()).props(
                    "color=primary"
                )
                ui.button("Pause", icon="pause", on_click=lambda: control("pause")).props("flat")
                ui.button("Resume", icon="play_arrow", on_click=lambda: control("resume")).props(
                    "flat"
                )
                truth = ui.switch("show ground truth", value=False)
            desc = ui.label("").classes("text-xs text-slate-500")

        def describe() -> None:
            s = next((x for x in catalog["scenarios"] if x["id"] == scenario.value), None)
            desc.set_text(s["description"] if s else "")

        scenario.on_value_change(lambda _: describe())
        describe()

        async def decide(decision_id: str, choice: str) -> None:
            try:
                await client.decide(decision_id, choice)
                ui.notify(f"{choice}", type="positive")
            except GameMasterError as exc:
                ui.notify(str(exc), type="warning")
            await poll()

        board = Board(compact=False, decide=decide)

        async def start() -> None:
            body: dict[str, Any] = {
                "scenario": scenario.value,
                "agents": agents.value or None,
                "regime": regime.value or None,
                "players": [player.value] if player.value else [],
                "speed": float(speed.value),
                "seed": int(seed.value) if seed.value not in (None, "") else None,
                "variation": bool(variation.value),
            }
            try:
                await client.start(**body)
                ui.notify(f"{scenario.value} started", type="positive")
            except GameMasterError as exc:
                ui.notify(str(exc), type="negative")

        async def control(action: str) -> None:
            try:
                await client.control(action)
            except GameMasterError as exc:
                ui.notify(str(exc), type="negative")

        async def change_speed() -> None:
            with contextlib.suppress(GameMasterError):
                await client.speed(float(speed.value))

        speed.on_value_change(lambda _: change_speed())

        def sync_controls(header: dict[str, Any]) -> None:
            if header.get("scenario") in scenarios:
                scenario.value = header["scenario"]
            players = (header.get("modes") or {}).get("players") or []
            if players and players[0] in catalog["domains"]:
                player.value = players[0]
            # a reloaded page shows the running session's presets and seed
            controls = session_controls(header, catalog.get("presets") or {})
            agents.value = controls["agents"]
            regime.value = controls["regime"]
            seed.value = controls["seed"]
            variation.value = controls["variation"]

        async def poll() -> None:
            try:
                for _ in range(20):  # catch up in chunks
                    live = await client.live_events(st["cursor"])
                    sid = live["session"]["session_id"]
                    if sid != st["session"]:
                        if st["session"] is None:  # page opened: show the running session
                            sync_controls(live["header"])
                        st["session"], st["cursor"] = sid, 0
                        st["view"] = EpisodeView(header=live["header"])
                        if live["events"] and live["events"][0]["seq"] != 1:
                            continue  # refetch the new session from its start
                    for e in live["events"]:
                        st["view"].apply(e)
                    st["cursor"] = live["next"]
                    if len(live["events"]) < 5000:
                        break
                state = await client.state()
                view: EpisodeView = st["view"]
                view.sim = {
                    **(state.get("sim") or {}),
                    "paused_for_player": state.get("paused_for_player"),
                }
                pending = (await client.decisions())["pending"] if state.get("pending") else []
            except GameMasterError as exc:
                board.status.set_text(f"game master unreachable ({exc})")
                board.status.props("color=red")
                return
            board.show_truth = bool(truth.value)
            board.refresh(view, pending)

        truth.on_value_change(lambda _: poll())
        await poll()
        ui.timer(settings.poll_s, poll)

    @ui.page("/replay")
    async def replay(a: str | None = None, b: str | None = None, at: str | None = None) -> None:
        """``/replay?a=S3.jsonl&b=S4.jsonl&at=end`` opens two recordings side by
        side (``at``: a simulated time, ``end``, or ``play`` to start playing)."""
        ui.page_title(f"{settings.title} - replay")
        _nav(settings, "/replay")
        try:
            recordings = await client.recordings()
        except GameMasterError as exc:
            recordings = []
            ui.notify(str(exc), type="negative")
        names = {r["name"]: f"{r['title']} [{r['source']}, seed {r['seed']}]" for r in recordings}
        play: dict[str, Any] = {
            "runs": [],
            "clock": 0.0,
            "playing": False,
            "t0": 0.0,
            "t1": 1.0,
            "seeking": False,
        }

        with ui.card().classes("w-full p-3"):
            with ui.row().classes("w-full items-end gap-3"):
                first = ui.select(
                    names,
                    label="recording",
                    value=a if a in names else next(iter(names), None),
                    with_input=True,
                ).classes("w-96")
                second = ui.select(
                    {"": "none (single view)", **names},
                    label="compare with",
                    value=b if b in names else "",
                    with_input=True,
                ).classes("w-96")
                ui.button("Load", icon="folder_open", on_click=lambda: load()).props(
                    "color=primary"
                )
                toggle = ui.button("Play", icon="play_arrow", on_click=lambda: playpause())
                rspeed = ui.select(REPLAY_SPEEDS, label="speed", value=10).classes("w-24")
                ui.button("End", icon="skip_next", on_click=lambda: seek(play["t1"])).props("flat")
                truth = ui.switch("show ground truth", value=False)
            slider = ui.slider(min=0, max=1, value=0, step=1).classes("w-full")
            if not names:
                ui.label("No recordings yet: run `make record s=S3` or start a live scenario.")
        boards_area = ui.column().classes("w-full")

        def advance() -> None:
            for run in play["runs"]:
                events, view = run["events"], run["view"]
                while run["i"] < len(events) and events[run["i"]]["t"] <= play["clock"]:
                    view.apply(events[run["i"]])
                    run["i"] += 1
                view.t = max(view.t, min(play["clock"], events[-1]["t"] if events else 0))

        def redraw() -> None:
            for run in play["runs"]:
                run["board"].show_truth = bool(truth.value)
                run["board"].refresh(run["view"])
            play["seeking"] = True
            slider.value = round(play["clock"])
            play["seeking"] = False

        async def load() -> None:
            chosen = [n for n in (first.value, second.value) if n]
            if not chosen:
                return
            try:
                data = [await client.recording(n) for n in chosen]
            except GameMasterError as exc:
                ui.notify(str(exc), type="negative")
                return
            boards_area.clear()
            play["runs"] = []
            with boards_area:
                grid = ui.grid(columns=len(data)).classes("w-full gap-3")
                with grid:
                    for d in data:
                        with ui.column().classes("w-full"):
                            board = Board(compact=len(data) > 1)
                        play["runs"].append(
                            {
                                "header": d["header"],
                                "events": d["events"],
                                "board": board,
                                "i": 0,
                                "view": EpisodeView(header=d["header"]),
                            }
                        )
            starts = [r["events"][0]["t"] for r in play["runs"] if r["events"]]
            ends = [r["events"][-1]["t"] for r in play["runs"] if r["events"]]
            play["t0"], play["t1"] = (min(starts), max(ends)) if starts else (0.0, 1.0)
            play["clock"] = play["t0"]
            slider.props(f"min={play['t0']:.0f} max={play['t1']:.0f} label-always")
            slider._props["min"], slider._props["max"] = round(play["t0"]), round(play["t1"])
            slider.update()
            advance()
            redraw()

        def playpause() -> None:
            play["playing"] = not play["playing"]
            toggle.set_text("Pause" if play["playing"] else "Play")
            toggle.props(f"icon={'pause' if play['playing'] else 'play_arrow'}")

        def seek(t: float) -> None:
            if not play["runs"]:
                return
            if t < play["clock"]:
                for run in play["runs"]:
                    run["i"] = 0
                    run["view"] = EpisodeView(header=run["header"])
            play["clock"] = min(max(t, play["t0"]), play["t1"])
            advance()
            redraw()

        def on_slider(e: Any) -> None:
            if not play["seeking"] and e.value is not None:
                seek(float(e.value))

        slider.on_value_change(on_slider)
        truth.on_value_change(lambda _: redraw())

        def tick() -> None:
            if not play["playing"] or not play["runs"]:
                return
            play["clock"] = min(play["clock"] + 0.5 * float(rspeed.value), play["t1"])
            advance()
            redraw()
            if play["clock"] >= play["t1"]:
                playpause()

        ui.timer(0.5, tick)
        if names:
            await load()
            if at == "end":
                seek(play["t1"])
            elif at == "play":
                playpause()
            elif at:
                with contextlib.suppress(ValueError):
                    seek(float(at))

    return client
