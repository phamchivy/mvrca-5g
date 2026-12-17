"""Configuration loading.

Resolution order (later wins), see ADR-0002:

1. ``<config_dir>/default.yaml``
2. ``<config_dir>/<MVRCA_ENV>.yaml`` if it exists (e.g. ``demo.yaml``)
3. environment variables ``<PREFIX>_<SECTION>__<KEY>=value``
   (``__`` separates nesting levels; values are parsed as YAML scalars)

System-wide definitions (topology, faults, ...) live in the repository
``configs/`` folder, located with :func:`configs_dir`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open() as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level must be a mapping")
    return data


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def env_overrides(prefix: str, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Turn ``PREFIX_A__B=1`` into ``{"a": {"b": 1}}`` (keys lower-cased)."""
    env = os.environ if environ is None else environ
    head = prefix.upper().rstrip("_") + "_"
    result: dict[str, Any] = {}
    for name, raw in env.items():
        if not name.startswith(head):
            continue
        path = [p.lower() for p in name[len(head) :].split("__") if p]
        if not path:
            continue
        value = yaml.safe_load(raw) if raw != "" else ""
        node = result
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value
    return result


def configs_dir() -> Path:
    """Location of the repository-level ``configs/`` folder."""
    env = os.environ.get("MVRCA_CONFIGS_DIR")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "configs"
        if (candidate / "README.md").exists():
            return candidate
    return Path.cwd() / "configs"


def load_settings(
    model: type[T],
    config_dir: Path,
    env_prefix: str,
    environ: Mapping[str, str] | None = None,
) -> T:
    env = os.environ if environ is None else environ
    data: dict[str, Any] = {}
    default = config_dir / "default.yaml"
    if default.exists():
        data = load_yaml(default)
    profile = env.get("MVRCA_ENV")
    if profile:
        profile_file = config_dir / f"{profile}.yaml"
        if profile_file.exists():
            data = deep_merge(data, load_yaml(profile_file))
    data = deep_merge(data, env_overrides(env_prefix, env))
    return model.model_validate(data)
