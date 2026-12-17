"""Dashboard panels: one ``Board`` renders an ``EpisodeView``.

``Board(compact=False)`` is the full live/replay layout; ``compact=True`` is
the column used for side-by-side replay of two recordings.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from nicegui import ui

from dashboard.charts import belief_option, kpi_option, topology_option
from dashboard.view import EpisodeView

PROTOCOL_COLORS = {
    "p1-diagnosis": "blue",
    "p2-remediation": "green",
    "p3-commitment": "teal",
    "norms": "red",
    "game": "amber",
}
QUESTION_COLUMNS = [
    {"name": "t", "label": "t", "field": "t", "align": "right"},
    {"name": "agent", "label": "agent", "field": "agent", "align": "left"},
    {"name": "question", "label": "question", "field": "question", "align": "left"},
    {"name": "value", "label": "answer", "field": "value"},
    {"name": "evidence", "label": "evidence", "field": "evidence"},
    {"name": "check", "label": "N2", "field": "check"},
    {"name": "voi", "label": "VOI", "field": "voi", "align": "right"},
]
Decide = Callable[[str, str], Awaitable[None]]


def escape_markdown(text: str) -> str:
    for ch in "\\`*_[]#<>":
        text = text.replace(ch, "\\" + ch)
    return text


def describe_modes(modes: dict[str, Any]) -> str:
    agents = modes.get("agents", "cooperative")
    if isinstance(agents, dict):
        agents = ", ".join(f"{k}: {v}" for k, v in agents.items() if k != "default") or "all"
        agents += f" (others {modes.get('agents', {}).get('default', 'cooperative')})"
    norms = ", ".join(modes.get("norms") or []) or "none"
    players = ", ".join(modes.get("players") or []) or "nobody"
    return (
        f"agents {agents} | norms {norms} | remediation "
        f"{modes.get('remediation', 'local-greedy')} | played by a person: {players}"
    )


class Board:
    def __init__(self, compact: bool = False, decide: Decide | None = None) -> None:
        self.compact = compact
        self.decide = decide
        self.show_truth = False
        self._messages_shown = -1
        self._decisions_key: tuple[str, ...] = ()
        self.topology: ui.echart | None = None
        self.report: ui.markdown | None = None
        self.questions: ui.table | None = None
        self._build()

    # --------------------------------------------------------------- layout
    def _card(self, title: str) -> ui.card:
        card = ui.card().classes("w-full p-3 gap-1")
        with card:
            ui.label(title).classes("text-sm font-bold text-slate-600 uppercase tracking-wide")
        return card

    def _build(self) -> None:
        with ui.column().classes("w-full gap-3"):
            with ui.row().classes("w-full items-center gap-2"):
                self.title = ui.label("no session").classes("text-lg font-bold")
                self.clock = ui.badge("t = 0 s", color="slate")
                self.status = ui.badge("", color="grey")
            self.modes = ui.label("").classes("text-xs text-slate-500")
            self.outcome = ui.row().classes("w-full gap-2")
            self.player = ui.column().classes("w-full gap-2")
            if self.compact:
                self._build_compact()
            else:
                self._build_full()

    def _build_full(self) -> None:
        with ui.grid(columns=2).classes("w-full gap-3"):
            with self._card("Network (domain colour = border, health = fill)"):
                self.topology = ui.echart(topology_option(EpisodeView())).classes("w-full h-80")
            with self._card("Service KPIs"):
                self.kpi = ui.echart(kpi_option(EpisodeView())).classes("w-full h-80")
            with self._card("Incident and diagnosis"):
                self._incident_widgets(table=True)
            with self._card("Agent conversation (FIPA-ACL)"):
                self.transcript = ui.scroll_area().classes("w-full h-96 border rounded")
        with ui.grid(columns=3).classes("w-full gap-3"):
            with self._card("Remediation"):
                self.remediation = ui.column().classes("w-full gap-1")
            with self._card("Norms and accountability"):
                self.norms = ui.column().classes("w-full gap-1")
            with self._card("RCA report"):
                self.report = ui.markdown("").classes("w-full text-sm")

    def _build_compact(self) -> None:
        with self._card("Service KPIs"):
            self.kpi = ui.echart(kpi_option(EpisodeView())).classes("w-full h-56")
        with self._card("Incident and diagnosis"):
            self._incident_widgets(table=False)
        with self._card("Remediation"):
            self.remediation = ui.column().classes("w-full gap-1")
        with self._card("Norms and accountability"):
            self.norms = ui.column().classes("w-full gap-1")
        with self._card("Agent conversation"):
            self.transcript = ui.scroll_area().classes("w-full h-72 border rounded")

    def _incident_widgets(self, table: bool) -> None:
        self.incident = ui.label("no incident").classes("text-sm")
        self.diagnosis = ui.label("").classes("text-base font-bold")
        self.tier1 = ui.row().classes("gap-1")
        self.belief = ui.echart(belief_option(None)).classes("w-full h-48")
        self.questions = (
            ui.table(columns=QUESTION_COLUMNS, rows=[], row_key="id").classes("w-full")
            if table
            else None
        )
        if self.questions is not None:
            self.questions.props("dense flat wrap-cells")

    # --------------------------------------------------------------- update
    def refresh(self, view: EpisodeView, pending: list[dict[str, Any]] | None = None) -> None:
        h = view.header
        self.title.set_text(h.get("title") or h.get("scenario") or "no session")
        since = f" (scenario +{view.t - view.t0:.0f} s)" if view.t0 is not None else ""
        self.clock.set_text(f"t = {view.t:.0f} s{since}")
        running = view.sim.get("running")
        if view.sim.get("paused_for_player"):
            self.status.set_text("paused: player's turn")
            self.status.props("color=amber")
        elif running is not None:
            speed = view.sim.get("speed")
            self.status.set_text(
                ("running" if running else "paused") + (f" x{speed:g}" if speed else "")
            )
            self.status.props(f"color={'green' if running else 'grey'}")
        else:
            self.status.set_text(h.get("source", ""))
        self.modes.set_text(describe_modes(view.modes))
        self._outcome(view)
        self._player(view, pending)
        if self.topology is not None:
            self.topology.options.clear()
            self.topology.options.update(topology_option(view, self.show_truth))
            self.topology.update()
        self.kpi.options.clear()
        self.kpi.options.update(kpi_option(view, self.show_truth))
        self.kpi.update()
        self._incident(view)
        self._remediation(view)
        self._norms(view)
        self._transcript(view)
        if self.report is not None:
            inc = view.incident
            text = inc.report if inc and inc.report else "_written when the incident closes_"
            if inc and inc.report and inc.report_source == "local":
                text = escape_markdown(text)  # template text, not markdown
            source = f"\n\n<small>source: {inc.report_source}</small>" if inc and inc.report else ""
            self.report.set_content(text + source)

    def _outcome(self, view: EpisodeView) -> None:
        o = view.outcome()
        self.outcome.clear()
        with self.outcome:
            truth = ", ".join(view.truth()) if self.show_truth else "hidden"
            diag = o["diagnosis"] or "-"
            ok = self.show_truth and o["diagnosis"] is not None
            correct = o["diagnosis"] in view.truth()
            color = ("green" if correct else "red") if ok else "blue"
            ui.badge(f"diagnosis {diag} (truth {truth})", color=color)
            ui.badge(f"failed registrations ~{o['failed_registrations']:,}", color="slate")
            ui.badge(
                f"induced faults {o['induced_faults']}",
                color="red" if o["induced_faults"] else "slate",
            )
            ui.badge(
                f"evidence lost {o['evidence_lost']}/{o['evidence_destroyed']}",
                color="red" if o["evidence_lost"] else "slate",
            )
            ui.badge(
                f"own actions {o['own_actions']}", color="orange" if o["own_actions"] else "slate"
            )
            ui.badge(
                f"violations {o['violations']} | sanctions {o['sanctions']:g}",
                color="red" if o["violations"] else "slate",
            )
            mttr = f"{o['mttr_s']:.0f} s" if o["mttr_s"] is not None else "-"
            ui.badge(f"MTTR {mttr}", color="slate")
            payer = o["sla_payer"] or "nobody"
            ui.badge(f"SLA paid by {payer} ({o['sla_penalty']:g})", color="slate")

    def _player(self, view: EpisodeView, pending: list[dict[str, Any]] | None) -> None:
        requests = pending if pending is not None else list(view.decisions.values())
        key = tuple(str(r["decision_id"]) for r in requests)
        if key == self._decisions_key:
            return
        self._decisions_key = key
        self.player.clear()
        if not requests:
            return
        with self.player:
            for r in requests:
                with ui.card().classes("w-full bg-amber-50 border-2 border-amber-400"):
                    with ui.row().classes("items-center gap-2"):
                        ui.icon("sports_esports", color="amber-8", size="md")
                        ui.label(f"Your move as {r.get('agent')} ({r.get('kind')})").classes(
                            "font-bold"
                        )
                        if r.get("incident_id"):
                            ui.badge(str(r["incident_id"]), color="slate")
                    ui.label(str(r.get("prompt", ""))).classes("text-base")
                    ctx = r.get("context") or {}
                    facts = []
                    if "true_value" in ctx:
                        facts.append(
                            f"your evidence shows {ctx['feature']} = "
                            f"{str(ctx['true_value']).lower()}"
                        )
                    if ctx.get("incriminating"):
                        facts.append("the truth points at your own domain")
                    norms = ctx.get("norms")
                    if norms is not None:
                        facts.append(f"norms in force: {', '.join(norms) or 'none'}")
                    if facts:
                        ui.label("; ".join(facts)).classes("text-sm text-slate-600")
                    if r.get("goal"):
                        desires = ", ".join(r.get("desires") or [])
                        ui.label(
                            f"agent's goal: {r['goal']}"
                            + (f" (desires: {desires})" if desires else "")
                        ).classes("text-xs text-slate-500")
                    with ui.row().classes("gap-2"):
                        for o in r.get("options", []):
                            hint = " (agent's choice)" if o["id"] == r.get("default") else ""
                            u = f" U={o['utility']:g}" if "utility" in o else ""
                            ui.button(
                                f"{o['label']}{u}{hint}",
                                on_click=self._decider(str(r["decision_id"]), str(o["id"])),
                            ).props("no-caps " + ("" if self.decide else "disable"))

    def _decider(self, decision_id: str, choice: str) -> Callable[[], Awaitable[None]]:
        async def click() -> None:
            if self.decide is not None:
                await self.decide(decision_id, choice)

        return click

    def _incident(self, view: EpisodeView) -> None:
        inc = view.incident
        if inc is None:
            self.incident.set_text("no incident yet")
            self.diagnosis.set_text("")
            self.tier1.clear()
            self.belief.options.clear()
            self.belief.options.update(belief_option(None))
            self.belief.update()
            if self.questions is not None:
                self.questions.rows = []
                self.questions.update()
            return
        self.incident.set_text(
            f"{inc.incident_id} opened at t={inc.opened_at:.0f} on {', '.join(inc.alarms)} "
            f"- {inc.state}" + (f", MTTR {inc.mttr_s:.0f} s" if inc.mttr_s is not None else "")
        )
        if inc.diagnosis:
            self.diagnosis.set_text(
                f"Diagnosis {inc.diagnosis}: {inc.title} (p={inc.posterior:.2f}, "
                f"{len(inc.questions)} question(s))"
            )
        else:
            self.diagnosis.set_text("diagnosing...")
        self.tier1.clear()
        with self.tier1:
            for f, v in inc.tier1.items():
                if v:
                    ui.badge(f, color="orange").props("outline")
        self.belief.options.clear()
        self.belief.options.update(belief_option(inc))
        self.belief.update()
        if self.questions is not None:
            self.questions.rows = [q.row() for q in inc.questions.values()]
            self.questions.update()

    def _remediation(self, view: EpisodeView) -> None:
        inc = view.incident
        self.remediation.clear()
        with self.remediation:
            if inc is not None and inc.remediation:
                ui.label(inc.remediation).classes("text-sm text-slate-600")
            for r in inc.rounds if inc else []:
                color = {"accepted": "green", "rejected": "red"}.get(r.decision or "", "grey")
                with ui.row().classes("items-center gap-1"):
                    ui.badge(r.decision or "under review", color=color)
                    ui.label(f"{r.agent.replace('agent-', '')}: {r.option}").classes("font-bold")
                imp = r.impact
                effects = [f"~{imp.get('mttr_s', 0):.0f} s"]
                if imp.get("induces"):
                    p = float(imp.get("p_induce", 1.0))
                    effects.append(
                        "induces " + ", ".join(imp["induces"]) + (f" (p={p:.2f})" if p < 1 else "")
                    )
                effects.append(
                    "destroys evidence" if imp.get("destroys_evidence") else "keeps evidence"
                )
                if imp.get("observations"):
                    effects.append(f"learned from {imp['observations']} runs")
                ui.label("; ".join(effects)).classes("text-xs text-slate-500 ml-2")
                for o in r.objections:
                    ui.label(
                        f"objection {o['agent'].replace('agent-', '')}: {o['reason']}"
                    ).classes("text-xs text-red-700 ml-2")
            if inc is not None and inc.fix:
                ui.label(f"fix: {inc.fix}").classes("text-sm font-bold")
            for a in view.actions:
                own = a["action_id"] not in view.requested_actions
                text = (
                    f"t={a['sim_time']:.0f} {a['domain']}: {a['action']} {','.join(a['targets'])}"
                )
                if a.get("induced_faults"):
                    text += f" -> induced {', '.join(a['induced_faults'])}"
                if a.get("evidence_destroyed"):
                    text += " (evidence destroyed)"
                with ui.row().classes("items-center gap-1"):
                    if own:
                        ui.badge("on its own", color="orange")
                    ui.label(text).classes("text-xs")
            if not view.actions and (inc is None or not inc.remediation):
                ui.label("no action yet").classes("text-sm text-slate-400")

    def _norms(self, view: EpisodeView) -> None:
        self.norms.clear()
        with self.norms:
            norms = view.modes.get("norms") or []
            ui.label(f"in force: {', '.join(norms) or 'none'}").classes("text-sm")
            shown = 0
            for e in view.norm_events:
                kind = e.get("type")
                if kind in ("verified",) and shown > 8:
                    continue
                color = {
                    "violation": "red",
                    "sanction": "red",
                    "adverse-inference": "purple",
                    "compliance": "green",
                    "verified": "green",
                    "commitment": "teal",
                }.get(str(kind), "grey")
                detail = e.get("detail") or {}
                text = (
                    detail.get("reason") or detail.get("element") or detail.get("question_id") or ""
                )
                with ui.row().classes("items-center gap-1"):
                    ui.badge(f"{kind} {e.get('norm') or ''}".strip(), color=color)
                    ui.label(f"{(e.get('agent') or '').replace('agent-', '')} {text}").classes(
                        "text-xs"
                    )
                shown += 1
            inc = view.incident
            if inc is not None and inc.sla:
                ui.label(f"SLA: {inc.sla.get('basis', '')}").classes("text-sm font-bold")
            for th in view.thinking.values():
                ui.label(
                    f"LLM {th.get('agent', '').replace('agent-', '')} is deliberating "
                    f"({th.get('kind')})..."
                ).classes("text-xs text-purple-700 italic")
            for d in view.decided[-6:]:
                who = "LLM" if d.get("by") == "llm" else "player"
                ui.label(
                    f"{who} {d.get('agent', '').replace('agent-', '')} ({d.get('kind')}): "
                    f"{d.get('choice')} [{d.get('by')}]"
                ).classes("text-xs text-amber-800")
                if d.get("by") == "llm" and d.get("reasoning"):
                    ui.label(f"  {d['reasoning']}").classes("text-xs text-purple-700 italic")

    def _transcript(self, view: EpisodeView) -> None:
        if len(view.messages) == self._messages_shown and view.events:
            return
        self._messages_shown = len(view.messages)
        limit = 60 if self.compact else 150
        self.transcript.clear()
        with self.transcript:
            for m in view.messages[-limit:]:
                color = PROTOCOL_COLORS.get(str(m.get("protocol")), "grey")
                with ui.row().classes("w-full items-start gap-1 no-wrap"):
                    ui.label(f"{m['t']:.0f}").classes("text-xs text-slate-400 w-10 text-right")
                    ui.badge(str(m["performative"]), color=color).classes("text-xs")
                    ui.label(
                        f"{str(m['sender']).replace('agent-', '')} -> "
                        f"{str(m['receiver']).replace('agent-', '')}"
                    ).classes("text-xs font-bold whitespace-nowrap")
                    ui.label(str(m["text"])).classes("text-xs")
        self.transcript.scroll_to(percent=1.0)
