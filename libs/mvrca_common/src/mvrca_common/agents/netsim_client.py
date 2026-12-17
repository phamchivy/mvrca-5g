"""HTTP client of the netsim API used by the agents (tier 1, tier 2,
actions). ``transport`` lets tests and the episode harness call the app
in-process (``httpx.ASGITransport``)."""

from __future__ import annotations

from typing import Any

import httpx

from mvrca_common.schemas import ActionRecord, Alarm, KpiSnapshot, TopologySpec


class NetsimError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class NetsimClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        actor: str | None = None,
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {}
        if token:
            headers["X-Domain-Token"] = token
        if actor:
            headers["X-Actor"] = actor
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_s, transport=transport
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, **params: Any) -> Any:
        resp = await self._http.get(path, params=params or None)
        return self._json(resp)

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        resp = await self._http.post(path, json=body)
        return self._json(resp)

    @staticmethod
    def _json(resp: httpx.Response) -> Any:
        if resp.status_code >= 400:
            try:
                detail = str(resp.json().get("detail", resp.text))
            except ValueError:
                detail = resp.text
            raise NetsimError(resp.status_code, detail)
        return resp.json()

    # ----------------------------------------------------------- tier 1
    async def state(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._get("/v1/state")
        return out

    async def topology(self) -> TopologySpec:
        return TopologySpec.model_validate(await self._get("/v1/topology"))

    async def kpis(self) -> KpiSnapshot:
        return KpiSnapshot.model_validate(await self._get("/v1/tier1/kpis"))

    async def alarms(self, active: bool = True) -> list[Alarm]:
        data = await self._get("/v1/tier1/alarms", active=str(active).lower())
        return [Alarm.model_validate(a) for a in data]

    async def action_catalog(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._get("/v1/actions/catalog")
        return out

    async def fault_catalog(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._get("/v1/faults/catalog")
        return out

    # ----------------------------------------------------------- tier 2
    async def tier2_catalog(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._get("/v1/tier2/catalog")
        return out

    async def probe(
        self, domain: str, target: str, kind: str, window_s: float = 300
    ) -> dict[str, Any]:
        body = {"target": target, "kind": kind, "window_s": window_s}
        out: dict[str, Any] = await self._post(f"/v1/tier2/{domain}/probe", body)
        return out

    async def tier2_evidence(self, domain: str, evidence_id: str) -> dict[str, Any]:
        """One evidence item of the domain (content and hash)."""
        out: dict[str, Any] = await self._get(f"/v1/tier2/{domain}/evidence/{evidence_id}")
        return out

    async def snapshot(self, domain: str, target: str) -> dict[str, Any]:
        out: dict[str, Any] = await self._post(f"/v1/tier2/{domain}/snapshot", {"target": target})
        return out

    # ----------------------------------------------------------- actions
    async def action(
        self, domain: str, action: str, targets: list[str], params: dict[str, Any] | None = None
    ) -> ActionRecord:
        body = {"targets": targets, "params": params or {}}
        return ActionRecord.model_validate(await self._post(f"/v1/actions/{domain}/{action}", body))

    async def action_log(self) -> list[ActionRecord]:
        return [ActionRecord.model_validate(a) for a in await self._get("/v1/actions")]

    # --------------------------------------- game master / harness (admin)
    async def pause(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._post("/v1/control/pause", {})
        return out

    async def resume(self) -> dict[str, Any]:
        out: dict[str, Any] = await self._post("/v1/control/resume", {})
        return out

    async def set_speed(self, factor: float) -> dict[str, Any]:
        out: dict[str, Any] = await self._post("/v1/control/speed", {"factor": factor})
        return out

    async def scenarios(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._get("/v1/scenarios")
        return out

    async def start_scenario(
        self, scenario_id: str, seed: int | None = None, modes: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"reset": True, "seed": seed, "modes": modes}
        out: dict[str, Any] = await self._post(f"/v1/scenarios/{scenario_id}/start", body)
        return out

    async def step(self, ticks: int = 1) -> dict[str, Any]:
        out: dict[str, Any] = await self._post("/v1/control/step", {"ticks": ticks})
        return out

    async def faults(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._get("/v1/faults")
        return out

    async def evidence_item(self, evidence_id: str) -> dict[str, Any]:
        """Evidence register entry with content and hash (admin)."""
        out: dict[str, Any] = await self._get(f"/v1/evidence/{evidence_id}")
        return out

    async def destroyed_evidence(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = await self._get("/v1/evidence/destroyed")
        return out
