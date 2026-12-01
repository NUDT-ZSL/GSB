from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from seedbed_kernel.generator import generate_dataset
from seedbed_kernel.incremental import run_incremental
from seedbed_kernel.kernel import run_kernel
from seedbed_kernel.models import KernelConfig
from seedbed_kernel.persistence import persist_run, read_history


def _config() -> KernelConfig:
    return KernelConfig(
        bandwidth_mbps=12.0,
        cpu_budget_ms=100_000.0,
        sample_max_rows=64,
        block_sizes=(512, 1024),
        algorithms=("store", "zlib-1", "zlib-6"),
    )


class IncrementalPersistenceTests(unittest.TestCase):
    def test_incremental_replans_only_affected_and_matches_full(self) -> None:
        dataset = generate_dataset(
            seed=55, pools=4, records_per_pool=16, append_batches=2
        )
        report = run_incremental(dataset, _config())
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["batches"]), 2)
        first = report["batches"][0]
        expected_affected = {
            record.pool_id
            for record in dataset.append_batches[0].records
        }
        self.assertEqual(len(first["affected_partition_ids"]), len(expected_affected))
        self.assertGreater(first["unaffected_partition_count"], 0)
        self.assertTrue(first["aggregate_comparison"]["passed"])
        self.assertTrue(first["plan_comparison"]["matched"])
        self.assertEqual(
            first["incremental_work"]["record_count"],
            len(dataset.append_batches[0].records),
        )
        self.assertTrue(first["affected_decisions"])
        second = report["batches"][1]
        correction = next(
            record
            for record in dataset.append_batches[1].records
            if record.resend
        )
        correction_window = (
            correction.timestamp - dataset.query.start_ts
        ) // dataset.query.window_seconds
        correction_partition = (
            f"{correction.pool_id}@"
            f"{dataset.query.start_ts + correction_window * dataset.query.window_seconds}"
        )
        self.assertIn(
            correction_partition,
            second["affected_partition_ids"],
            "a correction batch must mark its existing time-window partition",
        )
        self.assertTrue(second["aggregate_comparison"]["passed"])

    def test_persistence_keeps_decisions_history_and_diagnosis(self) -> None:
        dataset = generate_dataset(
            seed=8, pools=4, records_per_pool=8, append_batches=0
        )
        report_one = run_kernel(dataset, _config())
        report_two = run_kernel(dataset, _config())
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            persist_run(report_one, output)
            first_history = read_history(output)
            self.assertEqual(len(first_history), 1)
            self.assertIn(
                "insufficient_history",
                {
                    item["cause"]
                    for item in report_one["diagnosis"]["partitions"]
                },
            )
            persist_run(report_two, output)
            second_history = read_history(output)
            self.assertEqual(len(second_history), 2)
            self.assertTrue((output / "run_report.json").exists())
            self.assertTrue((output / "partition_metrics.csv").exists())
            self.assertTrue((output / "decisions.csv").exists())
            self.assertTrue((output / "aggregates.csv").exists())
            self.assertTrue((output / "consistency.json").exists())
            self.assertEqual(len(list((output / "runs").glob("*.json"))), 2)
            latest = json.loads(
                (output / "latest_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                {item["cause"] for item in latest["diagnosis"]["partitions"]},
                {"healthy"},
            )
            saved = json.loads(
                (output / "run_report.json").read_text(encoding="utf-8")
            )
            partition = saved["partitions"][0]
            self.assertIn("candidates", partition["decision"])
            self.assertIn("data_signature", partition["stats"])
            self.assertIn("compression_ratio", partition["execution"])

    def test_diagnosis_distinguishes_data_drift_from_stable_failure(self) -> None:
        failing_config = KernelConfig(
            cpu_budget_ms=100_000.0,
            min_compression_ratio=1000.0,
            sample_max_rows=32,
            block_sizes=(256,),
            algorithms=("store", "zlib-6"),
        )
        first_dataset = generate_dataset(
            seed=1, pools=2, records_per_pool=6, append_batches=0
        )
        second_dataset = generate_dataset(
            seed=2, pools=2, records_per_pool=6, append_batches=0
        )
        first = run_kernel(first_dataset, failing_config)
        second = run_kernel(second_dataset, failing_config)
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            persist_run(first, output)
            persist_run(second, output)
            summary = json.loads(
                (output / "latest_summary.json").read_text(encoding="utf-8")
            )
            causes = {
                item["cause"]
                for item in summary["diagnosis"]["partitions"]
            }
            self.assertEqual(causes, {"data_characteristics_changed"})


if __name__ == "__main__":
    unittest.main()
