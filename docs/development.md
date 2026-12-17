# Development workflow

## Setup

```bash
make setup        # dev tooling and workspace packages into .venv
make hooks        # optional: git hooks (same checks as make check)
make doctor       # how packages are installed (online / mirror mode)
make check        # lint + typecheck + tests
make up           # start the stack (Grafana on :3000)
make up-dev       # same, with internal ports on 127.0.0.1
make health       # infrastructure health check
make down         # stop
```

## Applying release patches

Releases are delivered as `git format-patch` series under
`patches/vX.Y.Z/`. On a repository that already contains the previous
release:

```bash
git am patches/vX.Y.Z/*.patch
git tag -a vX.Y.Z -m "vX.Y.Z"
make check
```

If a patch fails: `git am --abort`, report the error, apply the corrected
series.

## Commits and releases

- Conventional Commits: `feat(scope): ...`, `fix(scope): ...`, `docs: ...`,
  `chore: ...`, `test: ...`, `refactor: ...`.
  Scopes: `common`, `netsim`, `agent-domain`, `agent-coordinator`,
  `norm-monitor`, `llm-gateway`, `game-master`, `dashboard`, `deploy`, `tools`.
- Every release ends with `chore(release): vX.Y.Z`, which updates `VERSION`
  and moves the `[Unreleased]` entries of `CHANGELOG.md` under the new version.
- Semantic Versioning: `0.x.0` development milestones, `1.0.0` demo release,
  patch versions for fixes.

## Adding a service

1. `services/<name>/` with `pyproject.toml`, `Dockerfile`,
   `config/default.yaml`, `.env.example`, `src/<package>/`, `tests/`.
2. Depend on `mvrca_common` only; no imports from other services.
3. Expose `/health`; emit logs, metrics and traces through `mvrca_common.telemetry`.
4. Add the service to `docker-compose.yml` and document it in
   `docs/architecture.md`.
