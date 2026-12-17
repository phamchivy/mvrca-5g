"""REST API of the LLM gateway."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from llm_gateway import __version__
from llm_gateway.cache import AnswerCache
from llm_gateway.catalog import load_models, load_prompts
from llm_gateway.gateway import Answer, Gateway, GatewayError
from llm_gateway.settings import GatewaySettings, Mode, default_config_dir
from llm_gateway.settings import load as load_settings
from mvrca_common.telemetry import setup_logging

log = logging.getLogger("llm_gateway.api")


class ChatRequest(BaseModel):
    messages: list[dict[str, str]] = Field(min_length=1)
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=8192)


class TaskRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    model: str | None = None


class AnswerResponse(BaseModel):
    text: str
    model: str
    source: str
    cache_key: str
    latency_ms: float
    error: str | None = None
    task: str | None = None


class ModeRequest(BaseModel):
    mode: Mode


def _response(ans: Answer, task: str | None = None) -> AnswerResponse:
    return AnswerResponse(
        text=ans.content,
        model=ans.model,
        source=ans.source,
        cache_key=ans.cache_key,
        latency_ms=ans.latency_ms,
        error=ans.error,
        task=task,
    )


def create_app(
    settings: GatewaySettings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    cache_path: str | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    config_dir = default_config_dir()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logging("llm-gateway", cfg.log_level)
        models = load_models(config_dir / cfg.models_dir)
        prompts = load_prompts(config_dir / cfg.prompts_dir)
        cache = AnswerCache(cache_path or cfg.cache.path)
        app.state.gateway = Gateway(cfg, models, prompts, cache, transport)
        if cfg.default_model not in models:
            log.error(
                "default model %r is not configured (models: %s); set LLM_MODEL in .env",
                cfg.default_model,
                sorted(models),
            )
        log.info(
            "llm-gateway %s started (mode=%s, default model=%s, models=%s)",
            __version__,
            cfg.mode,
            cfg.default_model,
            sorted(models),
        )
        try:
            yield
        finally:
            cache.close()

    app = FastAPI(title="llm-gateway", version=__version__, lifespan=lifespan)

    def gw() -> Gateway:
        gateway: Gateway = app.state.gateway
        return gateway

    @app.get("/health")
    async def health() -> JSONResponse:
        g = gw()
        ok = g.settings.default_model in g.models
        body = {
            "status": "ok" if ok else "error",
            "version": __version__,
            "mode": g.mode,
            "default_model": g.settings.default_model,
        }
        if not ok:
            body["error"] = f"default model not configured; available: {sorted(g.models)}"
        return JSONResponse(body, status_code=200 if ok else 503)

    @app.get("/v1/models")
    async def models() -> dict[str, Any]:
        g = gw()
        return {
            "default": g.settings.default_model,
            "mode": g.mode,
            "models": [
                {"name": m.name, "provider": m.provider, "model": m.model}
                for m in g.models.values()
            ],
        }

    @app.put("/v1/mode")
    async def set_mode(req: ModeRequest) -> dict[str, Any]:
        gw().mode = req.mode
        log.info("mode set to %s", req.mode)
        return {"mode": req.mode}

    @app.get("/v1/tasks")
    async def tasks() -> list[str]:
        return sorted(gw().prompts)

    @app.post("/v1/chat", response_model=AnswerResponse)
    async def chat(req: ChatRequest) -> AnswerResponse:
        try:
            ans = await gw().chat(req.messages, req.model, req.temperature, req.max_tokens)
        except GatewayError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _response(ans)

    @app.post("/v1/tasks/{task}", response_model=AnswerResponse)
    async def run_task(task: str, req: TaskRequest) -> AnswerResponse:
        try:
            ans, _ = await gw().task(task, req.input, req.model)
        except GatewayError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _response(ans, task)

    @app.get("/v1/cache/stats")
    async def cache_stats() -> dict[str, Any]:
        return {"mode": gw().mode, **gw().cache.stats()}

    return app
