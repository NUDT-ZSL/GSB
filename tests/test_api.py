from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


ROOT = Path(__file__).resolve().parents[1]


def _write_config(path: Path, version: str, extra: dict | None = None) -> Path:
    with open(ROOT / "data/config.json", "r", encoding="utf-8") as handle:
        config = json.load(handle)
    config["ledger_version"] = version
    if extra:
        config.update(extra)
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def test_api_query_and_restart_reuse(tmp_path):
    config_path = _write_config(tmp_path / "config.json", "api-v1")
    db_path = tmp_path / "ledger.db"
    app = create_app(config_path, database_path=db_path)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        lease_response = client.get(
            "/api/v1/leases",
            params={
                "replica_id": "scanner-a-long-01",
                "from_tick": 7,
                "to_tick": 20,
            },
        )
        assert lease_response.status_code == 200
        payload = lease_response.json()
        kinds = {event["type"] for event in payload["events"]}
        assert {"LEASE_EXPIRED", "LEASE_EVICTED", "REQUEUE_INSERTED"} <= kinds
        util = client.get(
            "/api/v1/devices/shared-infer-0/utilization",
            params={"from_tick": 9, "to_tick": 9},
        )
        assert util.status_code == 200
        assert util.json()["rows"][0]["occupied_time_slices"] == 10
        report = client.get("/api/v1/reports/idle-backlog").json()
        assert report["recomputable_from_event_ledger"] is True
        comparison = client.get("/api/v1/comparison").json()
        assert comparison["consistent"] is True
        audit = client.get("/api/v1/audit/capacity").json()
        assert audit["code"] == 0

    restarted = create_app(config_path, database_path=db_path)
    with TestClient(restarted) as client:
        current = client.get("/api/v1/ledger/current")
        assert current.status_code == 200
        assert current.json()["ledger_status"] == "completed"
        assert current.json()["version"] == "api-v1"


def test_version_change_and_same_version_conflict_are_detected(tmp_path):
    db_path = tmp_path / "ledger.db"
    v1_path = _write_config(tmp_path / "v1.json", "api-v1")
    with TestClient(create_app(v1_path, database_path=db_path)):
        pass

    v2_path = _write_config(tmp_path / "v2.json", "api-v2")
    app_v2 = create_app(v2_path, database_path=db_path)
    with TestClient(app_v2) as client:
        current = client.get("/api/v1/ledger/current").json()
        assert current["version"] == "api-v2"
        assert current["previous_version"] == "api-v1"
        assert current["version_changed"] is True
        versions = client.get("/api/v1/ledger/versions").json()
        assert [row["version"] for row in versions["versions"]] == [
            "api-v1",
            "api-v2",
        ]
        # The old ledger remains readable by its explicit version.
        old = client.get("/api/v1/ledger/api-v1")
        assert old.status_code == 200
        old_events = client.get(
            "/api/v1/leases", params={"version": "api-v1", "limit": 5000}
        )
        assert old_events.status_code == 200
        assert old_events.json()["version"] == "api-v1"

    conflicted_path = _write_config(
        tmp_path / "v2-conflict.json",
        "api-v2",
        {"simulation_end_tick": 40},
    )
    with TestClient(create_app(conflicted_path, database_path=db_path)) as client:
        response = client.get("/api/v1/ledger/current")
        assert response.status_code == 409
        assert response.json()["code"] == 5001
        assert response.json()["ledger_status"] == "version_conflict"


def test_validation_endpoint_returns_integer_code_and_replica(tmp_path):
    app = create_app(
        ROOT / "data/config.json",
        database_path=tmp_path / "ledger.db",
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/validate",
            json={
                "replicas": [
                    {
                        "replica_id": "bad-weight",
                        "scanner_group": "scanner-a",
                        "memory_required_mb": 1000,
                        "estimated_slices": 1,
                        "retention_weight": 0,
                    }
                ],
                "devices": [
                    {
                        "device_id": "gpu",
                        "time_slice_capacity": 10,
                        "memory_capacity_mb": 10000,
                    }
                ],
            },
        )
        assert response.status_code == 400
        body = response.json()
        assert body["code"] == 1002
        assert body["errors"][0]["replica_id"] == "bad-weight"

