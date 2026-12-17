# llm-gateway

Single entry point to the language models used by the agents (v0.6.0).
Agents decide with deterministic logic; the model only writes text
(evidence summaries, readable messages, the RCA report). Every call has a
template fallback, so the system runs without a model.

## Models: one file per model

`config/models/<name>.yaml`:

```yaml
name: glm-4.7-cc
provider: openai              # any OpenAI-compatible /chat/completions endpoint
base_url: http://localhost:8000/v1
base_url_env: LLM_BASE_URL    # optional override
model: glm-4.7-cc             # id sent to the endpoint
api_key_env: OPENAI_API_KEY   # variable holding the key (from .env)
temperature: 0.2
max_tokens: null              # optional cap; null = not sent
timeout_s: 180
```

Reasoning models (GLM 5.x) count thinking tokens in `max_tokens`; a small
cap can leave the answer empty. Length is therefore controlled by the
prompts, not by a token cap. An empty answer is reported as an error and
replaced by the template text; it is not cached.

To switch model, add a file (e.g. copy it as `glm-5.3.yaml`, change `name` and
`model`) and set `LLM_MODEL=glm-5.3` in `.env`, or pass `"model"` in a
request. `offline.yaml` (provider `template`) never calls a model.

## Modes (`LLM_MODE` in `.env`, or `PUT /v1/mode`)

| Mode | Behaviour |
|---|---|
| live | always call the model; store answers in the cache |
| cached | answer from the cache when possible, else call the model (default) |
| replay | cache only; a miss returns the template fallback; no network |
| offline | template fallback only |

The cache (SQLite, Docker volume `llm-cache`) is the replay bundle: record
with `cached` at the office, `make llm-cache-export`, copy
`data/llm-cache.sqlite` to the other machine, `make llm-cache-import` and run
with `LLM_MODE=replay`.

## Tasks (prompt templates, `config/prompts/*.yaml`)

| Task | Used by | Input |
|---|---|---|
| summarize_evidence | domain agents | vendor, domain, question, element, kind, feature, value, evidence |
| render_message | all agents | sender, receiver, performative, content, summary |
| rca_report | coordinator | incident, diagnosis, posterior, belief, answers, actions, timeline |

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness, mode; 503 if the default model has no file |
| GET | `/v1/models` | configured models, default, mode |
| PUT | `/v1/mode` `{"mode": "replay"}` | change mode at runtime |
| GET | `/v1/tasks` | task names |
| POST | `/v1/tasks/{task}` `{"input": {...}, "model": null}` | render the template and answer |
| POST | `/v1/chat` `{"messages": [...]}` | raw chat (cached the same way) |
| GET | `/v1/cache/stats` | entries per model and task |

Responses carry `source`: `model`, `cache` or `fallback` (with `error`).

```bash
make up-dev
curl -s localhost:8100/v1/models
curl -s -X POST localhost:8100/v1/tasks/render_message -H 'Content-Type: application/json' \
  -d '{"input": {"sender": "coordinator", "receiver": "core", "performative": "query-ref",
       "content": {"question": "amf memory-state"}}}'
```

Settings: `config/default.yaml`, overridden by `LLMGW_*` variables
(`LLMGW_MODE`, `LLMGW_DEFAULT_MODEL`, `LLMGW_LIMITS__REQUESTS_PER_MINUTE`).
