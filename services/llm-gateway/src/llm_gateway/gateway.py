"""Core of the gateway: mode handling, cache, rate limit, fallback.

Callers always get an answer: if the model is unreachable (or the mode
forbids calling it) the task's template fallback is returned and the
response says so (``source``)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from llm_gateway.cache import AnswerCache, cache_key
from llm_gateway.catalog import ModelConfig, PromptTemplate
from llm_gateway.providers import ProviderError, make_provider
from llm_gateway.settings import GatewaySettings, Mode

log = logging.getLogger("llm_gateway")


class GatewayError(ValueError):
    pass


@dataclass
class Answer:
    content: str
    model: str
    source: str  # model | cache | fallback
    cache_key: str
    latency_ms: float
    error: str | None = None


class Gateway:
    def __init__(
        self,
        settings: GatewaySettings,
        models: dict[str, ModelConfig],
        prompts: dict[str, PromptTemplate],
        cache: AnswerCache,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.mode: Mode = settings.mode
        self.models = models
        self.prompts = prompts
        self.cache = cache
        self.transport = transport
        self._sem = asyncio.Semaphore(settings.limits.max_concurrency)
        self._interval = 60.0 / settings.limits.requests_per_minute
        self._next_slot = 0.0
        self._slot_lock = asyncio.Lock()

    def model(self, name: str | None) -> ModelConfig:
        name = name or self.settings.default_model
        cfg = self.models.get(name)
        if cfg is None:
            raise GatewayError(f"unknown model {name}; configured: {sorted(self.models)}")
        return cfg

    async def _rate_limit(self) -> None:
        async with self._slot_lock:
            now = time.monotonic()
            wait = self._next_slot - now
            self._next_slot = max(now, self._next_slot) + self._interval
        if wait > 0:
            await asyncio.sleep(wait)

    async def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        fallback: str = "",
        task: str | None = None,
    ) -> Answer:
        cfg = self.model(model)
        temp = cfg.temperature if temperature is None else temperature
        tokens = cfg.max_tokens if max_tokens is None else max_tokens
        key = cache_key(cfg.name, messages, temp, tokens)
        started = time.monotonic()

        def answer(content: str, source: str, error: str | None = None) -> Answer:
            ms = (time.monotonic() - started) * 1000
            return Answer(content, cfg.name, source, key, round(ms, 1), error)

        if self.mode == "offline" or cfg.provider == "template":
            return answer(fallback, "fallback")
        if self.mode in ("cached", "replay"):
            hit = self.cache.get(key)
            if hit is not None:
                return answer(hit, "cache")
            if self.mode == "replay":
                return answer(fallback, "fallback", "replay: no cached answer")
        provider = make_provider(cfg.provider, self.transport)
        errors: list[str] = []
        limits = self.settings.limits
        for attempt in range(limits.retries + 1):
            if attempt:
                await asyncio.sleep(limits.retry_backoff_s * 2 ** (attempt - 1))
            async with self._sem:
                await self._rate_limit()
                try:
                    result = await provider.complete(cfg, messages, temp, tokens, fallback)
                    break
                except ProviderError as exc:
                    errors.append(str(exc))
                    log.warning("model call failed (attempt %d): %s", attempt + 1, exc)
        else:
            reason = f"{len(errors)} attempts failed: " + " | ".join(errors)
            return answer(fallback, "fallback", reason)
        request = {"messages": messages, "temperature": temp, "max_tokens": tokens}
        self.cache.put(key, cfg.name, task, request, result.content, result.usage)
        return answer(result.content, "model")

    async def task(
        self, task: str, data: dict[str, Any], model: str | None = None
    ) -> tuple[Answer, str]:
        tpl = self.prompts.get(task)
        if tpl is None:
            raise GatewayError(f"unknown task {task}; available: {sorted(self.prompts)}")
        fallback = tpl.render_fallback(data)
        ans = await self.chat(
            tpl.messages(data),
            model=model,
            temperature=tpl.temperature,
            max_tokens=tpl.max_tokens,
            fallback=fallback,
            task=task,
        )
        if not ans.content.strip():
            ans.content, ans.source = fallback, "fallback"
            ans.error = ans.error or "empty answer"
        return ans, fallback
