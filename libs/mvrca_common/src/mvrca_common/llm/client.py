"""Async client of the llm-gateway.

Agents never depend on the LLM to decide: they pass a template text that is
used when the gateway is not configured or does not answer in time.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger("mvrca.llm")


@dataclass
class LlmResult:
    text: str
    source: str  # model | cache | fallback | local
    model: str | None = None
    error: str | None = None


class LlmClient:
    def __init__(
        self,
        base_url: str | None,
        timeout_s: float = 600.0,  # the gateway retries a failed model call
        model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/") if base_url else None
        self.timeout_s = timeout_s
        self.model = model
        self.transport = transport

    @property
    def enabled(self) -> bool:
        return self.base_url is not None

    async def task(self, task: str, data: dict[str, Any], fallback: str) -> LlmResult:
        if self.base_url is None:
            return LlmResult(fallback, "local")
        body: dict[str, Any] = {"input": data}
        if self.model:
            body["model"] = self.model
        out: dict[str, Any] = {}
        for attempt in range(2):  # one retry when the gateway cannot be reached
            try:
                async with httpx.AsyncClient(
                    base_url=self.base_url, timeout=self.timeout_s, transport=self.transport
                ) as client:
                    resp = await client.post(f"/v1/tasks/{task}", json=body)
                    resp.raise_for_status()
                    out = resp.json()
                break
            except (httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                reason = f"{exc.__class__.__name__}: {exc}".strip()
                if attempt == 0:
                    log.warning("llm-gateway task %s: %s; retrying", task, reason)
                    await asyncio.sleep(1.0)
                    continue
                return LlmResult(fallback, "local", error=reason)
            except (httpx.HTTPError, ValueError) as exc:
                reason = f"{exc.__class__.__name__}: {exc}".strip()
                log.warning("llm-gateway task %s failed: %s", task, reason)
                return LlmResult(fallback, "local", error=reason)
        text = str(out.get("text") or "").strip() or fallback
        return LlmResult(text, str(out.get("source", "model")), out.get("model"), out.get("error"))
