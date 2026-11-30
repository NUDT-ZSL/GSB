from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.engine import ExperimentService


ROOT = Path(__file__).resolve().parent.parent


def base_config(name: str, **overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "experiment_name": name,
        "control_strategy": "legacy",
        "treatment_strategy": "recommended",
        "stratification_keys": ["station_id", "shift_id"],
        "target_ratio": 0.5,
        "ratio_tolerance": 0.2,
        "hash_seed": 1,
        "experiment_start": "2026-01-01T00:00:00Z",
        "sequential": {
            "alpha": 0.05,
            "spending_function": "obrien_fleming",
            "max_looks": 1,
            "min_continuous_samples_per_group": 3,
            "min_proportion_samples_per_group": 5,
        },
    }
    config.update(overrides)
    return config


def create(client: TestClient, name: str, **overrides: Any) -> dict[str, Any]:
    response = client.post("/experiments", json=base_config(name, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


def assign(client: TestClient, name: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    response = client.post(f"/experiments/{name}/assign", json={"records": records})
    assert response.status_code == 200, response.text
    return response.json()


def test_sample_replay_dedup_and_recommendation(client: TestClient) -> None:
    config = json.loads((ROOT / "data/sample_experiment.json").read_text())
    exposures = json.loads((ROOT / "data/sample_exposures.json").read_text())
    events = json.loads((ROOT / "data/sample_events.json").read_text())

    response = client.post("/experiments", json=config)
    assert response.status_code == 201

    response = client.post(
        "/experiments/municipal-wwtp-pilot-001/exposures", json=exposures
    )
    assert response.json()["accepted"] == 16
    response = client.post(
        "/experiments/municipal-wwtp-pilot-001/exposures", json=exposures
    )
    assert response.json()["accepted"] == 0
    assert response.json()["duplicates"] == 16

    response = client.post(
        "/experiments/municipal-wwtp-pilot-001/events", json=events
    )
    assert response.json()["accepted"] == 80
    assert response.json()["duplicates"] == 1

    first = client.get("/experiments/municipal-wwtp-pilot-001/report")
    second = client.get("/experiments/municipal-wwtp-pilot-001/report")
    assert first.content == second.content
    report = first.json()
    assert report["sample_sizes"]["exposures"] == {
        "control": 8,
        "treatment": 8,
        "total": 16,
    }
    assert report["allocation_report"]["diagnosis"]["status"] == "ok"
    assert report["decision"]["decision"] == "promote"
    assert report["decision"]["all_critical_boundaries_crossed"] is True

    # Replaying the full event batch must not move means or the decision.
    response = client.post(
        "/experiments/municipal-wwtp-pilot-001/events", json=events
    )
    assert response.json()["accepted"] == 0
    assert response.json()["analysis_count"] == report["analysis"]["analysis_count"]
    replay = client.get("/experiments/municipal-wwtp-pilot-001/report").json()
    for metric_name, metric in report["metrics"].items():
        assert replay["metrics"][metric_name]["control"]["mean"] == metric["control"]["mean"]
        assert replay["metrics"][metric_name]["treatment"]["mean"] == metric["treatment"]["mean"]
    assert replay["decision"] == report["decision"]
    assert replay["analysis"] == report["analysis"]


def test_assignment_is_order_independent(client: TestClient) -> None:
    create(client, "order-independent", hash_seed=1800)
    records = [
        {"station_id": f"S{i:02d}", "shift_id": shift}
        for i in range(1, 5)
        for shift in ("A", "B", "C", "D")
    ]
    forward = assign(client, "order-independent", records)
    reverse = assign(client, "order-independent", list(reversed(records)))

    forward_map = {
        (item["station_id"], item["shift_id"]): item["strategy"]
        for item in forward["assignments"]
    }
    reverse_map = {
        (item["station_id"], item["shift_id"]): item["strategy"]
        for item in reverse["assignments"]
    }
    assert forward_map == reverse_map
    assert list(forward_map.values()).count("legacy") == 8


def test_exposure_dedup_uses_stratum_strategy_and_time_bucket(
    client: TestClient,
) -> None:
    create(client, "exposure-dedup", hash_seed=3)
    records = [
        {"station_id": "S01", "shift_id": "A", "timestamp": "2026-01-01T01:01:00Z"},
        {"station_id": "S01", "shift_id": "A", "timestamp": "2026-01-01T01:59:00Z"},
        {"station_id": "S01", "shift_id": "A", "timestamp": "2026-01-01T02:00:00Z"},
    ]
    response = client.post(
        "/experiments/exposure-dedup/exposures",
        json={"records": records},
    )
    assert response.json()["accepted"] == 2
    assert response.json()["duplicates"] == 1
    assert response.json()["rejected"] == 0


def test_event_errors_quarantine_and_conflicts(client: TestClient) -> None:
    create(client, "event-integrity", hash_seed=5)
    exposures = {
        "records": [
            {"station_id": "S01", "shift_id": "A", "timestamp": "2026-01-01T01:00:00Z"},
            {"station_id": "S02", "shift_id": "B", "timestamp": "2026-01-01T01:00:00Z"},
        ]
    }
    assert client.post("/experiments/event-integrity/exposures", json=exposures).status_code == 200

    records = [
        {
            "event_id": "OK-1",
            "station_id": "S01",
            "shift_id": "A",
            "metric": "effluent_cod",
            "value": 30,
            "timestamp": "2026-01-01T02:00:00Z",
        },
        {
            "event_id": "OK-1",
            "station_id": "S01",
            "shift_id": "A",
            "metric": "effluent_cod",
            "value": 30,
            "timestamp": "2026-01-01T02:00:00Z",
        },
        {
            "event_id": "OK-1",
            "station_id": "S01",
            "shift_id": "A",
            "metric": "effluent_cod",
            "value": 31,
            "timestamp": "2026-01-01T02:00:00Z",
        },
        {
            "event_id": "NO-STRATUM",
            "metric": "effluent_cod",
            "value": 30,
            "timestamp": "2026-01-01T02:00:00Z",
        },
        {
            "event_id": "BAD-VALUE",
            "station_id": "S01",
            "shift_id": "A",
            "metric": "effluent_cod",
            "value": 99999,
            "timestamp": "2026-01-01T02:00:00Z",
        },
        {
            "event_id": "TOO-EARLY",
            "station_id": "S01",
            "shift_id": "A",
            "metric": "effluent_cod",
            "value": 30,
            "timestamp": "2025-12-31T02:00:00Z",
        },
        {
            "event_id": "ORPHAN",
            "station_id": "S99",
            "shift_id": "Z",
            "metric": "effluent_cod",
            "value": 30,
            "timestamp": "2026-01-01T02:00:00Z",
        },
    ]
    response = client.post("/experiments/event-integrity/events", json={"records": records})
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 1
    assert body["duplicates"] == 1
    assert body["rejected"] == 4
    assert body["quarantined"] == 1
    assert body["results"][2]["code"] == "E_DUPLICATE_EVENT_CONFLICT"
    assert body["results"][3]["code"] == "E_MISSING_STRATUM_KEY"
    assert body["results"][4]["code"] == "E_INVALID_METRIC_VALUE"
    assert body["results"][5]["code"] == "E_EVENT_BEFORE_EXPERIMENT"
    assert body["results"][6]["status"] == "quarantined"
    assert body["results"][6]["code"] == "E_UNKNOWN_EXPOSURE"

    report = client.get("/experiments/event-integrity/report").json()
    assert report["metrics"]["effluent_cod"]["control"]["n"] + report[
        "metrics"
    ]["effluent_cod"]["treatment"]["n"] == 1
    assert report["diagnostics"]["quarantined_event_count"] == 1

    # A duplicate number with an unknown station is still a conflict, not a
    # second quarantine record.
    conflict = client.post(
        "/experiments/event-integrity/events",
        json={
            "records": [
                {
                    "event_id": "OK-1",
                    "station_id": "S99",
                    "shift_id": "Z",
                    "metric": "effluent_cod",
                    "value": 30,
                    "timestamp": "2026-01-01T02:00:00Z",
                }
            ]
        },
    )
    assert conflict.json()["results"][0]["code"] == "E_DUPLICATE_EVENT_CONFLICT"
    assert (
        client.get("/experiments/event-integrity/report").json()["diagnostics"][
            "quarantined_event_count"
        ]
        == 1
    )

    # A quarantined event can be accepted when its exposure is registered later;
    # the event's original payload fingerprint must still match.
    late_exposure = {
        "records": [
            {
                "station_id": "S99",
                "shift_id": "Z",
                "timestamp": "2026-01-01T01:30:00Z",
            }
        ]
    }
    assert client.post(
        "/experiments/event-integrity/exposures", json=late_exposure
    ).json()["accepted"] == 1
    resolved = client.post(
        "/experiments/event-integrity/events",
        json={"records": [records[6]]},
    )
    assert resolved.json()["accepted"] == 1
    diagnostics = client.get("/experiments/event-integrity/report").json()[
        "diagnostics"
    ]
    assert diagnostics["quarantined_event_count"] == 0
    assert diagnostics["quarantine_resolved_total"] == 1


def test_conflicting_critical_metric_directions_continue(client: TestClient) -> None:
    create(client, "direction-conflict", hash_seed=1)
    records = [
        {"station_id": f"S{i:02d}", "shift_id": shift}
        for i in range(1, 5)
        for shift in ("A", "B", "C", "D")
    ]
    assignments = assign(client, "direction-conflict", records)
    exposure_records = [
        {
            "station_id": item["station_id"],
            "shift_id": item["shift_id"],
            "timestamp": "2026-01-01T01:00:00Z",
        }
        for item in assignments["assignments"]
    ]
    client.post("/experiments/direction-conflict/exposures", json={"records": exposure_records})

    events = []
    for item in assignments["assignments"]:
        treatment = item["strategy"] == "recommended"
        values = {
            "compliance": 1 if treatment else 0,
            "alarm": 1 if treatment else 0,
            "dosage": 6 if treatment else 10,
        }
        for repeat in range(5):
            for metric, value in values.items():
                events.append(
                    {
                        "event_id": f"{item['station_id']}-{item['shift_id']}-{repeat}-{metric}",
                        "station_id": item["station_id"],
                        "shift_id": item["shift_id"],
                        "metric": metric,
                        "value": value,
                        "timestamp": "2026-01-01T02:00:00Z",
                    }
                )
    response = client.post("/experiments/direction-conflict/events", json={"records": events})
    assert response.json()["accepted"] == len(events)

    report = client.get("/experiments/direction-conflict/report").json()
    assert report["decision"]["decision"] == "continue"
    assert report["decision"]["all_critical_boundaries_crossed"] is True
    assert report["decision"]["directional_conflicts"]
    directions = {
        item["direction"] for item in report["decision"]["directional_conflicts"]
    }
    assert directions == {"treatment_better", "control_better"}


def test_engine_report_is_stable_across_reload(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    service = ExperimentService(state_path)
    service.create_experiment(base_config("reload-stability", hash_seed=1800))
    service.ingest_exposures(
        "reload-stability",
        json.loads((ROOT / "data/sample_exposures.json").read_text()),
    )
    service.ingest_events(
        "reload-stability",
        json.loads((ROOT / "data/sample_events.json").read_text()),
    )
    first = service.report("reload-stability")

    reloaded = ExperimentService(state_path)
    second = reloaded.report("reload-stability")
    assert json.dumps(first, ensure_ascii=False, separators=(",", ":")) == json.dumps(
        second, ensure_ascii=False, separators=(",", ":")
    )


def test_two_fresh_workers_reproduce_same_report(tmp_path: Path) -> None:
    config = base_config("fresh-worker", hash_seed=1800)
    config.pop("experiment_start")
    exposures = json.loads((ROOT / "data/sample_exposures.json").read_text())
    events = json.loads((ROOT / "data/sample_events.json").read_text())

    reports = []
    for worker in ("A", "B"):
        service = ExperimentService(tmp_path / f"{worker}.json")
        service.create_experiment(config)
        service.ingest_exposures("fresh-worker", exposures)
        service.ingest_events("fresh-worker", events)
        reports.append(service.report("fresh-worker"))

    serialized = [
        json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        for report in reports
    ]
    assert serialized[0] == serialized[1]
