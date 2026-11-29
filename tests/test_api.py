from __future__ import annotations

from fastapi.testclient import TestClient

from kitchen.api import create_app
from kitchen.generator import write_sample


def _client(tmp_path):
    sample_dir = tmp_path / "samples"
    write_sample(sample_dir, seed=20260501)
    app = create_app(db_path=tmp_path / "api.db", sample_dir=sample_dir)
    return TestClient(app)


def test_api_end_to_end_and_restart(tmp_path):
    with _client(tmp_path) as client:
        assert client.get("/health").json()["loaded"] is False
        load = client.post("/api/sample/load")
        assert load.status_code == 200
        assert load.json()["validation"]["valid"] is True

        failure = client.post(
            "/api/events",
            json={
                "event_id": "EV001",
                "type": "station_failure",
                "station_id": "WOK-B",
                "at": 4,
            },
        )
        assert failure.status_code == 200
        assert failure.json()["rollback"]["all_station_timelines_match"] is True
        assert failure.json()["reconciliation"]["consistent"] is True

        insert = client.post(
            "/api/events",
            json={
                "event_id": "EV002",
                "type": "order_insert",
                "at": 5,
                "order": {
                    "order_id": "O-API-INS",
                    "placed_at": 5,
                    "priority": 5,
                    "promised_at": 58,
                    "items": [{"dish_id": "D04", "quantity": 2}],
                },
            },
        )
        assert insert.status_code == 200
        assert insert.json()["insertion"]["accepted"] is True

        plan = client.get("/api/plan").json()
        assert plan["version"] == 3
        assert any(order["order_id"] == "O-API-INS" for order in plan["orders"])

        compensations = client.get(
            "/api/compensations", params={"event_id": "EV001"}
        ).json()
        assert compensations["count"] > 0
        assert all(
            row["reason"].startswith("station_failure:")
            for row in compensations["compensations"]
        )

        report = client.get("/api/reconciliation").json()
        assert report["consistent"] is True
        full_plan = client.get("/api/plan/full").json()
        local_signatures = {
            order["order_id"]: sorted(
                [
                    (batch["batch_id"], batch["station_id"], batch["start"], batch["end"])
                    for batch in order["batches"]
                ],
                key=lambda row: (row[2], row[1], row[0]),
            )
            for order in plan["orders"]
        }
        full_signatures = {
            order["order_id"]: sorted(
                [
                    (batch["batch_id"], batch["station_id"], batch["start"], batch["end"])
                    for batch in order["batches"]
                ],
                key=lambda row: (row[2], row[1], row[0]),
            )
            for order in full_plan["orders"]
        }
        assert local_signatures == full_signatures
        versions = client.get("/api/plan/versions").json()["versions"]
        assert [row["version"] for row in versions] == [3, 2, 1]
        events = client.get("/api/events").json()["events"]
        assert {row["event_id"] for row in events} == {"EV001", "EV002"}

    with _client(tmp_path) as client:
        health = client.get("/health").json()
        assert health["loaded"] is True
        assert health["version"] == 3
        assert client.get("/api/compensations").json()["count"] > 0
        duplicate = client.post(
            "/api/events",
            json={
                "event_id": "EV001",
                "type": "station_failure",
                "station_id": "WOK-B",
                "at": 4,
            },
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True


def test_api_rejects_invalid_load_without_replacing_state(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/api/sample/load").status_code == 200
        before = client.get("/api/plan").json()
        invalid = client.post(
            "/api/sample/load",
            json={
                "force": True,
                "stations": {
                    "stations": [
                        {
                            "station_id": "S1",
                            "type": "wok",
                            "dishes": ["D1"],
                            "capacity": 4,
                            "status": "available",
                        }
                    ]
                },
                "orders": {
                    "orders": [
                        {
                            "order_id": "O1",
                            "placed_at": 0,
                            "priority": 1,
                            "promised_at": 10,
                            "items": [{"dish_id": "MISSING", "quantity": 1}],
                        }
                    ]
                },
            },
        )
        assert invalid.status_code == 422
        assert invalid.json()["valid"] is False
        assert invalid.json()["errors"]
        after = client.get("/api/plan").json()
        assert after["version"] == before["version"]
        assert after["summary"] == before["summary"]


def test_api_inline_load_infers_dishes_and_invalid_event(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/api/sample/load",
            json={
                "force": True,
                "stations": {
                    "stations": [
                        {
                            "station_id": "S1",
                            "type": "wok",
                            "dishes": ["D1"],
                            "capacity": 4,
                            "status": "available",
                        }
                    ]
                },
                "orders": {
                    "orders": [
                        {
                            "order_id": "O1",
                            "placed_at": 0,
                            "priority": 1,
                            "promised_at": 20,
                            "items": [{"dish_id": "D1", "quantity": 2}],
                        }
                    ]
                },
            },
        )
        assert response.status_code == 200
        assert response.json()["validation"]["counts"]["dishes"] == 1

        bad = client.post(
            "/api/events",
            json={
                "event_id": "BAD",
                "type": "station_failure",
                "station_id": "NOPE",
                "at": 0,
            },
        )
        assert bad.status_code == 422
        assert bad.json()["errors"][0]["code"] == "unknown_station"


def test_api_can_replay_sample_events(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/api/sample/load",
            json={"force": True, "replay_events": True},
        )
        assert response.status_code == 200
        body = response.json()
        assert len(body["sample_events"]) == 2
        assert [row["status"] for row in body["event_results"]] == ["applied", "applied"]
        plan = client.get("/api/plan").json()
        assert plan["version"] == 3
        assert plan["summary"]["order_count"] == 19
