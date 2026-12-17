"""OpenTelemetry traces and logs over OTLP/HTTP.

Metrics are exposed by each service in Prometheus format (ADR-0004);
traces and logs go to the OpenTelemetry Collector.

A service that simulates several network functions (netsim) can ask for one
tracer/log handler per logical service name, so that Jaeger and Loki show
``amf``, ``smf``, ... as separate services.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass, field

from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Tracer
from pydantic import BaseModel


class OtelSettings(BaseModel):
    enabled: bool = False
    endpoint: str = "http://localhost:4318"
    environment: str = "dev"


@dataclass
class Telemetry:
    settings: OtelSettings
    namespace: str = "mvrca"
    _tracers: dict[str, TracerProvider] = field(default_factory=dict)
    _loggers: dict[str, LoggerProvider] = field(default_factory=dict)

    def _resource(self, service_name: str) -> Resource:
        return Resource.create(
            {
                "service.name": service_name,
                "service.namespace": self.namespace,
                "deployment.environment": self.settings.environment,
            }
        )

    def tracer(self, service_name: str) -> Tracer | None:
        """Tracer reporting as ``service_name``; ``None`` when telemetry is off."""
        if not self.settings.enabled:
            return None
        provider = self._tracers.get(service_name)
        if provider is None:
            provider = TracerProvider(resource=self._resource(service_name))
            exporter = OTLPSpanExporter(endpoint=f"{self.settings.endpoint}/v1/traces")
            # Short export delay: the root span of a simulated procedure is
            # exported by another provider (the gNB), so keep batches small.
            provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
            self._tracers[service_name] = provider
        return provider.get_tracer("mvrca")

    def log_handler(self, service_name: str) -> logging.Handler | None:
        """Logging handler that ships records to Loki as ``service_name``."""
        if not self.settings.enabled:
            return None
        provider = self._loggers.get(service_name)
        if provider is None:
            provider = LoggerProvider(resource=self._resource(service_name))
            exporter = OTLPLogExporter(endpoint=f"{self.settings.endpoint}/v1/logs")
            provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
            self._loggers[service_name] = provider
        # The SDK handler is deprecated in favour of opentelemetry-instrumentation-logging
        # but still functional; keep it until that package is available on all mirrors.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return LoggingHandler(logger_provider=provider)

    def shutdown(self) -> None:
        for tp in self._tracers.values():
            tp.shutdown()
        for lp in self._loggers.values():
            lp.shutdown()


def setup_telemetry(settings: OtelSettings, namespace: str = "mvrca") -> Telemetry:
    return Telemetry(settings=settings, namespace=namespace)
