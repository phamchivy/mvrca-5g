# ADR-0001: Monorepo with independent services

- Status: accepted
- Date: 2026-11-30

## Context

The testbed consists of a simulator, several agent types, an institution
layer, an LLM gateway, a session controller and a user interface. They must
evolve quickly before the demo deadline, yet stay replaceable and scalable
(for example, more domain agents or another LLM provider).

## Decision

- One repository; each service lives in `services/<name>/` with its own
  `pyproject.toml`, `Dockerfile`, `config/default.yaml`, `.env.example`,
  health endpoint and tests.
- Services never import each other. Shared code (schemas, bus, config,
  telemetry) lives only in `libs/mvrca_common`, which is versioned.
- Services communicate through the message bus or HTTP APIs only.
- Domain agents share one image; each domain is a separate instance with its
  own configuration file.

## Consequences

- A service can be rewritten or scaled without touching the others.
- Changes to shared message schemas require a `schema_version` bump and an ADR.
- Some duplication of boilerplate across services is accepted.
