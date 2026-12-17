"""Threshold alarms on tier-1 data (raise after ``for_s``, clear after ``for_s``)."""

from __future__ import annotations

from dataclasses import dataclass

from mvrca_common.schemas import Alarm, EventType, KpiSnapshot
from netsim.settings import AlarmRule


@dataclass
class _Track:
    since: float | None = None  # condition true since
    clear_since: float | None = None  # condition false since (while raised)
    alarm: Alarm | None = None


class AlarmManager:
    def __init__(self, rules: list[AlarmRule]) -> None:
        self.rules = rules
        self._tracks: dict[tuple[str, str], _Track] = {}
        self.history: list[Alarm] = []

    def active(self) -> list[Alarm]:
        return [t.alarm for t in self._tracks.values() if t.alarm is not None]

    def _values(self, rule: AlarmRule, snap: KpiSnapshot) -> dict[str, float]:
        if rule.scope == "network":
            return {"network": float(getattr(snap.network, rule.metric))}
        if rule.scope == "nf":
            return {n: float(getattr(m, rule.metric)) for n, m in snap.nfs.items()}
        return {n: float(getattr(m, rule.metric)) for n, m in snap.links.items()}

    def evaluate(self, snap: KpiSnapshot) -> list[tuple[EventType, Alarm]]:
        now = snap.sim_time
        events: list[tuple[EventType, Alarm]] = []
        for rule in self.rules:
            for target, value in self._values(rule, snap).items():
                track = self._tracks.setdefault((rule.id, target), _Track())
                hit = value < rule.threshold if rule.op == "<" else value > rule.threshold
                if hit:
                    track.clear_since = None
                    if track.since is None:
                        track.since = now
                    if track.alarm is None and now - track.since >= rule.for_s:
                        track.alarm = Alarm(
                            alarm_id=f"{rule.id}:{target}:{int(now)}",
                            rule=rule.id,
                            severity=rule.severity,
                            target=target,
                            text=rule.text,
                            value=value,
                            threshold=rule.threshold,
                            raised_at=now,
                        )
                        events.append((EventType.ALARM_RAISED, track.alarm))
                    elif track.alarm is not None:
                        track.alarm.value = value
                else:
                    track.since = None
                    if track.alarm is not None:
                        if track.clear_since is None:
                            track.clear_since = now
                        if now - track.clear_since >= rule.for_s:
                            track.alarm.cleared_at = now
                            events.append((EventType.ALARM_CLEARED, track.alarm))
                            self.history.append(track.alarm)
                            track.alarm = None
                            track.clear_since = None
        return events
