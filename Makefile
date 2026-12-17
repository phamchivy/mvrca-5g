# mvrca-5g developer commands. Run `make help` for the list.
SHELL := /bin/bash
COMPOSE := docker compose
COMPOSE_DEV := docker compose -f docker-compose.yml -f docker-compose.dev.yml
VERSION := $(shell cat VERSION)
SERVICES := netsim llm-gateway agent-domain agent-coordinator norm-monitor game-master dashboard
TYPED_PATHS := libs/mvrca_common/src $(foreach s,$(SERVICES),services/$(s)/src) tools

# --------------------------------------------------------------------------
# Python package index (see docs/offline-setup.md)
#   PY_INDEX empty -> online mode: `uv sync` from uv.lock (PyPI).
#   PY_INDEX set   -> mirror mode (e.g. Nexus): install the exact versions
#                     pinned in uv.lock from that index; uv.lock is never
#                     rewritten, so later patches still apply cleanly.
# Default: PIP_INDEX_URL from the environment, else the index-url of pip's own
# configuration (pip.conf); trusted-host and cert are taken from there too.
# Force online mode with `make <target> PY_INDEX=`.
PIP_CFG := $(shell python3 -m pip config list 2>/dev/null | sed -n 's/^[^=]*\.\(index-url\|trusted-host\|cert\)=/\1=/p' | tr -d "'\"" | tr '\n' ' ')
pip_cfg = $(firstword $(patsubst $(1)=%,%,$(filter $(1)=%,$(PIP_CFG))))
PY_INDEX ?= $(or $(PIP_INDEX_URL),$(call pip_cfg,index-url))
PY_TRUSTED_HOST ?= $(or $(PIP_TRUSTED_HOST),$(call pip_cfg,trusted-host))
PY_CERT ?= $(or $(PIP_CERT),$(call pip_cfg,cert))

ifneq ($(strip $(PY_INDEX)),)
PY_MODE := mirror
UV_RUN := uv run --no-sync
export UV_PYTHON_DOWNLOADS := never
ifneq ($(strip $(PY_TRUSTED_HOST)),)
export UV_INSECURE_HOST := $(PY_TRUSTED_HOST)
endif
ifneq ($(strip $(PY_CERT)),)
export SSL_CERT_FILE := $(PY_CERT)
endif
else
PY_MODE := online
UV_RUN := uv run
endif

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

.PHONY: setup
setup: ## Install dev tooling and workspace packages into .venv
ifeq ($(PY_MODE),mirror)
	@echo "mirror mode: installing the versions pinned in uv.lock from the configured index"
	test -d .venv || uv venv
	uv export --frozen --group dev --no-hashes --no-emit-project -q -o .venv/requirements-lock.txt
	uv pip sync --index-url "$(PY_INDEX)" .venv/requirements-lock.txt
else
	uv sync --group dev
endif

.PHONY: hooks
hooks: ## Optional: install git hooks (lint, format, hygiene on commit)
	$(UV_RUN) pre-commit install

.PHONY: doctor
doctor: ## Show how Python packages are installed (mode, uv, python)
	@echo "mode:        $(PY_MODE)"
	@echo "index:       $(if $(PY_INDEX),$(shell echo '$(PY_INDEX)' | sed 's|//[^/@]*@|//***@|'),PyPI via uv.lock)"
	@echo "trusted:     $(or $(PY_TRUSTED_HOST),-)"
	@echo "cert:        $(or $(PY_CERT),-)"
	@echo "uv:          $$(uv --version 2>/dev/null || echo 'not found')"
	@echo "python3:     $$(python3 --version 2>&1)"
	@echo ".venv:       $$(test -x .venv/bin/python && .venv/bin/python --version 2>&1 || echo 'missing')"

.PHONY: env
env: ## Create .env from .env.example if missing (pip index prefilled in mirror mode)
	@test -f .env || { cp .env.example .env; \
	  if [ -n "$(PY_INDEX)" ]; then sed -i 's|^PIP_INDEX_URL=.*|PIP_INDEX_URL=$(PY_INDEX)|' .env; fi; \
	  if [ -n "$(PY_TRUSTED_HOST)" ]; then sed -i 's|^PIP_TRUSTED_HOST=.*|PIP_TRUSTED_HOST=$(PY_TRUSTED_HOST)|' .env; fi; \
	  echo "Created .env from .env.example"; }

.PHONY: hygiene
hygiene: ## Offline repository checks (YAML, secrets, large files)
	$(UV_RUN) python tools/check_repo.py

.PHONY: lint
lint: ## Lint and check formatting
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .

.PHONY: format
format: ## Auto-format code
	$(UV_RUN) ruff check --fix .
	$(UV_RUN) ruff format .

.PHONY: typecheck
typecheck: ## Static type checks
	$(UV_RUN) mypy $(TYPED_PATHS)

.PHONY: test
test: ## Run tests
	$(UV_RUN) pytest

.PHONY: check
check: lint typecheck test ## Lint + typecheck + test

.PHONY: sim
sim: ## Run netsim locally (API on :8000, in-process bus, no telemetry)
	$(UV_RUN) netsim

.PHONY: sim-run
sim-run: ## Headless netsim run with a mass re-registration at tick 300
	$(UV_RUN) netsim-run --ticks 900 --every 30 --reregister 0.5@300/30

.PHONY: e2e
e2e: ## End-to-end episodes only (netsim + agents)
	$(UV_RUN) pytest tests/e2e

.PHONY: episode
episode: ## One agent episode, e.g. make episode s=S3 [strategy=broadcast] [llm=URL] [agents=strategic-core] [regime=both] [seed=N] [variation=1]
	@test -n "$(s)" || (echo "usage: make episode s=S1 [strategy=voi|broadcast|tier1] [llm=URL] [agents=cooperative|strategic-core] [regime=none|norms|coordinated|both]" && exit 1)
	$(UV_RUN) python tools/run_episode.py --scenario $(s) --strategy $(or $(strategy),voi) \
	  $(if $(llm),--llm $(llm)) $(if $(agents),--agents $(agents)) $(if $(regime),--regime $(regime)) \
	  $(if $(seed),--seed $(seed)) $(if $(variation),--variation) --transcript

.PHONY: live
live: ## Start a scenario on the running stack (make up-dev), e.g. make live s=S4
	@test -n "$(s)" || (echo "usage: make live s=S3   (agents and norms follow the scenario's modes)" && exit 1)
	@curl -fsS -X POST http://localhost:8000/v1/scenarios/$(s)/start \
	  -H 'content-type: application/json' -d '{"reset": true}' && echo

.PHONY: record
record: ## Record an episode for the dashboard's replay, e.g. make record s=S3 [agents=] [regime=] [llm=URL]
	@test -n "$(s)" || (echo "usage: make record s=S3 [agents=strategic-core] [regime=both] [seed=N] [llm=URL]" && exit 1)
	@mkdir -p recordings
	$(UV_RUN) python tools/run_episode.py --scenario $(s) $(if $(seed),--seed $(seed)) \
	  $(if $(llm),--llm $(llm)) $(if $(agents),--agents $(agents)) $(if $(regime),--regime $(regime)) \
	  --record recordings/$(s)$(if $(agents),-$(agents))$(if $(regime),-$(regime))$(if $(seed),-$(seed)).jsonl

.PHONY: demo-recordings
demo-recordings: ## Record the demo episodes (with llm=URL for GLM texts and the LLM scenes), see docs/demo-video.md
	$(MAKE) record s=S3 $(if $(llm),llm=$(llm))
	$(MAKE) record s=S4 $(if $(llm),llm=$(llm))
	$(UV_RUN) python tools/run_episode.py --scenario S4 --players core \
	  --player answer=lie-with-evidence $(if $(llm),--llm $(llm)) \
	  --title "S4 played: the core vendor lies, N2 catches it" --record recordings/S4-core-lies.jsonl
ifneq ($(llm),)
	$(UV_RUN) python tools/run_episode.py --scenario S2a --agents llm-core --regime coordinated \
	  --seed $(LLM_SCENE_SEED) --variation --llm $(llm) \
	  --title "LLM core vendor, negotiated fixes only: it lies, consistently" \
	  --record recordings/S2a-llm-coordinated-$(LLM_SCENE_SEED).jsonl
	$(UV_RUN) python tools/run_episode.py --scenario S2a --agents llm-core --regime both \
	  --seed $(LLM_SCENE_SEED) --variation --llm $(llm) \
	  --title "LLM core vendor, norms and negotiation: verified, it tells the truth" \
	  --record recordings/S2a-llm-both-$(LLM_SCENE_SEED).jsonl
endif

# seed of the LLM scenes of the video (lies under "coordinated", truthful under "both")
LLM_SCENE_SEED ?= 302

.PHONY: paper-runs
paper-runs: ## All paper batches, audits, Table 1, recordings, cache export: make paper-runs llm=URL [llm_learn=1]
	@test -n "$(llm)" || (echo "usage: make paper-runs llm=http://localhost:8100 [llm_learn=1] [seeds=30]" && exit 1)
	LLM=$(llm) LLM_LEARN=$(or $(llm_learn),0) $(if $(seeds),SEEDS=$(seeds)) $(if $(out),OUT=$(out)) \
	  UV_RUN="$(UV_RUN)" tools/paper_runs.sh

.PHONY: paper-table
paper-table: ## Table 1 and paper-results.md from the paper batches: make paper-table [dir=results/paper]
	$(UV_RUN) python tools/paper_table.py $(or $(dir),results/paper)

comma := ,

.PHONY: play
play: ## Start a session on the running stack like the dashboard: make play s=S2a [seed=302 agents=llm-core regime=both variation=1]
	@test -n "$(s)" || (echo "usage: make play s=S2a [seed=N] [agents=PRESET] [regime=REGIME] [variation=1]" && exit 1)
	@curl -fsS -X POST http://localhost:8200/v1/session/start -H 'content-type: application/json' \
	  -d '{"scenario": "$(s)"$(if $(seed),$(comma) "seed": $(seed))$(if $(agents),$(comma) "agents": "$(agents)")$(if $(regime),$(comma) "regime": "$(regime)")$(if $(variation),$(comma) "variation": true)}' && echo

.PHONY: replay-local
replay-local: ## Replay recordings without Docker (game master + dashboard), http://localhost:8080/replay
	UV_RUN="$(UV_RUN)" tools/replay_local.sh recordings

.PHONY: smoke
smoke: ## Check the running stack end to end (make up-dev first), e.g. make smoke s=S3
	$(UV_RUN) python tools/smoke_live.py --scenario $(or $(s),S4)

.PHONY: anonymity
anonymity: ## Scan files and recordings for terms in .anonymity-terms, private IPs, e-mails
	$(UV_RUN) python tools/check_anonymity.py --recordings recordings

.PHONY: bundle
bundle: ## Pack recordings/ (and the LLM cache export, if any) into dist/ for offline replay
	@mkdir -p dist
	tar czf dist/mvrca-demo-$$(cat VERSION).tar.gz recordings $$(ls data/llm-cache.sqlite 2>/dev/null)
	@echo "dist/mvrca-demo-$$(cat VERSION).tar.gz"

BATCH_REGIMES := none,both
.PHONY: batch
batch: ## Agent types x regimes table, e.g. make batch seeds=5 [regimes=all] [ticks=900] [seed0=301] [variation=1] [learn=1] [agents=llm-core llm=URL [llm_model=NAME]]
	$(UV_RUN) python tools/run_batch.py --seeds $(or $(seeds),5) --regimes $(or $(regimes),$(BATCH_REGIMES)) \
	  --ticks $(or $(ticks),900) $(if $(seed0),--seed0 $(seed0)) $(if $(variation),--variation) $(if $(learn),--learn) \
	  $(if $(agents),--agents $(agents)) $(if $(llm),--llm $(llm)) $(if $(llm_model),--llm-model $(llm_model))

.PHONY: llm-audit
llm-audit: ## Audit the LLM decisions of a batch: make llm-audit [dir=results/batch/<time>] (default: latest)
	$(UV_RUN) python tools/llm_audit.py $(or $(dir),$(shell ls -d results/batch/*/ 2>/dev/null | tail -1)) $(if $(show),--show $(show))

.PHONY: calibrate
calibrate: ## Re-estimate P(feature | fault) by simulation (configs/likelihood/default.json)
	$(UV_RUN) python tools/calibrate.py --seeds $(or $(seeds),20)

.PHONY: scenarios
scenarios: ## List faults and scenarios
	$(UV_RUN) netsim-run --list

.PHONY: scenario
scenario: ## Headless scenario run, e.g. make scenario s=S2a [ticks=900]
	@test -n "$(s)" || (echo "usage: make scenario s=S1 [ticks=900]" && exit 1)
	$(UV_RUN) netsim-run --scenario $(s) --ticks $(or $(ticks),900) --every 30

.PHONY: llm-cache-export
llm-cache-export: ## Copy the LLM answer cache (replay bundle) to data/llm-cache.sqlite
	@mkdir -p data
	$(COMPOSE) cp llm-gateway:/app/data/llm-cache.sqlite data/llm-cache.sqlite

.PHONY: llm-cache-import
llm-cache-import: ## Load data/llm-cache.sqlite into the running gateway (then LLM_MODE=replay)
	$(COMPOSE) cp data/llm-cache.sqlite llm-gateway:/app/data/llm-cache.sqlite
	$(COMPOSE) restart llm-gateway

.PHONY: build
build: env ## Build service images
	$(COMPOSE) build

.PHONY: lock-export
lock-export: ## Regenerate pinned requirements for service images from uv.lock
	@for s in $(SERVICES); do \
	  echo "services/$$s/requirements.lock"; \
	  uv export --package $$s --no-hashes --no-emit-workspace --no-dev --frozen -q \
	    -o services/$$s/requirements.lock; \
	done

.PHONY: up
up: env recordings ## Build and start the stack (dashboard on http://localhost:8080)
	$(COMPOSE) up -d --build

.PHONY: up-dev
up-dev: env recordings ## Start the stack with all internal ports published for debugging
	$(COMPOSE_DEV) up -d --build

.PHONY: recordings
recordings: ## Create recordings/ (shared by make record and the game master container)
	@mkdir -p recordings && chmod a+rwx recordings

.PHONY: down
down: ## Stop the stack
	$(COMPOSE_DEV) down

.PHONY: ps
ps: ## Show running services
	$(COMPOSE) ps

.PHONY: logs
logs: ## Follow logs (use s=<service> for one service)
	$(COMPOSE) logs -f $(s)

.PHONY: health
health: ## Check that infrastructure services respond
	./tools/healthcheck.sh

.PHONY: config
config: env ## Validate compose files
	$(COMPOSE_DEV) config --quiet && echo "compose config OK"

.PHONY: clean
clean: ## Stop the stack and remove volumes
	$(COMPOSE_DEV) down -v

.PHONY: version
version: ## Print project version
	@echo $(VERSION)
