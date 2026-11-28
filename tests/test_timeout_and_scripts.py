from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lab_saga.engine import Engine
from lab_saga.model import write_json
from lab_saga.reporting import compare_with_baseline, compare_with_reference

ROOT = Path(__file__).resolve().parents[1]


def simple_workflow() -> dict:
    return {
        "workflow_id": "timeout_demo",
        "name": "timeout demo",
        "version": 1,
        "steps": [
            {
                "order": 0,
                "step_id": "hold_device",
                "service": "equipment",
                "depends_on": [],
                "inputs": ["device_id"],
                "outputs": ["lease_id"],
                "timeout_seconds": 10,
                "compensation": {
                    "action": "release_device",
                    "service": "equipment",
                    "timeout_seconds": 5,
                    "releases": ["DEVICE"],
                },
                "resource_effects": [
                    {
                        "resource_type": "DEVICE",
                        "resource_id": "{device_id}",
                        "quantity": 1,
                    }
                ],
            }
        ],
    }


class TimeoutTests(unittest.TestCase):
    def test_timeout_cancels_at_step_boundary_before_late_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workflow = root / "workflow.json"
            requests = root / "requests.json"
            events = root / "events.json"
            edits = root / "edits.json"
            write_json(workflow, simple_workflow())
            write_json(
                requests,
                {
                    "requests": [
                        {
                            "request_id": "R1",
                            "transaction_id": "TX-TIMEOUT",
                            "department": "计算机学院",
                            "resource_type": "GPU_LAB",
                            "device_id": "GPU-01",
                            "created_at": 0,
                        }
                    ]
                },
            )
            write_json(
                events,
                {
                    "events": [
                        {
                            "event_id": "E1",
                            "position": 1,
                            "transaction_id": "TX-TIMEOUT",
                            "logical_time": 15000,
                            "type": "step_result",
                            "step_id": "hold_device",
                            "status": "success",
                            "output": {"lease_id": "L1"},
                        }
                    ]
                },
            )
            write_json(edits, {"edits": []})
            result = Engine.create(
                root / "store", workflow, requests, events, edits
            ).run()
        transaction = result["transactions"][0]
        self.assertEqual(transaction["status"], "COMPENSATED")
        self.assertEqual(transaction["abort"]["kind"], "TIMEOUT_CANCEL")
        self.assertEqual(transaction["abort"]["logical_time"], 10000)
        self.assertEqual(result["event_rejections"][0]["code"], "TX_NOT_RUNNING")
        self.assertEqual(result["current_resource_occupancy"], [])


class IndependentScriptTests(unittest.TestCase):
    def test_full_baseline_and_reference_match_kernel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = root / "store"
            baseline_path = root / "baseline.json"
            reference_path = root / "reference.json"
            run = Engine.create(
                store,
                ROOT / "data/workflows/campus_lab_booking.json",
                ROOT / "data/requests.json",
                ROOT / "data/events.json",
                ROOT / "data/edits.json",
            ).run()
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/run_full_baseline.py"),
                    "--output",
                    str(baseline_path),
                ],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/run_idempotent_reference.py"),
                    "--output",
                    str(reference_path),
                ],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            reference = json.loads(reference_path.read_text(encoding="utf-8"))
        self.assertTrue(compare_with_baseline(run, baseline)["passed"])
        self.assertTrue(compare_with_reference(run, reference)["passed"])


if __name__ == "__main__":
    unittest.main()
