# Running on a machine without internet access

The stack needs three kinds of downloads. On an isolated network, point each
of them to the internal mirrors.

| What | Normally from | Setting |
|---|---|---|
| Python packages for development (`make setup`) | PyPI | detected from pip's configuration (see below) |
| Python packages for image builds | PyPI | `PIP_INDEX_URL` (and `PIP_TRUSTED_HOST`) in `.env` |
| Container images | Docker Hub | `IMAGE_REGISTRY` in `.env` (prefix, with trailing slash), or pull and re-tag images manually |
| Git hooks | — | hooks are local (`.pre-commit-config.yaml`), nothing is downloaded |

## Python packages (`make setup`)

uv does not read pip's configuration, and `uv.lock` records PyPI download
URLs. The Makefile therefore has two modes (`make doctor` shows which one is
active):

- **online**: `uv sync` from `uv.lock`.
- **mirror**: chosen automatically when `PIP_INDEX_URL` is set or pip has an
  `index-url` (`pip config list`). `make setup` exports the versions pinned
  in `uv.lock` (`uv export`) and installs exactly those from the mirror into
  `.venv` (`uv pip sync`). `trusted-host` and `cert` from pip's
  configuration are passed on to uv. Other targets use `uv run --no-sync`,
  so uv never re-resolves and **`uv.lock` is never rewritten**; later patches
  keep applying cleanly with `git am`.

Override the detection with `make setup PY_INDEX=<url>`, or force online
mode with `make setup PY_INDEX=`. Run `make setup` again after applying
patches that change dependencies.

Do not run `uv sync`, `uv lock` or plain `uv run` on the mirror machine: they
re-resolve against PyPI or rewrite `uv.lock`. If `uv.lock` shows up as
modified in `git status`, restore it with `git checkout uv.lock` before the
next `git am`.

Python 3.11 or newer must already be installed (`UV_PYTHON_DOWNLOADS=never`
in mirror mode).

## Container images

- With a Harbor proxy, official Docker Hub images (redis, …) may need the
  `library/` path segment. If the prefix does not fit every image, pull each
  image from the mirror and re-tag it to the name used in
  `docker-compose.yml`, e.g.
  `docker pull <harbor>/library/redis:7.4-alpine && docker tag <harbor>/library/redis:7.4-alpine redis:7.4-alpine`.
- Service images are built `FROM ${IMAGE_REGISTRY}python:3.12-slim`; the
  mirror (or a re-tagged local image) must provide it.
- The dashboard image (v0.9.0) installs NiceGUI and its dependencies
  (`services/dashboard/requirements.lock`, about 100 packages, including
  `uvloop`, `httptools`, `watchfiles` wheels for Linux); `make setup` needs
  them too. The mirror must proxy PyPI for these.
- A replay needs neither the LLM endpoint nor netsim: `make replay-local`
  runs the game master (recordings only) and the dashboard from `.venv`.

## Other notes

- Git hooks are optional and no longer installed by `make setup`; run
  `make hooks` to install them (`make check` runs the same checks). Do not
  edit tracked files such as the Makefile locally: `git am` refuses patches
  that touch locally modified files.
- LLM access (from v0.6.0): record responses with `LLM_MODE=live` where the
  provider is reachable, then use `LLM_MODE=replay` elsewhere.
