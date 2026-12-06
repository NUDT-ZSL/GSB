import pytest
from fastapi.testclient import TestClient

from craft_adjudication.api import create_app


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(tmp_path), raise_server_exceptions=False)


def test_health_and_load(client):
    assert client.get("/health").json()["loaded"] is False
    response = client.post("/api/load", json={"seed": 20241207})
    assert response.status_code == 200
    assert response.json()["sample_total"] == 5


def test_unknown_process_error_body(client):
    client.post("/api/load", json={"seed": 20241207})
    response = client.post(
        "/api/judge",
        json={"process_id": "P404", "adapter_id": "AD_X", "text": "x"},
    )
    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "E_UNKNOWN_PROCESS"
    assert body["status"] == 404


def test_blank_candidate_error_body(client):
    client.post("/api/load", json={"seed": 20241207})
    response = client.post(
        "/api/judge",
        json={"process_id": "P01", "adapter_id": "AD_X", "text": "  "},
    )
    assert response.status_code == 422
    assert response.json()["error"] == "E_BLANK_CANDIDATE"


def test_invalid_threshold_error_bodies(client):
    client.post("/api/load", json={"seed": 20241207})
    negative = client.post("/api/judge-all", json={"misuse_threshold": -1})
    assert negative.status_code == 422
    assert negative.json()["error"] == "E_INVALID_THRESHOLD"
    fractional = client.post("/api/judge-all", json={"misuse_threshold": 0.5})
    assert fractional.status_code == 422
    assert fractional.json()["error"] == "E_INVALID_THRESHOLD"


def test_full_workflow_endpoints(client):
    client.post("/api/load", json={"seed": 20241207})
    judged = client.post("/api/judge-all", json={"misuse_threshold": 0})
    assert judged.status_code == 200
    assert judged.json()["total"] == 20
    pairs = client.post("/api/pair").json()["groups"]
    assert len(pairs) == 5
    report = client.post("/api/report").json()
    assert report["overall"]["candidate_judged_total"] == 20
    assert "AD_A" in report["adapter_stats"]
