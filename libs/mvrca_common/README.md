# mvrca-common

Shared library for all mvrca-5g services. Services depend on this package
only; they never import each other.

| Module | Content |
|---|---|
| `mvrca_common.schemas` | Pydantic models: ACL messages, simulator events, KPIs, evidence, topology, scenarios |
| `mvrca_common.bus` | `MessageBus` interface with in-process and Redis Streams backends |
| `mvrca_common.config` | Layered configuration: YAML defaults, profile file, environment overrides |
| `mvrca_common.telemetry` | JSON logging and OpenTelemetry (traces, logs) setup |
