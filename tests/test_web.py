from __future__ import annotations

from pathlib import Path

from gate_wheel.engine import TimeWheelEngine
from gate_wheel.loader import load_bundle
from gate_wheel.storage import StateStore
from gate_wheel.web import create_app


def prepare_db(workspace: Path) -> None:
    config, events = load_bundle(
        workspace / "wheel_spec.json", workspace / "event_stream.json"
    )
    with StateStore.open(workspace / "state.db", config) as store:
        TimeWheelEngine(store, config, events).run()


def test_dashboard_and_json_api(sample_workspace: Path) -> None:
    prepare_db(sample_workspace)
    app = create_app(sample_workspace / "state.db")
    client = app.test_client()

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "闸站遥测延迟投递".encode("utf-8") in dashboard.data
    assert "ALM-0003".encode("utf-8") in dashboard.data

    summary = client.get("/api/summary")
    assert summary.status_code == 200
    payload = summary.get_json()
    assert payload["verification"]["ok"] is True
    assert payload["summary"]["deliveries"] == 6

    step = client.get("/api/steps/6")
    assert step.status_code == 200
    assert step.get_json()["traversed_slots"] == [2, 3, 4, 5, 6, 7, 0, 1]

    assert client.get("/api/messages").status_code == 200
    assert client.get("/api/trace").status_code == 200
    assert client.get("/healthz").get_json() == {"ok": True}

