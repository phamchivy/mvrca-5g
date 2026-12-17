# ADR-0002: Configuration layering and secrets

- Status: accepted
- Date: 2026-11-30

## Context

Services run both in-process (development) and in containers (demo, remote
server). Settings must be reproducible and secrets (LLM API key) must never
be committed.

## Decision

Configuration is resolved in this order (later wins):

1. `services/<name>/config/default.yaml` (committed defaults)
2. Optional profile file selected by `MVRCA_ENV` (e.g. `demo.yaml`)
3. Environment variables with a service prefix (e.g. `NETSIM_TICK_MS`)
4. Secrets only from `.env` / the container environment

System-wide definitions (topology, faults, actions, scenarios, norms) live in
`configs/` and are mounted read-only into the services that need them.

## Consequences

- The same image runs in every environment.
- `.env.example` documents every variable; `.env` is git-ignored.
