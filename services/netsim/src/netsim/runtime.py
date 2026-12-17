"""Glue between the simulator, faults, tier-2 evidence, actions, telemetry,
alarms and the message bus."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from mvrca_common.bus import MessageBus
from mvrca_common.schemas import Alarm, EventType, ScenarioSpec, SimEvent, Streams
from mvrca_common.telemetry import Telemetry, setup_telemetry
from netsim.actions import ActionExecutor, load_actions, load_probes
from netsim.context import SimContext
from netsim.engine import Simulator, TickResult, TransientEffects
from netsim.evidence import EvidenceStore, InternalHistory, Tier2Service
from netsim.faults import FaultError, FaultManager, ScenarioRun, load_catalog, load_scenarios
from netsim.observability import AlarmManager, PrometheusMetrics, SignalEmitter
from netsim.settings import (
    NetsimSettings,
    actions_path,
    faults_path,
    load_topology,
    probes_path,
    scenarios_path,
)
from netsim.variation import Variation

log = logging.getLogger("netsim.runtime")
SOURCE = "netsim"


class Runtime:
    def __init__(
        self,
        settings: NetsimSettings,
        bus: MessageBus | None = None,
        telemetry: Telemetry | None = None,
        metrics: PrometheusMetrics | None = None,
    ) -> None:
        self.settings = settings
        self.topology = load_topology(settings)
        self.catalog = load_catalog(faults_path(settings))
        self.scenarios = load_scenarios(scenarios_path(settings))
        self.action_specs = load_actions(actions_path(settings))
        self.probe_specs, self.snapshot_spec = load_probes(probes_path(settings))
        self.bus = bus
        self.telemetry = telemetry or setup_telemetry(settings.telemetry)
        self.metrics = metrics or PrometheusMetrics()
        self.running = settings.sim.autostart
        self.speed = settings.sim.speed
        self.scenario: ScenarioRun | None = None
        self.seed = settings.sim.seed
        self._build(self.seed)

    def _build(self, seed: int) -> None:
        self.seed = seed
        sim_settings = self.settings.model_copy(deep=True)
        sim_settings.sim.seed = seed
        self.sim = Simulator(self.topology, sim_settings)
        self.faults = FaultManager(self.catalog)
        t2 = self.settings.tier2
        self.ctx = SimContext(
            sim=self.sim,
            faults=self.faults,
            transient=TransientEffects(),
            history=InternalHistory(t2.retention_s, self.sim.tick_s),
            store=EvidenceStore(),
        )
        self.tier2 = Tier2Service(
            self.ctx, self.probe_specs, self.snapshot_spec, t2.bucket_s, t2.snapshot_validity_s
        )
        self.actions = ActionExecutor(self.ctx, self.tier2, self.action_specs)
        self.sim.effects = [self.faults, self.ctx.transient, self.actions]
        self.alarms = AlarmManager(self.settings.alarms)
        self.signals = SignalEmitter(self.sim, self.telemetry, self.settings.telemetry)
        self.metrics.reset_sim_state()
        self.last: TickResult | None = None

    # ------------------------------------------------------------- publishing
    async def publish(
        self, event: EventType, payload: dict[str, Any], stream: Streams = Streams.SIM_EVENTS
    ) -> None:
        if self.bus is None:
            return
        msg = SimEvent(type=event, source=SOURCE, sim_time=self.sim.sim_time, payload=payload)
        try:
            await self.bus.publish(stream, msg)
        except Exception:  # pragma: no cover - bus outage must not stop the simulation
            log.exception("failed to publish %s", event)

    async def flush(self) -> None:
        """Publish pending fault, evidence and action events."""
        await self._publish_fault_events()
        for event_type, payload, stream in self.ctx.drain():
            if event_type == EventType.ACTION_EXECUTED:
                self.metrics.record_action(payload)
            log.info("%s %s", event_type.value, _summary(payload))
            await self.publish(event_type, payload, stream)

    async def _publish_fault_events(self) -> None:
        for event_type, instance in self.faults.drain_events():
            log.info(
                "%s %s (%s) targets=%s by=%s",
                event_type.value,
                instance.instance_id,
                instance.fault_id,
                instance.targets,
                instance.cleared_by or instance.caused_by or "-",
            )
            await self.publish(event_type, instance.model_dump(mode="json"), Streams.SIM_TRUTH)

    # ---------------------------------------------------------------- control
    async def reset(self, seed: int | None = None) -> None:
        """Fresh simulator (same topology); active alarms are cleared."""
        for alarm in self.alarms.active():
            alarm.cleared_at = self.sim.sim_time
            await self.publish(EventType.ALARM_CLEARED, alarm.model_dump(mode="json"))
        self.scenario = None
        self._build(self.settings.sim.seed if seed is None else seed)
        await self.publish(EventType.CONTROL, {"action": "reset", "seed": self.seed})

    def inject(
        self,
        fault_id: str,
        targets: list[str] | None = None,
        params: dict[str, Any] | None = None,
        caused_by: str | None = None,
    ) -> Any:
        return self.faults.inject(self.sim, fault_id, targets, params, caused_by)

    async def start_scenario(
        self,
        scenario_id: str,
        reset: bool = True,
        seed: int | None = None,
        modes: dict[str, Any] | None = None,
    ) -> ScenarioRun:
        spec = self.scenarios.get(scenario_id)
        if spec is None:
            raise FaultError(f"unknown scenario {scenario_id}")
        if reset:
            await self.reset(seed if seed is not None else spec.seed)
        # Warm-up runs at full speed and is not observed: no counters, alarms,
        # logs or traces (otherwise Grafana shows a rate spike and a gap).
        for _ in range(round(spec.warmup_s / self.sim.tick_s)):
            await self.tick(observe=False)
        self.scenario = ScenarioRun(spec, started_at=self.sim.sim_time, modes=modes)
        variation = (
            Variation(self.seed, self.settings.tier2.noise_cv)
            if self.scenario.modes.get("variation")
            else None
        )
        self.ctx.variation = variation
        self.faults.variation = variation
        await self.publish(
            EventType.SCENARIO_STARTED,
            {"scenario": spec.model_dump(mode="json"), "seed": self.seed},
            Streams.SIM_TRUTH,
        )
        await self.publish(
            EventType.CONTROL,
            {
                "action": "scenario-started",
                "scenario_id": spec.scenario_id,
                "modes": self.scenario.modes,
            },
        )
        log.info(
            "scenario %s started at t=%.0f (seed %d)", scenario_id, self.sim.sim_time, self.seed
        )
        return self.scenario

    def domain_token_ok(self, domain: str, token: str | None) -> bool:
        expected = self.settings.tier2.tokens.get(domain)
        return expected is not None and token == expected

    def scenario_spec(self, scenario_id: str) -> ScenarioSpec:
        spec = self.scenarios.get(scenario_id)
        if spec is None:
            raise FaultError(f"unknown scenario {scenario_id}")
        return spec

    # ------------------------------------------------------------------- tick
    async def tick(self, observe: bool = True) -> TickResult:
        if self.scenario is not None:
            for ev in self.scenario.due(self.sim.sim_time + self.sim.tick_s):
                try:
                    inst = self.inject(ev.fault, ev.targets, ev.params)
                    self.scenario.fired.append((self.sim.sim_time, ev, inst.instance_id))
                except FaultError:
                    log.exception("scenario event %s failed", ev.fault)
        result = self.sim.step()
        self.ctx.history.record(self.sim)
        self.last = result
        await self.flush()
        if not observe:
            return result
        self.metrics.observe(self.sim, result)
        events = self.alarms.evaluate(result.snapshot)
        self.metrics.set_alarms(self.alarms.active())
        self.signals.emit(result)
        for event_type, alarm in events:
            self._log_alarm(event_type, alarm)
            await self.publish(event_type, alarm.model_dump(mode="json"))
        if self.sim.tick % self.settings.sim.kpi_publish_every_ticks == 0:
            snap = result.snapshot
            await self.publish(
                EventType.KPI_SNAPSHOT,
                {
                    "tick": self.sim.tick,
                    "network": snap.network.model_dump(mode="json"),
                    "alarms_active": len(self.alarms.active()),
                    # compact element status for the dashboard's topology view
                    "nfs": {
                        name: {
                            "cpu": round(m.cpu_utilization, 3),
                            "drop": round(m.drop_ratio, 3),
                            "latency_ms": round(m.latency_ms, 1),
                            "replicas": m.replicas,
                            "version": m.version,
                        }
                        for name, m in snap.nfs.items()
                    },
                    "links": {
                        name: {"ng_resets_recent": m.ng_resets_recent}
                        for name, m in snap.links.items()
                    },
                },
            )
        return result

    def _log_alarm(self, event_type: EventType, alarm: Alarm) -> None:
        level = logging.WARNING if event_type == EventType.ALARM_RAISED else logging.INFO
        logging.getLogger("netsim.alarm").log(
            level,
            "%s %s [%s] %s (value=%.3f threshold=%.3f)",
            "RAISED" if event_type == EventType.ALARM_RAISED else "CLEARED",
            alarm.rule,
            alarm.severity,
            alarm.text,
            alarm.value,
            alarm.threshold,
            extra={"alarm_id": alarm.alarm_id, "target": alarm.target, "sim_time": alarm.raised_at},
        )

    async def run_forever(self) -> None:
        while True:
            if self.running:
                started = asyncio.get_running_loop().time()
                await self.tick()
                interval = self.settings.sim.tick_s / self.speed
                elapsed = asyncio.get_running_loop().time() - started
                await asyncio.sleep(max(interval - elapsed, 0.0))
            else:
                await asyncio.sleep(0.1)


def _summary(payload: dict[str, Any]) -> str:
    keys = ("action_id", "action", "evidence_id", "snapshot_id", "element", "kind", "targets")
    return " ".join(f"{k}={payload[k]}" for k in keys if k in payload)
