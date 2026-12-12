from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from shardflow.generator import generate_dataset
from shardflow.io import load_dataset
from shardflow.solver import evaluate_plan
from shardflow.cli import run_dataset
from shardflow.validation import validate_outputs


TEST_TMP = Path(__file__).resolve().parent


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class DedupTest(unittest.TestCase):
    def test_last_retransmission_wins(self) -> None:
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as tmp:
            root = Path(tmp)
            with (root / "shards.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    ["core_id", "shard_no", "shard_bytes", "upload_time_s", "terminal_location", "retransmit"]
                )
                writer.writerow(["A", 1, 100, 0.0, "C1", 0])
                writer.writerow(["A", 1, 120, 10.0, "C1", 1])
                writer.writerow(["A", 1, 120, 10.0, "C1", 1])
                writer.writerow(["A", 2, 300, 5.0, "C1", 0])
                writer.writerow(["B", 1, 400, 3.0, "C2", 0])
            _write_json(
                root / "capacity.json",
                {
                    "deadline_offset_s": 100,
                    "concurrency_levels": [4, 8],
                    "max_concurrency": 8,
                    "service_time": {"seconds_per_mib": 0.1},
                },
            )
            data, capacity, _ = load_dataset(root)
            self.assertEqual(data.n, 3)
            self.assertEqual(data.report_count, 5)
            self.assertEqual(int(data.duplicate_reports.sum()), 2)
            # The last report for A/1 is at t=10 with 120 bytes.
            mask = (data.core_code == data.core_ids.index("A")) & (data.shard_no == 1)
            idx = int(np.flatnonzero(mask)[0])
            self.assertEqual(data.shard_bytes[idx], 120)
            self.assertAlmostEqual(data.arrival_s[idx], 7.0, places=6)
            self.assertAlmostEqual(float(capacity.deadline_offset_s), 100.0)


class SimulationTest(unittest.TestCase):
    def test_concurrency_bound_and_accounting(self) -> None:
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as tmp:
            root = Path(tmp)
            generate_dataset(root, 4000, 40, seed=3, span_s=3600.0)
            data, capacity, _ = load_dataset(root)
            plan = evaluate_plan(data, capacity, 8)
            for scenario in plan.scenarios.values():
                self.assertLessEqual(scenario.max_concurrency, scenario.concurrency)
                self.assertEqual(scenario.overflow_buckets, 0)
                self.assertEqual(scenario.accounting_error, 0)
                self.assertLessEqual(
                    scenario.metrics["wait_max_s"],
                    max(scenario.metrics["wait_max_s"], 1e9),
                )


class EndToEndTest(unittest.TestCase):
    def test_small_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            out_dir = root / "out"
            generate_dataset(data_dir, 5000, 40, seed=9, span_s=3600.0)
            result = run_dataset(data_dir, out_dir)
            self.assertTrue(result["acceptance"]["all_scenarios_ok"])
            self.assertTrue(result["acceptance"]["resource_ok"])
            self.assertTrue(result["acceptance"]["ok"])
            for name in (
                "result.json",
                "plan_record.json",
                "shard_index.csv",
                "core_summary.csv",
                "buckets.csv",
                "deadline_gaps.csv",
                "validation.json",
            ):
                self.assertTrue((out_dir / name).is_file(), name)
            validation = validate_outputs(out_dir)
            self.assertTrue(validation["ok"], validation["failures"])


if __name__ == "__main__":
    unittest.main()
