from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from spectral_orchestrator.api import create_app


def test_fastapi_event_progression_queries_and_errors(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    app = create_app(generated_inputs, tmp_path / "api.db")
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["sequence"] == 0

        assignments = client.get("/api/v1/assignments")
        assert assignments.status_code == 200
        assignment_payload = assignments.json()
        assert len(assignment_payload["members"]) == 34
        assert all(
            device["remaining_quota_mb"] >= 0
            for device in assignment_payload["devices"]
        )

        first = client.post("/api/v1/advance", json={})
        assert first.status_code == 200
        first_payload = first.json()
        assert first_payload["ok"] is True
        assert first_payload["sequence"] == 1
        assert first_payload["checkpoint"]["version"] == 1
        assert first_payload["training"]["position_start"] == 0

        mismatch = client.post(
            "/api/v1/advance",
            json={"expected_sequence": 99},
        )
        assert mismatch.status_code == 200
        mismatch_payload = mismatch.json()
        assert mismatch_payload["ok"] is False
        assert isinstance(mismatch_payload["error_code"], int)
        assert mismatch_payload["error_code"] == 3001

        report = client.get("/api/v1/report")
        assert report.status_code == 200
        report_payload = report.json()
        assert report_payload["verification"]["all_passed"]
        assert report_payload["sequence"] == 1

        export = client.get("/api/v1/report/export")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("application/json")
        assert json.loads(export.text)["ok"] is True

        events = client.get("/api/v1/events")
        event_payload = events.json()
        assert event_payload["processed_events"] == 1
        assert event_payload["events"][0]["processed"] is True
        assert event_payload["next_event"]["sequence"] == 2

        invalid_request = client.post(
            "/api/v1/advance",
            json={"unexpected": True},
        )
        assert invalid_request.status_code == 200
        assert invalid_request.json()["error_code"] == 6001

        while event_payload["next_event"] is not None:
            advanced = client.post("/api/v1/advance", json={})
            assert advanced.status_code == 200
            assert advanced.json()["ok"] is True
            event_payload = client.get("/api/v1/events").json()

        exhausted = client.post("/api/v1/advance", json={})
        assert exhausted.status_code == 200
        assert exhausted.json()["error_code"] == 3007
        final_report = client.get("/api/v1/report").json()
        assert final_report["verification"]["all_passed"]
        assert (
            final_report["stats"]["events_processed"]
            == len(event_payload["events"])
        )

