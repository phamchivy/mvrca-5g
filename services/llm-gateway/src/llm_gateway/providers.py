"""Model providers. ``openai``: any OpenAI-compatible ``/chat/completions``
endpoint (GLM, Claude or GPT behind a model-as-a-service gateway).
``template``: no model; the caller's fallback text is the answer."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from llm_gateway.catalog import ModelConfig

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class Completion:
    content: str
    usage: dict[str, Any] = field(default_factory=dict)


class ProviderError(RuntimeError):
    pass


class Provider(Protocol):
    async def complete(
        self,
        model: ModelConfig,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        fallback: str,
    ) -> Completion: ...


class TemplateProvider:
    async def complete(
        self,
        model: ModelConfig,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        fallback: str,
    ) -> Completion:
        return Completion(content=fallback)


class OpenAICompatibleProvider:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport

    async def complete(
        self,
        model: ModelConfig,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        fallback: str,
    ) -> Completion:
        base = model.resolved_base_url().rstrip("/")
        if not base:
            raise ProviderError(f"model {model.name}: no base_url")
        headers = {"Content-Type": "application/json"}
        key = model.api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body: dict[str, Any] = {
            "model": model.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        try:
            async with httpx.AsyncClient(
                timeout=model.timeout_s, transport=self.transport
            ) as client:
                resp = await client.post(f"{base}/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"{model.name}: {exc.__class__.__name__}: {exc}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"{model.name}: HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{model.name}: unexpected response: {resp.text[:200]}") from exc
        content = _THINK.sub("", content).strip()
        if not content:
            reason = choice.get("finish_reason")
            raise ProviderError(f"{model.name}: empty content (finish_reason={reason})")
        return Completion(content=content, usage=dict(data.get("usage") or {}))


def make_provider(kind: str, transport: httpx.AsyncBaseTransport | None = None) -> Provider:
    if kind == "template":
        return TemplateProvider()
    return OpenAICompatibleProvider(transport)
