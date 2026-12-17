"""UE population of one gNB, as counts per state with NAS timer wheels.

States: registered, deregistered, retrying (waiting for T3511 after a failed
attempt, with an attempt counter), back-off (T3502 after ``max_attempts``
failures, or T3346 after a Registration Reject with cause #22).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from netsim.settings import UeSettings


@dataclass
class RegistrationDemand:
    """Registration attempts of one tick, grouped by origin."""

    from_registered: int = 0  # periodic and mobility updates of registered UEs
    new: int = 0  # initial attach, expired back-off
    retries: dict[int, int] = field(default_factory=dict)  # attempt number -> count

    @property
    def total(self) -> int:
        return self.from_registered + self.new + sum(self.retries.values())


@dataclass
class TickDemand:
    registration: RegistrationDemand
    pdu_new: int
    pdu_retry: int
    pdu_release: int
    deregistration: int

    @property
    def pdu_total(self) -> int:
        return self.pdu_new + self.pdu_retry


class UePopulation:
    def __init__(
        self, gnb: str, size: int, cfg: UeSettings, rng: np.random.Generator, tick_s: float
    ) -> None:
        self.gnb = gnb
        self.size = size
        self.cfg = cfg
        self.rng = rng
        self.tick_s = tick_s
        self.registered = round(size * cfg.initially_registered_ratio)
        self.deregistered = size - self.registered
        per_ue_sessions = cfg.pdu_rate_per_ue_per_h / 3600.0 * cfg.session_lifetime_s
        self.sessions = round(self.registered * per_ue_sessions)
        self._retry: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self._backoff: dict[int, int] = defaultdict(int)
        self._pdu_retry: dict[int, int] = defaultdict(int)

    # ------------------------------------------------------------------ counts
    @property
    def retrying(self) -> int:
        return sum(sum(v.values()) for v in self._retry.values())

    @property
    def backoff(self) -> int:
        return sum(self._backoff.values())

    def _ticks(self, seconds: float) -> int:
        return max(1, round(seconds / self.tick_s))

    def _spread(self, count: int, center_s: float, jitter_s: float) -> dict[int, int]:
        """Split ``count`` UEs uniformly over [center - jitter, center + jitter]."""
        lo = self._ticks(max(center_s - jitter_s, self.tick_s))
        hi = max(lo, self._ticks(center_s + jitter_s))
        offsets = list(range(lo, hi + 1))
        shares = self.rng.multinomial(count, [1 / len(offsets)] * len(offsets))
        return {off: int(n) for off, n in zip(offsets, shares, strict=True) if n}

    def _poisson(self, lam: float, cap: int) -> int:
        return min(int(self.rng.poisson(max(lam, 0.0))), max(cap, 0))

    # ------------------------------------------------------------------ demand
    def begin_tick(self, tick: int, load_multiplier: float = 1.0) -> TickDemand:
        cfg, dt = self.cfg, self.tick_s
        retries = {k: v for k, v in self._retry.pop(tick, {}).items() if v}
        expired_backoff = self._backoff.pop(tick, 0)

        dereg = int(
            self.rng.binomial(
                self.registered, min(cfg.deregistration_rate_per_ue_per_h * dt / 3600, 1)
            )
        )
        self.registered -= dereg
        self.deregistered += dereg
        self._drop_sessions(dereg, self.registered + dereg)

        periodic = int(self.rng.binomial(self.registered, min(dt / cfg.t3512_s, 1.0)))
        mobility = self._poisson(
            self.registered * cfg.mobility_rate_per_ue_per_h * dt / 3600 * load_multiplier,
            self.registered - periodic,
        )
        attach = self._poisson(
            self.deregistered * cfg.attach_rate_per_ue_per_h * dt / 3600 * load_multiplier,
            self.deregistered,
        )
        self.deregistered -= attach

        pdu_new = int(
            self.rng.poisson(
                self.registered * cfg.pdu_rate_per_ue_per_h * dt / 3600 * load_multiplier
            )
        )
        pdu_retry = self._pdu_retry.pop(tick, 0)
        releases = int(self.rng.binomial(self.sessions, min(dt / cfg.session_lifetime_s, 1.0)))
        self.sessions -= releases

        return TickDemand(
            registration=RegistrationDemand(
                from_registered=periodic + mobility,
                new=attach + expired_backoff,
                retries=retries,
            ),
            pdu_new=pdu_new,
            pdu_retry=pdu_retry,
            pdu_release=releases,
            deregistration=dereg,
        )

    # ---------------------------------------------------------------- outcomes
    def apply_registration(
        self, tick: int, demand: RegistrationDemand, p_success: float, p_reject: float
    ) -> tuple[int, int, int]:
        """Sample outcomes. Returns (successes, failures, rejected with cause #22)."""
        cfg = self.cfg
        succ_total = fail_total = rej_total = 0
        groups: list[tuple[str, int, int]] = [("registered", demand.from_registered, 1)]
        groups.append(("new", demand.new, 1))
        groups.extend(("retry", n, k) for k, n in demand.retries.items())
        for origin, count, attempt in groups:
            if count <= 0:
                continue
            rejected = int(self.rng.binomial(count, min(max(p_reject, 0.0), 1.0)))
            remaining = count - rejected
            success = int(self.rng.binomial(remaining, min(max(p_success, 0.0), 1.0)))
            failed = remaining - success
            if origin == "registered":
                lost = failed + rejected
                self._drop_sessions(lost, self.registered)
                self.registered -= lost
            else:
                self.registered += success
            if rejected:
                self._schedule_backoff(tick, rejected, cfg.t3346_min_s, cfg.t3346_max_s)
            if failed:
                if attempt + 1 <= cfg.max_attempts:
                    for off, n in self._spread(failed, cfg.t3511_s, cfg.retry_jitter_s).items():
                        self._retry[tick + off][attempt + 1] += n
                else:
                    self._schedule_backoff(
                        tick,
                        failed,
                        cfg.t3502_s - cfg.t3502_jitter_s,
                        cfg.t3502_s + cfg.t3502_jitter_s,
                    )
            succ_total += success
            fail_total += failed
            rej_total += rejected
        return succ_total, fail_total, rej_total

    def apply_pdu(self, tick: int, new: int, retry: int, p_success: float) -> tuple[int, int]:
        cfg = self.cfg
        p = min(max(p_success, 0.0), 1.0)
        s_new = int(self.rng.binomial(new, p)) if new else 0
        s_retry = int(self.rng.binomial(retry, p)) if retry else 0
        f_new = new - s_new
        self.sessions += s_new + s_retry
        retry_again = int(self.rng.binomial(f_new, cfg.pdu_retry_probability)) if f_new else 0
        if retry_again:
            self._pdu_retry[tick + self._ticks(cfg.pdu_retry_delay_s)] += retry_again
        return s_new + s_retry, f_new + (retry - s_retry)

    # ------------------------------------------------------------------ events
    def force_reregistration(self, tick: int, fraction: float, window_s: float) -> int:
        """Registered UEs lose their context (e.g. AMF restart) and must re-register."""
        count = round(self.registered * min(max(fraction, 0.0), 1.0))
        if count <= 0:
            return 0
        self._drop_sessions(count, self.registered)
        self.registered -= count
        half = max(window_s / 2, self.tick_s)
        for off, n in self._spread(count, half, half).items():
            self._retry[tick + off][1] += n
        return count

    # ----------------------------------------------------------------- helpers
    def _schedule_backoff(self, tick: int, count: int, lo_s: float, hi_s: float) -> None:
        center, jitter = (lo_s + hi_s) / 2, (hi_s - lo_s) / 2
        for off, n in self._spread(count, center, jitter).items():
            self._backoff[tick + off] += n

    def _drop_sessions(self, lost_ues: int, base: int) -> None:
        if lost_ues <= 0 or base <= 0 or self.sessions <= 0:
            return
        drop = round(self.sessions * min(lost_ues / base, 1.0))
        self.sessions -= min(drop, self.sessions)
