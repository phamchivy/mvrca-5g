"""Logs and traces of the simulated network functions.

Each NF reports as its own OpenTelemetry service (``service.name`` = NF name),
so Loki and Jaeger show amf, smf, ausf, ... separately. Transport links are
not instrumented: their hops appear in the traces and logs of the gNB that
uses them. Log volume is bounded (``failure_logs_per_tick`` per element) and
traces are sampled (``traces_per_tick``).

Synchronous callers also log failures of the NFs they wait for, so a slow
database shows up as errors in the logs of AMF, AUSF and UDM (tier 1).
"""

from __future__ import annotations

import logging
import time

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from mvrca_common.telemetry import Telemetry
from netsim.engine import ProcedureSample, Simulator, TickResult
from netsim.settings import TelemetrySettings

NF_LOGGER = "netsim.nf"

OPERATION = {
    "gNB": "NGAP {proc}",
    "N2": "NGAP transfer to AMF (SCTP)",
    "N3": "GTP-U",
    "AMF": "Namf NAS {proc}",
    "AUSF": "Nausf_UEAuthentication_Authenticate",
    "UDM": "Nudm_UECM/SDM",
    "UDR": "Nudr_DataRepository_Query",
    "PCF": "Npcf_PolicyControl_Create",
    "NSSF": "Nnssf_NSSelection_Get",
    "NRF": "Nnrf_NFDiscovery_Request",
    "SMF": "Nsmf_PDUSession_CreateSMContext",
    "UPF": "PFCP Session Establishment",
}

FAILURE_TEXT = {
    "sbi_timeout_504": (
        "{op} failed: HTTP 504 Gateway Timeout (request timed out after {timeout:.0f} ms)"
    ),
    "nas_processing_timeout": "NAS {proc} processing timed out (queue full, {timeout:.0f} ms)",
    "ngap_overload": "NGAP message processing overload, message discarded",
    "pfcp_timeout": "PFCP Session Establishment Request timed out",
    "ngap_sctp_retx_exhausted": (
        "NGAP {proc} message to AMF failed: SCTP retransmissions exhausted"
    ),
    "n3_gtpu_loss": "GTP-U packet loss",
    "ue_timer_expiry": "UE timer expired before procedure completion",
    "nas_congestion_cause_22": "Registration Reject, 5GMM cause #22 (congestion), T3346 sent",
}

CALLER_TEXT = "{op} towards {callee} failed: HTTP 504 Gateway Timeout ({proc})"


class _NfRouter(logging.Handler):
    """Forward each record to the OTel handler of the NF named in ``record.nf``."""

    def __init__(self, telemetry: Telemetry) -> None:
        super().__init__()
        self.telemetry = telemetry
        self._handlers: dict[str, logging.Handler] = {}

    def emit(self, record: logging.LogRecord) -> None:
        nf = getattr(record, "nf", None)
        if not nf:
            return
        handler = self._handlers.get(nf)
        if handler is None:
            created = self.telemetry.log_handler(nf)
            if created is None:
                return
            handler = self._handlers[nf] = created
        handler.emit(record)


class SignalEmitter:
    def __init__(self, sim: Simulator, telemetry: Telemetry, cfg: TelemetrySettings) -> None:
        self.sim = sim
        self.telemetry = telemetry
        self.cfg = cfg
        self.log = logging.getLogger(NF_LOGGER)
        if cfg.enabled and not any(isinstance(h, _NfRouter) for h in self.log.handlers):
            self.log.addHandler(_NfRouter(telemetry))
        self._last_health = 0.0

    # ------------------------------------------------------------------ logs
    def _extra(self, element: str, **kw: object) -> dict[str, object]:
        nf = self.sim.nfs[self.sim.observer(element)]
        base: dict[str, object] = {"nf": nf.name, "nf_type": nf.nf_type, "domain": nf.domain}
        base["vendor"] = nf.vendor
        base["sim_time"] = self.sim.sim_time
        base.update(kw)
        return base

    def _callers(self, callee: str) -> list[str]:
        return [n for n, nf in self.sim.nfs.items() if callee in nf.depends_on]

    def emit_logs(self, result: TickResult) -> None:
        per_element: dict[str, int] = {}
        for (proc, element, cause), count in sorted(result.failures.items(), key=lambda kv: -kv[1]):
            if element in ("unknown", "ue") or count < 0.5:
                continue
            used = per_element.get(element, 0)
            n = min(self.cfg.failure_logs_per_tick - used, max(1, round(count)))
            if n <= 0:
                continue
            per_element[element] = used + n
            kind = self.sim.element_kind(element)
            timeout = self.sim.nfs[element].timeout_ms
            text = FAILURE_TEXT.get(cause, cause).format(
                op=OPERATION.get(kind, kind).format(proc=proc), proc=proc, timeout=timeout
            )
            for _ in range(n):
                self.log.error(
                    text,
                    extra=self._extra(element, procedure=proc, cause=cause, failures=round(count)),
                )
            if cause != "sbi_timeout_504":
                continue
            for caller in self._callers(element):
                used = per_element.get(caller, 0)
                if used >= self.cfg.failure_logs_per_tick:
                    continue
                per_element[caller] = used + 1
                callee_kind = self.sim.element_kind(element)
                self.log.error(
                    CALLER_TEXT.format(
                        op=OPERATION.get(callee_kind, callee_kind), callee=element, proc=proc
                    ),
                    extra=self._extra(
                        caller, procedure=proc, cause="sbi_upstream_504", peer=element
                    ),
                )
        now = self.sim.sim_time
        if now - self._last_health >= self.cfg.health_log_every_s:
            self._last_health = now
            for name, nf in self.sim.nfs.items():
                self.log.info(
                    "health cpu=%.2f response_ms=%.1f replicas=%d version=%s",
                    nf.cpu_utilization,
                    nf.response_ms,
                    nf.replicas,
                    nf.version,
                    extra=self._extra(name),
                )

    # ---------------------------------------------------------------- traces
    def emit_traces(self, samples: list[ProcedureSample]) -> None:
        if not self.cfg.enabled:
            return
        for sample in samples:
            self._trace(sample)

    def _trace(self, s: ProcedureSample) -> None:
        root_tracer = self.telemetry.tracer(s.gnb)
        if root_tracer is None:
            return
        total_ms = sum(lat for _, lat in s.hops)
        end_ns = time.time_ns()
        start_ns = end_ns - int(total_ms * 1e6)
        root = root_tracer.start_span(
            f"{s.procedure}",
            start_time=start_ns,
            attributes={"ue.supi": s.supi, "procedure": s.procedure, "gnb": s.gnb},
        )
        ctx = trace.set_span_in_context(root)
        cursor = start_ns
        for element, latency in s.hops:
            tracer = self.telemetry.tracer(self.sim.observer(element))
            if tracer is None:
                continue
            kind = self.sim.element_kind(element)
            span = tracer.start_span(
                OPERATION.get(kind, kind).format(proc=s.procedure),
                context=ctx,
                start_time=cursor,
                attributes={"nf": self.sim.observer(element), "nf.type": kind, "ue.supi": s.supi},
            )
            cursor += int(latency * 1e6)
            failed_here = not s.success and s.failed_element == element
            if failed_here:
                span.set_status(Status(StatusCode.ERROR, s.cause or "failure"))
                span.set_attribute("failure.cause", s.cause or "")
            span.end(end_time=cursor)
            if failed_here:
                break
        if not s.success:
            root.set_status(Status(StatusCode.ERROR, s.cause or "failure"))
        root.end(end_time=max(cursor, start_ns + 1))

    def emit(self, result: TickResult) -> None:
        self.emit_logs(result)
        self.emit_traces(result.samples)
