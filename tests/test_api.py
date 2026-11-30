from __future__ import annotations

import time
from pathlib import Path

from app import create_app


ROOT = Path(__file__).resolve().parents[1]


def _wait(client, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        payload = response.get_json()
        if payload["status"] in {"completed", "cancelled", "failed"}:
            return payload
        time.sleep(0.05)
    raise AssertionError("job did not reach a terminal state")


def test_http_submission_status_result_and_idempotency(tmp_path: Path) -> None:
    app = create_app(base_dir=ROOT, job_dir=tmp_path / "jobs")
    app.testing = True
    client = app.test_client()

    body = {
        "rounds": 2,
        "configurations": [
            {"bitwidth": 2, "sparsity_rate": 0.5},
            {"bitwidth": 8, "sparsity_rate": 0.0},
        ],
        "include_block_values": True,
    }
    first = client.post("/api/jobs", json=body)
    assert first.status_code == 202
    first_payload = first.get_json()
    job_id = first_payload["job_id"]
    assert first_payload["created"] is True

    second = client.post("/api/jobs", json=body)
    assert second.status_code == 200
    second_payload = second.get_json()
    assert second_payload["job_id"] == job_id
    assert second_payload["created"] is False

    summary = _wait(client, job_id)
    assert summary["status"] == "completed"
    result_response = client.get(f"/api/jobs/{job_id}/result")
    assert result_response.status_code == 200
    report = result_response.get_json()
    assert report["completion_status"] == "completed"
    assert report["job_id"] == job_id
    assert len(report["baseline"]["rounds"]) == 2
    assert len(report["configurations"]) == 2
    assert all(item["measurement_complete"] for item in report["configurations"])
    assert report["recommendation"]["status"] in {
        "recommended",
        "no_feasible_configuration",
    }
    if report["recommendation"]["status"] == "recommended":
        feasible = [
            item
            for item in report["configurations"]
            if item["meets_tolerance"]
        ]
        expected = min(
            item["communication_totals"]["transmitted_bytes"] for item in feasible
        )
        assert report["recommendation"]["compressed_bytes"] == expected

    duplicate_result = client.get(f"/api/jobs/{job_id}/result").get_json()
    assert duplicate_result == report


def test_cancel_preserves_completed_rounds(tmp_path: Path) -> None:
    app = create_app(base_dir=ROOT, job_dir=tmp_path / "jobs")
    app.testing = True
    client = app.test_client()

    response = client.post(
        "/api/jobs",
        json={
            "rounds": 6,
            "bitwidths": list(range(2, 17)),
            "sparsity_rates": [0.0, 0.25, 0.5, 0.75],
            "include_block_values": False,
        },
    )
    assert response.status_code == 202
    job_id = response.get_json()["job_id"]
    time.sleep(0.05)
    cancelled = client.delete(f"/api/jobs/{job_id}")
    assert cancelled.status_code == 202
    summary = _wait(client, job_id)
    assert summary["status"] == "cancelled"
    report = client.get(f"/api/jobs/{job_id}/result").get_json()
    assert report["completion_status"] == "cancelled"
    for configuration in report["configurations"]:
        assert len(configuration["rounds"]) <= 6
        if len(configuration["rounds"]) == 6:
            assert configuration["measurement_complete"] is True
        else:
            assert configuration["measurement_complete"] is False


def test_no_feasible_configuration_is_explicit(tmp_path: Path) -> None:
    app = create_app(base_dir=ROOT, job_dir=tmp_path / "jobs")
    app.testing = True
    client = app.test_client()

    response = client.post(
        "/api/jobs",
        json={
            "rounds": 2,
            "configurations": [
                {"bitwidth": 2, "sparsity_rate": 0.9},
                {"bitwidth": 8, "sparsity_rate": 0.9},
            ],
            "convergence_tolerance": {
                "max_loss_deviation": 0.0,
                "final_loss_deviation": 0.0,
            },
            "include_block_values": False,
        },
    )
    assert response.status_code == 202
    job_id = response.get_json()["job_id"]
    summary = _wait(client, job_id)
    assert summary["status"] == "completed"
    report = client.get(f"/api/jobs/{job_id}/result").get_json()
    assert report["recommendation"]["status"] == "no_feasible_configuration"
    assert report["recommendation"]["feasible"] is False
    assert report["recommendation"]["config_id"] is None
    assert len(report["configurations"]) == 2
    assert all(item["communication_totals"] is not None for item in report["configurations"])


def test_report_numeric_contract(tmp_path: Path) -> None:
    app = create_app(base_dir=ROOT, job_dir=tmp_path / "jobs")
    app.testing = True
    client = app.test_client()

    response = client.post(
        "/api/jobs",
        json={
            "rounds": 1,
            "configurations": [
                {"bitwidth": 4, "sparsity_rate": 0.5},
            ],
            "include_block_values": True,
        },
    )
    assert response.status_code == 202
    job_id = response.get_json()["job_id"]
    assert _wait(client, job_id)["status"] == "completed"
    report = client.get(f"/api/jobs/{job_id}/result").get_json()

    assert isinstance(report["schema_version"], str)
    assert isinstance(report["baseline"]["rounds"][0]["validation_loss"], float)
    configuration = report["configurations"][0]
    assert isinstance(configuration["bitwidth"], int)
    assert isinstance(configuration["sparsity_rate"], float)
    assert isinstance(configuration["meets_tolerance"], bool)
    assert isinstance(configuration["communication_totals"]["transmitted_bytes"], int)
    assert isinstance(configuration["gradient_error"]["mse"], float)
    assert isinstance(configuration["loss"]["max_abs_deviation"], float)
    block = configuration["rounds"][0]["compression"]["parameters"][
        "encoder1.weight"
    ]["blocks"][0]
    assert isinstance(block["transmitted_bytes"], int)
    assert isinstance(block["quantization"]["step"], float)
    assert isinstance(block["error"]["mse"], float)
    assert isinstance(block["values"]["quantized_codes"][0], int)
    assert isinstance(block["values"]["keep_mask"][0], bool)
