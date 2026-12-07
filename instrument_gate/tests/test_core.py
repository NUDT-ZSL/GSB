"""Standard-library regression tests."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from gatecore.acceptance import run_acceptance
from gatecore.generator import build_dataset, dataset_fingerprint


class DeterminismTests(unittest.TestCase):
    def test_fixed_seed_dataset_fingerprint(self) -> None:
        first = build_dataset(7, "mixed")
        second = build_dataset(7, "mixed")
        self.assertEqual(dataset_fingerprint(first), dataset_fingerprint(second))


class AcceptanceTests(unittest.TestCase):
    def test_acceptance_suite(self) -> None:
        with tempfile.TemporaryDirectory(prefix="instrument-gate-tests-") as temp:
            result = run_acceptance(temp, seed=7)
            self.assertEqual(result["status"], "PASS", result)
            self.assertEqual(
                sum(not check["passed"] for check in result["checks"]), 0
            )


if __name__ == "__main__":
    unittest.main()
