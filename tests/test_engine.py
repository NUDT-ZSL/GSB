from __future__ import annotations

import pytest

from kitchen.engine import KitchenEngine
from kitchen.generator import build_sample, write_sample
from kitchen.scheduler import order_sort_key
from kitchen.storage import Storage


@pytest.fixture()
def sample(tmp_path):
    sample_dir = tmp_path / "samples"
    write_sample(sample_dir, seed=20260501)
    storage = Storage(tmp_path / "kitchen.db")
    engine = KitchenEngine(storage, sample_dir=sample_dir)
    engine.load_sample_files(force=True)
    yield engine, storage
    storage.close()


def _insertion(order_id: str = "O-TEST-INS") -> dict:
    return {
        "event_id": "EV-INSERT-TEST",
        "type": "order_insert",
        "at": 5,
        "order": {
            "order_id": order_id,
            "placed_at": 5,
            "priority": 5,
            "promised_at": 58,
            "items": [
                {"dish_id": "D02", "quantity": 3},
                {"dish_id": "D04", "quantity": 2},
                {"dish_id": "D07", "quantity": 4},
            ],
        },
    }


def test_initial_plan_is_priority_ordered_and_non_overlapping(sample):
    engine, _ = sample
    plan = engine.get_plan()
    dataset_orders = {order["order_id"]: order for order in engine.state["dataset"]["orders"]}
    ordered_ids = [
        order["order_id"]
        for order in sorted(dataset_orders.values(), key=order_sort_key)
    ]
    dispatch_by_order = {
        order["order_id"]: min(batch["dispatch_seq"] for batch in order["batches"])
        for order in plan["orders"]
    }
    assert [dispatch_by_order[order_id] for order_id in ordered_ids] == sorted(
        dispatch_by_order.values()
    )

    for station in plan["stations"].values():
        timeline = station["timeline"]
        for previous, current in zip(timeline, timeline[1:]):
            assert previous["end"] <= current["start"]
    assert plan["summary"]["late_order_count"] == 0


def test_failure_rolls_back_in_reverse_and_restores_timeline(sample):
    engine, _ = sample
    response = engine.submit_event(
        {"event_id": "EV-FAIL", "type": "station_failure", "station_id": "WOK-B", "at": 4}
    )
    failure = response["station_failure"]
    assert failure["station_id"] == "WOK-B"
    assert failure["failed_station_batch_count"] > 0
    assert failure["affected_orders"]
    assert response["rollback"]["all_station_timelines_match"] is True
    assert response["reconciliation"]["consistent"] is True

    compensations = engine.list_compensations(event_id="EV-FAIL")
    assert len(compensations) == response["rollback"]["compensation_count"]
    rollback_batches = [item["batch_snapshot"] for item in compensations]
    assert [batch["dispatch_seq"] for batch in rollback_batches] == sorted(
        [batch["dispatch_seq"] for batch in rollback_batches], reverse=True
    )
    for compensation in compensations:
        snapshot = compensation["batch_snapshot"]
        assert compensation["released_interval"] == {
            "start": snapshot["start"],
            "end": snapshot["end"],
        }
        assert compensation["station_id"] == snapshot["station_id"]
        assert compensation["reason"].startswith("station_failure:")

    for check in response["rollback"]["verification"]:
        assert check["match"] is True
        assert check["slot_fingerprint_expected"] == check["slot_fingerprint_actual"]


def test_insertion_is_applied_and_reconciled(sample):
    engine, _ = sample
    engine.submit_event(
        {"event_id": "EV-FAIL", "type": "station_failure", "station_id": "WOK-B", "at": 4}
    )
    response = engine.submit_event(_insertion())
    insertion = response["insertion"]
    assert insertion["accepted"] is True
    assert insertion["predicted_completion"] <= insertion["promised_at"]
    assert response["reconciliation"]["consistent"] is True
    assert response["diff"]["counts"]["added"] > 0
    assert response["diff"]["counts"]["adjusted"] > 0

    plan = engine.get_plan()
    assert any(order["order_id"] == "O-TEST-INS" for order in plan["orders"])
    assert plan["version"] == 3


def test_infeasible_insertion_is_rejected_with_tightest_station(sample):
    engine, _ = sample
    before = engine.get_plan()
    response = engine.submit_event(
        {
            "event_id": "EV-BIG",
            "type": "order_insert",
            "at": 0,
            "order": {
                "order_id": "O-BIG",
                "placed_at": 0,
                "priority": 5,
                "promised_at": 5,
                "items": [{"dish_id": "D04", "quantity": 200}],
            },
        }
    )
    assert response["status"] == "rejected"
    assert response["insertion"]["accepted"] is False
    assert response["insertion"]["reason"] == "inserted_order_deadline_missed"
    assert response["insertion"]["tightest_station"] is not None
    assert response["insertion"]["capacity_assessment"]
    after = engine.get_plan()
    assert after["summary"]["order_count"] == before["summary"]["order_count"]
    assert response["reconciliation"]["consistent"] is True


def test_restart_restores_state_and_allows_continuation(tmp_path):
    sample_dir = tmp_path / "samples"
    write_sample(sample_dir, seed=20260501)
    db_path = tmp_path / "restart.db"

    storage1 = Storage(db_path)
    engine1 = KitchenEngine(storage1, sample_dir=sample_dir)
    engine1.load_sample_files(force=True)
    engine1.submit_event(
        {"event_id": "EV-FAIL", "type": "station_failure", "station_id": "WOK-B", "at": 4}
    )
    engine1.submit_event(_insertion())
    version = engine1.get_plan()["version"]
    compensation_count = len(engine1.list_compensations())
    storage1.close()

    storage2 = Storage(db_path)
    engine2 = KitchenEngine(storage2, sample_dir=sample_dir)
    assert engine2.get_plan()["version"] == version
    assert len(engine2.list_compensations()) == compensation_count
    assert engine2.latest_reconciliation()["consistent"] is True
    response = engine2.submit_event(
        {
            "event_id": "EV-AFTER-RESTART",
            "type": "order_insert",
            "at": 6,
            "order": {
                "order_id": "O-RESTART",
                "placed_at": 6,
                "priority": 4,
                "promised_at": 80,
                "items": [{"dish_id": "D07", "quantity": 2}],
            },
        }
    )
    assert response["status"] == "applied"
    assert response["reconciliation"]["consistent"] is True
    storage2.close()


@pytest.mark.parametrize("seed", [3, 11, 19, 27, 35])
def test_randomized_event_sequences_reconcile(tmp_path, seed):
    sample = build_sample(seed)
    storage = Storage(tmp_path / f"seed-{seed}.db")
    engine = KitchenEngine(storage)
    engine.load_dataset(
        dishes_payload={"dishes": sample["dishes"]},
        stations_payload={"stations": sample["stations"]},
        orders_payload={"orders": sample["orders"]},
        force=True,
    )
    failure_station = "WOK-B" if seed % 2 else "STEAM-B"
    engine.submit_event(
        {
            "event_id": f"F-{seed}",
            "type": "station_failure",
            "station_id": failure_station,
            "at": seed % 5,
        }
    )
    for index in range(2):
        response = engine.submit_event(
            {
                "event_id": f"I-{seed}-{index}",
                "type": "order_insert",
                "at": 7 + index,
                "order": {
                    "order_id": f"O-R-{seed}-{index}",
                    "placed_at": 7,
                    "priority": (seed + index) % 5 + 1,
                    "promised_at": 200 + index,
                    "items": [{"dish_id": "D07", "quantity": 2 + index}],
                },
            }
        )
        assert response["reconciliation"]["consistent"] is True
        assert response["rollback"]["all_station_timelines_match"] is True
    storage.close()


def test_failed_duplicate_station_event_is_audited(sample):
    engine, _ = sample
    first = engine.submit_event(
        {"event_id": "EV-F1", "type": "station_failure", "station_id": "WOK-B", "at": 4}
    )
    second = engine.submit_event(
        {"event_id": "EV-F2", "type": "station_failure", "station_id": "WOK-B", "at": 5}
    )
    assert first["status"] == "applied"
    assert second["status"] == "applied"
    assert second["station_failure"]["already_failed"] is True
    assert second["reconciliation"]["consistent"] is True
