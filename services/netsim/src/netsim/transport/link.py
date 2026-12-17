"""Transport link carrying N2 (NGAP over SCTP) or N3 (GTP-U).

N2: a lost SCTP data chunk is retransmitted after the RTO, which doubles on
each retransmission (RFC 4960 §6.3.3). With loss ``p`` and initial RTO ``R``
the expected extra delay of one message is
``sum_{k=1..max} p^k * R * 2^(k-1)`` and the message fails only if all
``max_retransmissions + 1`` transmissions are lost.

N3: loss is end-to-end packet loss (no retransmission at this layer).

Effect hooks (reset every tick): ``loss_ratio`` (to ``base_loss_ratio``) and
``extra_latency_ms``. Persistent state: ``config`` (e.g. route revision).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Link:
    name: str
    interface: str
    gnb: str
    peer: str
    domain: str
    vendor: str
    base_latency_ms: float
    base_loss_ratio: float = 0.0
    rto_ms: float = 1000.0  # SCTP RTO.Min
    rto_max_ms: float = 60000.0  # SCTP RTO.Max
    max_retransmissions: int = 5  # Path.Max.Retrans
    config: dict[str, str] = field(default_factory=dict)

    # persistent state
    config_history: list[tuple[float, str, str, str]] = field(default_factory=list)
    last_change_by: str | None = None
    ng_resets_total: int = 0
    ng_reset_times: list[float] = field(default_factory=list)

    # effect hooks, reset every tick
    loss_ratio: float = 0.0
    extra_latency_ms: float = 0.0

    # state
    messages_rate: float = 0.0
    retransmissions: float = 0.0
    fail_ratio: float = 0.0  # per message
    latency_ms: float = 0.0  # per message, including retransmission delay
    throughput_mbps: float = 0.0

    def __post_init__(self) -> None:
        self.loss_ratio = self.base_loss_ratio
        for key, value in self.config.items():
            self.config_history.append((0.0, key, value, "initial"))

    def reset_effects(self) -> None:
        self.loss_ratio = self.base_loss_ratio
        self.extra_latency_ms = 0.0

    def set_config(self, t: float, key: str, value: str, by: str) -> str | None:
        previous = self.config.get(key)
        self.config[key] = value
        self.config_history.append((t, key, value, by))
        self.last_change_by = by
        return previous

    def record_ng_reset(self, t: float) -> None:
        self.ng_resets_total += 1
        self.ng_reset_times.append(t)

    def ng_resets_since(self, t: float) -> int:
        return sum(1 for x in self.ng_reset_times if x >= t)

    def retransmission_delay_ms(self, loss: float) -> float:
        delay, rto = 0.0, self.rto_ms
        for k in range(1, self.max_retransmissions + 1):
            delay += loss**k * rto
            rto = min(rto * 2, self.rto_max_ms)
        return delay

    def update(self, messages: float, dt: float) -> None:
        loss = min(max(self.loss_ratio, 0.0), 0.999)
        self.messages_rate = messages / dt
        self.latency_ms = self.base_latency_ms + self.extra_latency_ms
        if self.interface == "N2":
            self.retransmissions = messages * loss / (1.0 - loss)
            self.fail_ratio = loss ** (self.max_retransmissions + 1)
            self.latency_ms += self.retransmission_delay_ms(loss)
        else:
            self.retransmissions = 0.0
            self.fail_ratio = loss
