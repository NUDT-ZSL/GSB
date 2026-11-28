from __future__ import annotations

from seismic_exhibit.web import create_app


def _client():
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def test_health_and_initial_result_are_full():
    client = _client()
    assert client.get("/api/health").status_code == 200
    projects = client.get("/api/projects").get_json()
    assert projects["ok"] is True
    assert projects["projects"][0]["project_id"] == "seismic-exhibit-demo"
    response = client.get("/api/projects/seismic-exhibit-demo/result").get_json()
    assert response["result_source"] == "full"
    assert response["result"]["acceptance"]["onset_aligned"] is True


def test_change_endpoint_returns_local_source_and_verification():
    client = _client()
    response = client.post(
        "/api/projects/seismic-exhibit-demo/changes",
        json={
            "changes": [
                {
                    "path": "site.layers[3].vs",
                    "value": 760.0,
                }
            ],
            "verify": True,
        },
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["result_source"] == "local"
    assert payload["recompute"]["kind"] == "local"
    assert payload["verification"]["all_checks_passed"] is True


def test_snapshot_response_and_comparison_endpoints_use_shared_time_base():
    client = _client()
    snapshots = client.get(
        "/api/projects/seismic-exhibit-demo/snapshots"
    ).get_json()
    assert snapshots["ok"] is True
    snapshots["time_base"]["id"] == "event_origin_seconds"
    detail = client.get(
        "/api/projects/seismic-exhibit-demo/snapshots/T05"
    ).get_json()
    assert detail["ok"] is True
    assert len(detail["field"]["values"]) == len(detail["field"]["z"])
    assert len(detail["field"]["values"][0]) == len(detail["field"]["x"])
    assert detail["comparison"]["same_time_base"] is True
    responses = client.get(
        "/api/projects/seismic-exhibit-demo/responses"
    ).get_json()
    assert responses["response_start_time"] == responses["base_arrival"]
    assert responses["onset_within_tolerance"] is True


def test_repeated_get_requests_are_identical():
    client = _client()
    first = client.get("/api/projects/seismic-exhibit-demo/result").get_json()
    second = client.get("/api/projects/seismic-exhibit-demo/result").get_json()
    assert first == second


def test_business_error_has_field_and_code():
    client = _client()
    response = client.post(
        "/api/projects/seismic-exhibit-demo/changes",
        json={
            "changes": [
                {
                    "path": "site.layers[1].thickness",
                    "value": -1.0,
                }
            ]
        },
    )
    assert response.status_code == 400
    payload = response.get_json()
    assert payload["ok"] is False
    assert payload["error"]["code"] == "SITE_LAYER_THICKNESS_NON_POSITIVE"
    assert payload["error"]["field"] == "site.layers[1].thickness"


def test_unknown_project_returns_404():
    client = _client()
    response = client.get("/api/projects/not-there/result")
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "PROJECT_NOT_FOUND"

