"""Fluid queue model of a network function (or gNB).

Per tick the element receives ``arrivals`` service units. It serves up to its
effective capacity; the rest waits in a backlog. Requests that would wait
longer than the request timeout are dropped (they time out at the caller).

Effective capacity is the smaller of

- CPU capacity: ``replicas * capacity_per_replica * capacity_factor``;
- worker-pool capacity (synchronous NFs, Little's law):
  ``max_inflight / hold time``, where a request holds a worker for its own
  processing time plus the response time of the NFs it calls
  (``downstream_ms``). A slow dependency therefore makes the caller drop
  requests while its CPU stays low.

Effect hooks (reset every tick, then set by faults and transient action
effects): ``capacity_factor``, ``error_ratio``, ``extra_latency_ms``,
``extra_memory_mb``. Persistent state changed by actions: ``replicas``,
``version``, ``config``, ``nas_reject_ratio``, ``started_at``.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class NetworkFunction:
    name: str
    nf_type: str
    domain: str
    vendor: str
    replicas: int
    capacity_per_replica: float
    base_latency_ms: float
    timeout_ms: float
    base_memory_mb: float = 256.0
    version: str = "1.0.0"
    depends_on: list[str] = field(default_factory=list)
    max_inflight: float | None = None
    config: dict[str, str] = field(default_factory=dict)

    # persistent state changed by actions
    nas_reject_ratio: float = 0.0  # AMF only: Registration Reject cause #22
    started_at: float = 0.0  # process start (restart resets internal state)
    version_history: list[tuple[float, str, str]] = field(default_factory=list)
    restart_times: list[float] = field(default_factory=list)
    config_history: list[tuple[float, str, str, str]] = field(default_factory=list)
    last_change_by: str | None = None

    # effect hooks, reset every tick
    capacity_factor: float = 1.0
    error_ratio: float = 0.0
    extra_latency_ms: float = 0.0
    extra_memory_mb: float = 0.0

    # state, updated every tick
    downstream_ms: float = 0.0
    backlog: float = 0.0
    offered_rate: float = 0.0
    served_rate: float = 0.0
    dropped: float = 0.0
    drop_ratio: float = 0.0
    fail_ratio: float = 0.0
    cpu_utilization: float = 0.0
    inflight_utilization: float = 0.0
    latency_ms: float = 0.0
    memory_mb: float = 0.0

    def __post_init__(self) -> None:
        if not self.version_history:
            self.version_history.append((0.0, self.version, "initial"))
        for key, value in self.config.items():
            self.config_history.append((0.0, key, value, "initial"))

    # ---------------------------------------------------------------- derived
    @property
    def capacity(self) -> float:
        """CPU capacity in service units per second across all replicas."""
        return self.replicas * self.capacity_per_replica * max(self.capacity_factor, 0.0)

    @property
    def hold_ms(self) -> float:
        """Time a request holds a worker: own processing plus downstream wait."""
        return self.base_latency_ms + self.extra_latency_ms + self.downstream_ms

    @property
    def effective_capacity(self) -> float:
        cap = self.capacity
        if self.max_inflight is not None and self.depends_on and self.hold_ms > 0:
            cap = min(cap, self.max_inflight / (self.hold_ms / 1000.0))
        return cap

    @property
    def response_ms(self) -> float:
        """Response time seen by callers (own latency plus downstream wait)."""
        return self.latency_ms + self.downstream_ms

    @property
    def memory_limit_mb(self) -> float:
        return self.base_memory_mb * 4.0

    # ---------------------------------------------------------------- effects
    def reset_effects(self) -> None:
        self.capacity_factor = 1.0
        self.error_ratio = 0.0
        self.extra_latency_ms = 0.0
        self.extra_memory_mb = 0.0

    def set_version(self, t: float, version: str, by: str) -> str:
        previous = self.version
        self.version = version
        self.version_history.append((t, version, by))
        self.last_change_by = by
        return previous

    def previous_version(self) -> str | None:
        versions = [v for _, v, _ in self.version_history]
        for v in reversed(versions[:-1]):
            if v != self.version:
                return v
        return None

    def set_config(self, t: float, key: str, value: str, by: str) -> str | None:
        previous = self.config.get(key)
        self.config[key] = value
        self.config_history.append((t, key, value, by))
        self.last_change_by = by
        return previous

    def restart(self, t: float) -> None:
        """Process restart: in-memory state is lost."""
        self.started_at = t
        self.restart_times.append(t)
        self.backlog = 0.0

    # ------------------------------------------------------------------ step
    def update(self, arrivals: float, dt: float) -> None:
        cpu_cap = self.capacity * dt
        limit = self.effective_capacity
        cap = limit * dt
        total = self.backlog + arrivals
        served = min(total, cap)
        backlog = total - served
        max_backlog = limit * self.timeout_ms / 1000.0
        dropped = max(0.0, backlog - max_backlog)
        self.backlog = backlog - dropped
        self.dropped = dropped
        # share of this tick's requests that time out (old ones are dropped first)
        self.drop_ratio = min(dropped / arrivals, 1.0) if arrivals > 0 else 0.0
        self.fail_ratio = 1.0 - (1.0 - self.drop_ratio) * (1.0 - min(self.error_ratio, 1.0))
        self.offered_rate = arrivals / dt
        self.served_rate = served / dt
        self.cpu_utilization = min(served / cpu_cap, 1.0) if cpu_cap > 0 else 1.0
        if self.max_inflight:
            busy = self.served_rate * self.hold_ms / 1000.0
            self.inflight_utilization = min(busy / self.max_inflight, 1.0)
        wait_ms = self.backlog / limit * 1000.0 if limit > 0 else self.timeout_ms
        self.latency_ms = self.base_latency_ms + self.extra_latency_ms + wait_ms
        fill = self.backlog / max_backlog if max_backlog > 0 else 1.0
        self.memory_mb = min(
            self.base_memory_mb * (1.0 + 0.5 * fill) + self.extra_memory_mb, self.memory_limit_mb
        )
