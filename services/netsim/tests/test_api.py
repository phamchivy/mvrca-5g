from fastapi.testclient import TestClient
from netsim.api import create_app
from netsim.settings import NetsimSettings

from mvrca_common.schemas import KpiSnapshot


def test_api_flow(settings: NetsimSettings) -> None:
    app = create_app(settings, start_loop=False)
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/v1/tier1/kpis").status_code == 409

        r = client.post("/v1/control/step", json={"ticks": 20})
        assert r.status_code == 200
        assert r.json()["tick"] == 20

        snap = KpiSnapshot.model_validate(client.get("/v1/tier1/kpis").json())
        assert snap.tick == 20
        assert {"amf", "smf", "ausf", "gnb-1"} <= set(snap.nfs)

        topo = client.get("/v1/topology").json()
        assert {d["name"] for d in topo["domains"]} == {"ran", "transport", "core", "subdata"}

        hist = client.get("/v1/tier1/kpis/history", params={"seconds": 10}).json()
        assert len(hist) == 10

        assert (
            client.post("/v1/control/load", json={"multiplier": 2}).json()["load_multiplier"] == 2
        )
        r = client.post("/v1/control/reregister", json={"fraction": 0.5, "window_s": 10})
        assert r.json()["ues"] > 0
        client.post("/v1/control/step", json={"ticks": 30})
        assert client.get("/v1/tier1/alarms").status_code == 200

        metrics = client.get("/metrics/").text
        assert "netsim_kpi_success_ratio" in metrics


def test_step_requires_pause(settings: NetsimSettings) -> None:
    settings.sim.autostart = True
    app = create_app(settings, start_loop=False)
    with TestClient(app) as client:
        assert client.post("/v1/control/step", json={"ticks": 1}).status_code == 409
        client.post("/v1/control/pause")
        assert client.post("/v1/control/step", json={"ticks": 1}).status_code == 200


def test_fault_and_scenario_endpoints(settings: NetsimSettings) -> None:
    app = create_app(settings, start_loop=False)
    with TestClient(app) as client:
        catalog = {f["id"] for f in client.get("/v1/faults/catalog").json()}
        assert {"F1", "F2", "F3", "F6", "C1", "C2"} <= catalog

        assert client.post("/v1/faults", json={"fault": "F9"}).status_code == 400
        assert (
            client.post("/v1/faults", json={"fault": "F1", "targets": ["n2-gnb-1"]}).status_code
            == 400
        )
        r = client.post("/v1/faults", json={"fault": "F3"})
        assert r.status_code == 201
        iid = r.json()["instance_id"]
        assert [f["instance_id"] for f in client.get("/v1/faults?active=true").json()] == [iid]
        assert client.delete(f"/v1/faults/{iid}").json()["cleared_by"] == "admin"
        assert client.get("/v1/faults?active=true").json() == []

        assert {s["scenario_id"] for s in client.get("/v1/scenarios").json()} >= {"S1", "S2a"}
        assert client.get("/v1/scenarios/current").status_code == 404
        r = client.post("/v1/scenarios/S1/start", json={})
        assert r.status_code == 200
        status = r.json()
        assert status["seed"] == 101 and status["elapsed_s"] == 0
        assert status["pending"][0]["fault"] == "F3"
        assert client.get("/v1/state").json()["scenario"] == "S1"
        client.post("/v1/control/step", json={"ticks": 130})
        status = client.get("/v1/scenarios/current").json()
        assert status["fired"][0]["fault"] == "F3" and not status["pending"]
        assert client.post("/v1/scenarios/S9/start", json={}).status_code == 404

        state = client.post("/v1/control/reset", json={"seed": 7}).json()
        assert state["tick"] == 0 and state["seed"] == 7 and state["scenario"] is None
