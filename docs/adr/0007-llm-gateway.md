# ADR-0007: LLM gateway - text only, with fallback and replay

- Status: accepted
- Date: 2026-11-30

## Context

The agents use a language model (GLM 4.7 on the operator's internal
model-as-a-service endpoint) to read evidence, phrase messages and write the
RCA report. The endpoint is reachable only from the office network, models
change, and the demo must be reproducible on a rented server and on video.

## Decision

- One service, `llm-gateway`, is the only component that talks to a model.
- Models are configuration: one YAML file per model (OpenAI-compatible
  endpoint, model id, name of the API-key variable); adding a model needs no
  code. The key comes from `.env` and is never stored in the repository.
- Prompts are configuration: one YAML file per task with a template
  fallback.
- The model never decides. Diagnosis, question selection and fixes are
  deterministic (ADR to follow with the agents); the model only produces
  text. A missing or failing model degrades the text, not the behaviour.
- Answers are cached (SQLite) by model and exact request. Modes: live,
  cached, replay (cache only), offline (templates only). The cache file is
  the replay bundle.

## Consequences

- Runs are reproducible: the same scenario with a recorded cache produces
  the same messages and report without network access.
- An LLM-driven deliberation mode (v1.1) will need its own ADR, since there
  the model's output changes behaviour.
