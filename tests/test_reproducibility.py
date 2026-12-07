import json
import tempfile
import unittest
from pathlib import Path

from prefetch_orchestrator.generator import generate_scenario
from prefetch_orchestrator.ledger import (
    finalize_ledger,
    run_scenario,
    verify_ledger,
    write_outputs,
)
from prefetch_orchestrator.model import canonical_json, read_json


class ReproducibilityTests(unittest.TestCase):
    def test_same_seed_generates_identical_scenario(self):
        left = generate_scenario(20261208)
        right = generate_scenario(20261208)
        self.assertEqual(canonical_json(left), canonical_json(right))

    def test_same_input_recomputes_identical_ledger(self):
        scenario = generate_scenario(20261208)
        left = finalize_ledger(run_scenario(scenario))
        right = finalize_ledger(run_scenario(scenario))
        self.assertEqual(canonical_json(left), canonical_json(right))
        self.assertEqual(
            left["integrity"]["payload_sha256"],
            right["integrity"]["payload_sha256"],
        )

    def test_verify_accepts_matching_ledger_and_rejects_tampering(self):
        scenario = generate_scenario(20261208)
        result = run_scenario(scenario)
        ledger = finalize_ledger(result)
        report = verify_ledger(result, ledger)
        self.assertTrue(report["ok"])
        tampered = json.loads(json.dumps(ledger))
        tampered["queue"]["summary"]["accepted_sample_count"] = 999
        report = verify_ledger(result, tampered)
        self.assertFalse(report["ok"])

    def test_output_files_are_byte_reproducible(self):
        scenario = generate_scenario(20261208)
        result = run_scenario(scenario)
        with tempfile.TemporaryDirectory() as first:
            with tempfile.TemporaryDirectory() as second:
                write_outputs(Path(first), scenario, result)
                write_outputs(Path(second), scenario, result)
                for name in ["input.json", "ledger.json", "ledger.md", "timeline.csv"]:
                    left = (Path(first) / name).read_bytes()
                    right = (Path(second) / name).read_bytes()
                    self.assertEqual(left, right, name)
                persisted_input = read_json(Path(first) / "input.json")
                self.assertEqual(
                    canonical_json(persisted_input), canonical_json(scenario)
                )


if __name__ == "__main__":
    unittest.main()
