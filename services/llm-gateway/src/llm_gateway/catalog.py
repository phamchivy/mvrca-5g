"""Model configurations (one YAML file per model) and prompt templates (one
YAML file per task)."""

from __future__ import annotations

import json
import os
import string
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from mvrca_common.config import load_yaml


class ModelConfig(BaseModel):
    name: str
    provider: Literal["openai", "template"] = "openai"
    base_url: str = ""
    base_url_env: str | None = None
    model: str = ""
    api_key_env: str | None = None
    temperature: float = 0.2
    max_tokens: int | None = None  # None: not sent (reasoning models count thinking tokens)
    timeout_s: float = Field(default=180, gt=0)

    def resolved_base_url(self) -> str:
        if self.base_url_env and os.environ.get(self.base_url_env):
            return os.environ[self.base_url_env]
        return self.base_url

    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) if self.api_key_env else None


class PromptTemplate(BaseModel):
    task: str
    system: str = ""
    user: str
    fallback: str = ""
    max_tokens: int | None = None
    temperature: float | None = None

    def messages(self, data: dict[str, Any]) -> list[dict[str, str]]:
        msgs = []
        if self.system:
            msgs.append({"role": "system", "content": render(self.system, data).strip()})
        msgs.append({"role": "user", "content": render(self.user, data).strip()})
        return msgs

    def render_fallback(self, data: dict[str, Any]) -> str:
        return render(self.fallback, data).strip()


class _Values(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return ""


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def render(template: str, data: dict[str, Any]) -> str:
    """``str.format`` with JSON for non-string values and empty missing keys."""
    values = _Values({k: _text(v) for k, v in data.items()})
    return string.Formatter().vformat(template, (), values)


def load_models(directory: Path) -> dict[str, ModelConfig]:
    models: dict[str, ModelConfig] = {}
    for path in sorted(directory.glob("*.yaml")):
        cfg = ModelConfig.model_validate(load_yaml(path))
        models[cfg.name] = cfg
    return models


def load_prompts(directory: Path) -> dict[str, PromptTemplate]:
    prompts: dict[str, PromptTemplate] = {}
    for path in sorted(directory.glob("*.yaml")):
        tpl = PromptTemplate.model_validate(load_yaml(path))
        prompts[tpl.task] = tpl
    return prompts
