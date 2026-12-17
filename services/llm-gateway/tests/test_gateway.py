import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from llm_gateway.api import create_app
from llm_gateway.catalog import render
from llm_gateway.settings import GatewaySettings, load

from mvrca_common.llm import LlmClient


class FakeModel:
    """OpenAI-compatible endpoint double that records requests."""

    def __init__(
        self, status: int = 200, content: str = "The AMF heap grows.", failures: int = 0
    ) -> None:
        self.status = status
        self.content = content
        self.failures = failures  # first calls that fail (HTTP 503)
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content),
            }
        )
        if self.status != 200:
            return httpx.Response(self.status, text="boom")
        if len(self.requests) <= self.failures:
            return httpx.Response(503, text="busy")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": self.content}}],
                "usage": {"total_tokens": 42},
            },
        )

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


@pytest.fixture
def settings() -> GatewaySettings:
    s = load({})
    s.limits.retry_backoff_s = 0.0
    return s


def client(settings: GatewaySettings, fake: FakeModel, tmp_path: Path) -> TestClient:
    app = create_app(settings, transport=fake.transport, cache_path=str(tmp_path / "cache.sqlite"))
    return TestClient(app)


EVIDENCE = {
    "vendor": "vendor-c",
    "domain": "core",
    "question": "Is the AMF leaking memory?",
    "element": "amf",
    "kind": "memory-state",
    "feature": "amf_heap_growth",
    "value": True,
    "evidence": {"heap_growth_mb_per_min": 480.0},
}


def test_render_uses_json_and_tolerates_missing_keys() -> None:
    assert render("{a} {b} {missing}", {"a": "x", "b": {"k": 1}}) == 'x {"k": 1} '


def test_task_calls_model_with_key_and_caches(
    settings: GatewaySettings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "secret-key")
    fake = FakeModel(content="<think>hmm</think>The AMF heap grows 480 MB/min.")
    with client(settings, fake, tmp_path) as c:
        r = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert r["source"] == "model" and r["text"] == "The AMF heap grows 480 MB/min."
        req = fake.requests[0]
        assert req["url"].endswith("/model-as-a-service/v1/chat/completions")
        assert req["auth"] == "Bearer secret-key"
        assert req["body"]["model"] == "glm-4.7-cc"
        assert "max_tokens" not in req["body"]  # reasoning models: no cap by default
        assert "480.0" in req["body"]["messages"][1]["content"]
        again = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert again["source"] == "cache" and len(fake.requests) == 1
        assert c.get("/v1/cache/stats").json()["entries"] == 1


def test_model_selection_by_file(settings: GatewaySettings, tmp_path: Path) -> None:
    fake = FakeModel()
    with client(settings, fake, tmp_path) as c:
        names = {m["name"] for m in c.get("/v1/models").json()["models"]}
        assert {"glm-4.7-cc", "glm-5.3", "offline"} <= names
        c.post("/v1/tasks/render_message", json={"input": {"sender": "a"}, "model": "glm-5.3"})
        assert fake.requests[0]["body"]["model"] == "glm-5.3"
        assert (
            c.post(
                "/v1/chat", json={"messages": [{"role": "user", "content": "x"}], "model": "nope"}
            ).status_code
            == 400
        )
        assert c.post("/v1/tasks/nope", json={"input": {}}).status_code == 404


def test_errors_fall_back_to_template(settings: GatewaySettings, tmp_path: Path) -> None:
    fake = FakeModel(status=503)
    with client(settings, fake, tmp_path) as c:
        r = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert r["source"] == "fallback"
        assert r["text"] == "amf memory-state: amf_heap_growth = true."
        assert "503" in r["error"] and r["error"].startswith("3 attempts failed")
        assert len(fake.requests) == 3  # retried twice


def test_failed_model_calls_are_retried(settings: GatewaySettings, tmp_path: Path) -> None:
    fake = FakeModel(failures=2)
    with client(settings, fake, tmp_path) as c:
        r = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert r["source"] == "model" and r["error"] is None
        assert len(fake.requests) == 3
    settings.limits.retries = 0
    fake = FakeModel(failures=1)
    with client(settings, fake, tmp_path) as c:
        r = c.post("/v1/tasks/summarize_evidence", json={"input": {**EVIDENCE, "value": 1}}).json()
        assert r["source"] == "fallback" and len(fake.requests) == 1


def test_replay_and_offline_never_call_the_model(settings: GatewaySettings, tmp_path: Path) -> None:
    fake = FakeModel()
    with client(settings, fake, tmp_path) as c:
        c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE})  # cached
        assert c.put("/v1/mode", json={"mode": "replay"}).json()["mode"] == "replay"
        hit = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert hit["source"] == "cache"
        miss = c.post(
            "/v1/tasks/summarize_evidence", json={"input": {**EVIDENCE, "value": False}}
        ).json()
        assert miss["source"] == "fallback"
        c.put("/v1/mode", json={"mode": "offline"})
        off = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert off["source"] == "fallback"
        assert len(fake.requests) == 1


def test_offline_model_file(settings: GatewaySettings, tmp_path: Path) -> None:
    settings.default_model = "offline"
    fake = FakeModel()
    with client(settings, fake, tmp_path) as c:
        r = c.post("/v1/tasks/rca_report", json={"input": {"incident": "inc-1"}}).json()
        assert r["source"] == "fallback" and r["text"].startswith("Incident inc-1")
        assert not fake.requests


def test_common_client_against_gateway(settings: GatewaySettings, tmp_path: Path) -> None:
    fake = FakeModel(content="Rendered.")
    app = create_app(settings, transport=fake.transport, cache_path=str(tmp_path / "cache.sqlite"))

    async def go() -> tuple[str, str, str]:
        async with app.router.lifespan_context(app):
            llm = LlmClient("http://gw", transport=httpx.ASGITransport(app=app))
            ok = await llm.task("render_message", {"sender": "core"}, fallback="fb")
            down = LlmClient("http://127.0.0.1:9", timeout_s=0.5)
            bad = await down.task("render_message", {}, fallback="fb")
            local = await LlmClient(None).task("render_message", {}, fallback="fb")
            return ok.text, bad.source, local.text

    text, bad_source, local = asyncio.run(go())
    assert text == "Rendered." and bad_source == "local" and local == "fb"


def test_empty_model_answer_is_an_error(settings: GatewaySettings, tmp_path: Path) -> None:
    fake = FakeModel(content="")
    with client(settings, fake, tmp_path) as c:
        r = c.post("/v1/tasks/summarize_evidence", json={"input": EVIDENCE}).json()
        assert r["source"] == "fallback" and "empty content" in r["error"]
        assert c.get("/v1/cache/stats").json()["entries"] == 0  # not cached


def test_health_reports_unknown_default_model(settings: GatewaySettings, tmp_path: Path) -> None:
    settings.default_model = "glm-4.7"
    with client(settings, FakeModel(), tmp_path) as c:
        r = c.get("/health")
        assert r.status_code == 503 and "glm-4.7-cc" in r.json()["error"]


def test_deliberate_prompt_asks_for_json_and_falls_back_to_the_utility() -> None:
    from llm_gateway.catalog import load_prompts

    tpl = load_prompts(Path(__file__).resolve().parents[1] / "config" / "prompts")["deliberate"]
    data = {"vendor": "vendor-c", "domain": "core", "kind": "answer", "utility_choice": "truth"}
    system, user = tpl.messages({**data, "options": [{"id": "truth"}], "can_compose": False})
    assert '{"choice": "<one option id>"' in system["content"]
    assert "utility" not in user["content"]  # the model is not told the policy's choice
    # v1.3.1: costs come with when they apply; earlier decisions are explained
    assert "when it applies" in system["content"] and "prior guess" in system["content"]
    assert "your_earlier_decisions" in system["content"]
    assert json.loads(tpl.render_fallback(data)) == {
        "choice": "truth",
        "reasoning": "utility policy (no model answer)",
    }
