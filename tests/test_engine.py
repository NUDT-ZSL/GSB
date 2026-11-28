from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from lab_saga.engine import Engine, SimulatedCrash
from lab_saga.reporting import compare_resume
from lab_saga.store import FileStore

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
WORKFLOW = DATA / "workflows/campus_lab_booking.json"
REQUESTS = DATA / "requests.json"
EVENTS = DATA / "events.json"
EDITS = DATA / "edits.json"


def create(store: Path, crash_policy: dict[str, Any] | None = None) -> Engine:
    return Engine.create(
        store,
        WORKFLOW,
        REQUESTS,
        EVENTS,
        EDITS,
        crash_policy=crash_policy,
    )


def signature(transaction: dict[str, Any]) -> tuple[Any, ...]:
    return (
        transaction["status"],
        transaction["step_states"],
        transaction["completion_order"],
        transaction["compensated_steps"],
        [
            action["action_name"]
            for action in transaction["compensation_actions"]
            if action["status"] in {"APPLIED", "RECONCILED_FROM_CHECKPOINT"}
        ],
        transaction["resource_holdings"],
    )


class EngineTests(unittest.TestCase):
    def test_deterministic_full_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = create(Path(temporary) / "store").run()
        self.assertEqual(
            result["terminal_counts"],
            {
                "SUCCEEDED": 6,
                "COMPENSATED": 5,
                "NEEDS_REVIEW": 1,
                "RUNNING": 0,
                "COMPENSATING": 0,
                "NEW": 0,
            },
        )
        by_id = {item["transaction_id"]: item for item in result["transactions"]}
        self.assertEqual(by_id["TX-0004"]["compensated_steps"], ["allocate_device", "accept_reservation"])
        self.assertEqual(
            [
                action["action_name"]
                for action in by_id["TX-0004"]["compensation_actions"]
            ],
            ["release_device", "cancel_booking"],
        )
        self.assertEqual(
            [
                action["action_name"]
                for action in by_id["TX-0010"]["compensation_actions"]
            ],
            ["release_device", "cancel_booking"],
        )
        self.assertEqual(by_id["TX-0006"]["compensation_actions"], [])
        self.assertEqual(by_id["TX-0007"]["status"], "NEEDS_REVIEW")
        self.assertFalse(by_id["TX-0007"]["forced_termination"]["exit_record"])
        self.assertEqual(by_id["TX-0005"]["abort"]["kind"], "GRACEFUL_CANCEL")
        self.assertEqual(by_id["TX-0004"]["abort"]["kind"], "TIMEOUT_CANCEL")
        self.assertEqual(by_id["TX-0004"]["resource_holdings"], {})
        self.assertIn("DEVICE:GPU-POOL-01", by_id["TX-0007"]["resource_holdings"])

    def test_shared_resources_are_only_released_for_owning_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = create(Path(temporary) / "store").run()
        gpu = next(
            item
            for item in result["current_resource_occupancy"]
            if item["resource_key"] == "DEVICE:GPU-POOL-01"
        )
        self.assertEqual(gpu["quantity"], 3)
        self.assertEqual(
            gpu["holders"], {"TX-0001": 1, "TX-0007": 1, "TX-0012": 1}
        )
        self.assertNotIn("TX-0004", gpu["holders"])
        door = next(
            item
            for item in result["current_resource_occupancy"]
            if item["resource_key"] == "DOOR:DOOR-CS-01"
        )
        self.assertEqual(door["holders"], {"TX-0001": 1, "TX-0012": 1})

    def test_out_of_order_and_duplicate_events_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = create(Path(temporary) / "store").run()
        codes = [item["code"] for item in result["event_rejections"]]
        self.assertEqual(len(codes), 4)
        self.assertIn("EVENT_POSITION_DUPLICATE", codes)
        self.assertIn("EVENT_OUT_OF_ORDER", codes)
        self.assertIn("DUPLICATE_EVENT_ID", codes)
        self.assertEqual(result["event_summary"]["processed_event_count"], 32)

    def test_edits_are_incremental_and_outside_states_are_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = create(Path(temporary) / "store").run()
        self.assertEqual(len(result["edits"]), 2)
        self.assertEqual(result["workflow_version"], 3)
        for edit in result["edits"]:
            self.assertEqual(edit["affected_step_range"], [1, 2])
            self.assertTrue(edit["outside_interval_unchanged"])
            self.assertTrue(edit["unaffected_transactions"])
            self.assertTrue(
                all(
                    item["state_unchanged"]
                    for item in edit["unaffected_transactions"]
                )
            )
            self.assertTrue(
                all(
                    isinstance(item["completed_steps_preserved"], list)
                    for item in edit["affected_transactions"]
                )
            )
        tx12 = next(
            item for item in result["transactions"] if item["transaction_id"] == "TX-0012"
        )
        self.assertEqual(
            tx12["completion_order"],
            ["accept_reservation", "authorize_access", "allocate_device"],
        )

    def test_checkpoint_snapshot_contains_position_resources_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "store"
            create(store).run()
            checkpoints = FileStore(store).checkpoints_for("TX-0001")
        allocation = next(
            item
            for item in checkpoints
            if item["checkpoint_kind"] == "STEP_SUCCESS"
            and item["step_id"] == "allocate_device"
        )
        self.assertIn("#p2:allocate_device", allocation["position_id"])
        self.assertIn("@v", allocation["position_id"])
        self.assertIn("DEVICE:GPU-POOL-01", allocation["tx_resource_holdings"])
        self.assertTrue(allocation["global_resource_occupancy"])
        self.assertEqual(allocation["position"], 2)

    def test_compensation_ledger_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = create(Path(temporary) / "store").run()
        keys = [
            item["idempotency_key"] for item in result["compensation_ledger"]
        ]
        self.assertEqual(len(keys), len(set(keys)))
        tx4 = next(
            item for item in result["transactions"] if item["transaction_id"] == "TX-0004"
        )
        self.assertTrue(tx4["compensation_actions"][0]["resource_scope_before"])
        self.assertTrue(tx4["compensation_actions"][0]["device_access_before"])
        self.assertEqual(tx4["compensation_skips"], [])

    def test_crash_resume_matches_uninterrupted_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            normal = create(root / "normal").run()
            crash_engine = create(
                root / "crash",
                {"tx_id": "TX-0004", "after_compensations": 1},
            )
            with self.assertRaises(SimulatedCrash):
                crash_engine.run()
            pre_state = FileStore(root / "crash").load_state()
            self.assertEqual(
                pre_state["transactions"]["TX-0004"]["status"], "COMPENSATING"
            )
            self.assertEqual(
                pre_state["transactions"]["TX-0004"]["compensated_steps"],
                ["allocate_device"],
            )
            resumed_engine = Engine.load(root / "crash")
            resumed = resumed_engine.resume()
        self.assertEqual(
            [signature(item) for item in normal["transactions"]],
            [signature(item) for item in resumed["transactions"]],
        )
        resumed_tx4 = next(
            item for item in resumed["transactions"] if item["transaction_id"] == "TX-0004"
        )
        self.assertTrue(resumed_tx4["compensation_skips"])
        comparison = compare_resume(normal, resumed, pre_state)
        self.assertTrue(comparison["passed"])
        self.assertTrue(comparison["prevented_duplicate_actions"])
        self.assertIn(
            "TX-0005",
            [item["transaction_id"] for item in comparison["version_changes"]],
        )
        self.assertEqual(
            comparison["forced_reconstructions"][0]["transaction_id"], "TX-0007"
        )
        self.assertEqual(
            comparison["forced_reconstructions"][0]["checkpoint_derived_holdings"],
            comparison["forced_reconstructions"][0]["state_holdings_before_rebuild"],
        )

    def test_hanging_aggregation_includes_needs_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = create(Path(temporary) / "store").run()
        overall = result["aggregations"]["overall"]
        self.assertEqual(overall["hanging"], 1)
        gpu = next(
            item
            for item in result["aggregations"]["by_resource_type"]
            if item["resource_type"] == "GPU_LAB"
        )
        self.assertEqual(gpu["hanging"], 1)


if __name__ == "__main__":
    unittest.main()
