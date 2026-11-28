from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lab_saga.engine import Engine
from lab_saga.model import WorkflowValidationError, load_workflow, validate_workflow

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


class ValidationTests(unittest.TestCase):
    def test_valid_workflow_is_normalized(self) -> None:
        workflow = load_workflow(DATA / "workflows/campus_lab_booking.json")
        self.assertEqual(workflow.workflow_id, "campus_lab_booking")
        self.assertEqual(len(workflow.steps), 3)
        self.assertEqual(workflow.steps[1].timeout_ms, 20000)
        self.assertEqual(
            list(workflow.steps[0].compensation.releases), ["BENCH", "BILLING"]
        )
        self.assertTrue(workflow.steps[0].inputs[0]["from"].startswith("request."))

    def test_missing_compensation_has_specific_code(self) -> None:
        with self.assertRaises(WorkflowValidationError) as captured:
            load_workflow(DATA / "workflows/invalid_missing_compensation.json")
        codes = {item["code"] for item in captured.exception.issues}
        self.assertIn("WF_MISSING_COMPENSATION", codes)

    def test_dependency_cycle_has_specific_code(self) -> None:
        with self.assertRaises(WorkflowValidationError) as captured:
            load_workflow(DATA / "workflows/invalid_cycle.json")
        codes = {item["code"] for item in captured.exception.issues}
        self.assertIn("WF_CYCLE", codes)

    def test_cycle_is_reported_even_with_other_step_errors(self) -> None:
        raw = {
            "workflow_id": "cycle_and_missing_comp",
            "version": 1,
            "steps": [
                {
                    "step_id": "a",
                    "order": 0,
                    "depends_on": ["b"],
                    "timeout_seconds": 1,
                    "resource_effects": [
                        {"resource_type": "DEVICE", "resource_id": "d", "quantity": 1}
                    ],
                },
                {
                    "step_id": "b",
                    "order": 1,
                    "depends_on": ["a"],
                    "timeout_seconds": 1,
                    "compensation": {
                        "action": "undo_b",
                        "timeout_seconds": 1,
                        "releases": ["DEVICE"],
                    },
                    "resource_effects": [
                        {"resource_type": "DEVICE", "resource_id": "d", "quantity": 1}
                    ],
                },
            ],
        }
        codes = {item["code"] for item in validate_workflow(raw)}
        self.assertIn("WF_CYCLE", codes)
        self.assertIn("WF_MISSING_COMPENSATION", codes)

    def test_invalid_workflow_is_rejected_before_store_creation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary) / "must_not_exist"
            with self.assertRaises(WorkflowValidationError):
                Engine.create(
                    store,
                    DATA / "workflows/invalid_cycle.json",
                    DATA / "requests.json",
                    DATA / "events.json",
                    DATA / "edits.json",
                )
            self.assertFalse(store.exists())


if __name__ == "__main__":
    unittest.main()
