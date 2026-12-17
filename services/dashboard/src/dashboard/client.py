"""Async client of the game master API."""

from __future__ import annotations

from typing import Any

import httpx


class GameMasterError(RuntimeError):
    pass


class GameMasterClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=10.0, transport=transport)

    async def close(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        try:
            resp = await self._http.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise GameMasterError(f"game master unreachable: {exc}") from exc
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise GameMasterError(str(detail))
        return resp.json()

    async def catalog(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("GET", "/v1/catalog")
        return out

    async def state(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("GET", "/v1/state")
        return out

    async def start(self, **body: Any) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("POST", "/v1/session/start", json=body)
        return out

    async def control(self, action: str) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("POST", f"/v1/control/{action}")
        return out

    async def speed(self, factor: float) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("POST", "/v1/control/speed", json={"factor": factor})
        return out

    async def live_events(self, since: int) -> dict[str, Any]:
        out: dict[str, Any] = await self._call(
            "GET", "/v1/live/events", params={"since": since, "limit": 5000}
        )
        return out

    async def decisions(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("GET", "/v1/decisions")
        return out

    async def decide(self, decision_id: str, choice: str) -> dict[str, Any]:
        out: dict[str, Any] = await self._call(
            "POST", f"/v1/decisions/{decision_id}", json={"choice": choice}
        )
        return out

    async def recordings(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._call("GET", "/v1/recordings")
        return out

    async def recording(self, name: str) -> dict[str, Any]:
        out: dict[str, Any] = await self._call("GET", f"/v1/recordings/{name}")
        return out
