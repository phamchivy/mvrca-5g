# ADR-0003: Redis Streams as message bus, with an in-process alternative

- Status: accepted
- Date: 2026-11-30

## Context

Agents must run as separate processes in the demo (to be a genuine
distributed multi-agent system) and every message must be replayable on the
dashboard. During development, starting containers for every change is slow.

## Decision

- A `MessageBus` interface with two implementations: in-process
  (`asyncio.Queue`) and Redis Streams.
- Redis Streams rather than Pub/Sub, because streams persist messages and
  support consumer groups and replay.
- The backend is selected with `BUS_BACKEND=memory|redis`.

## Consequences

- Agent code is identical in both modes.
- Redis must not evict stream data (`maxmemory-policy noeviction`); streams
  are trimmed explicitly.
