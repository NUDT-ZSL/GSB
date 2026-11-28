from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from gsb.api import create_app


def test_http_queries_and_incremental_submission(
    project_dir: Path,
    tmp_path: Path,
) -> None:
    app = create_app(project_dir, tmp_path / "api.sqlite3")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        status = client.get("/api/status").json()
        assert status["measurement_status"]["accepted"] == 1163
        assert client.get("/api/terminals").json()["count"] == 8
        assert client.get("/api/links").json()["count"] == 26

        bias = client.get(
            "/api/terminals/T01/bias",
            params={"include_rejected": "true"},
        ).json()
        assert bias["count"] == 145
        replay = client.get(
            "/api/terminals/T01/replay",
            params={"include_truth": "true"},
        ).json()
        assert replay["points"][0]["truth"]["bias_us"]
        assert client.get("/api/terminals/T01/segments").json()["segment_count"] >= 2
        assert (
            client.get("/api/links/L-CORE1-PLATFORM/anomalies").json()["count"] >= 1
        )
        assert len(client.get("/api/anomalies").json()["anomalies"]) >= 4
        assert client.get("/").status_code == 200

        source = app.state.service.storage.get_measurements(terminal_id="T02")[-1]
        measurement = {
            "message_id": "MSG-T02-API-APPEND",
            "terminal_id": source.raw.terminal_id,
            "access_point_id": source.raw.access_point_id,
            "t1_terminal_tx_us": source.raw.t1_terminal_tx_us + 1_000_000,
            "t2_platform_rx_us": source.raw.t2_platform_rx_us + 1_000_000,
            "t3_platform_tx_us": source.raw.t3_platform_tx_us + 1_000_000,
            "t4_terminal_rx_us": source.raw.t4_terminal_rx_us + 1_000_000,
        }
        submitted = client.post(
            "/api/measurements",
            json={"measurements": [measurement], "process": False},
        )
        assert submitted.status_code == 200
        assert submitted.json()["accepted_count"] == 1
        resumed = client.post("/api/resume", json={}).json()
        assert resumed["processed_measurements"] == 1
        assert resumed["continuation_points"]["T02"]["last_processed_sequence_no"] == 146

        bad = dict(measurement)
        bad["message_id"] = "MSG-T02-BAD-AP"
        bad["access_point_id"] = "AP-NOT-REGISTERED"
        for field in (
            "t1_terminal_tx_us",
            "t2_platform_rx_us",
            "t3_platform_tx_us",
            "t4_terminal_rx_us",
        ):
            bad[field] += 1_000_000
        bad_result = client.post(
            "/api/measurements",
            json={"measurements": [bad], "process": False},
        ).json()
        assert bad_result["error_count"] == 1
        assert bad_result["errors"][0]["error_code"] == "unknown_access_point"

        event = client.post(
            "/api/events",
            json={
                "event_id": "EVT-API-TEST",
                "event_type": "handover",
                "terminal_id": "T02",
                "time_us": source.platform_time_us + 500_000,
                "from_access_point_id": "AP3",
                "to_access_point_id": "AP2",
                "reason": "api test",
            },
        )
        assert event.status_code == 200
        payload = event.json()
        assert payload["recomputed_terminals"] == ["T02"]
        assert payload["differences"][0]["restart_sequence_no"] == 147
        assert payload["differences"][0]["changed_measurements"] >= 1
