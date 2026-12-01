from __future__ import annotations

import math
import unittest

from seedbed_kernel.aggregation import aggregate_records, resolve_resends
from seedbed_kernel.compression import compress_bytes, decompress_bytes
from seedbed_kernel.generator import generate_dataset
from seedbed_kernel.kernel import run_kernel
from seedbed_kernel.models import KernelConfig, MonitoringRecord, QueryRequest
from seedbed_kernel.serialization import (
    deserialize_records,
    serialize_records,
    split_ndjson_blocks,
)


class CompressionAggregationTests(unittest.TestCase):
    def test_all_codecs_are_lossless_at_block_boundaries(self) -> None:
        dataset = generate_dataset(
            seed=17, pools=4, records_per_pool=20, append_batches=0
        )
        raw = serialize_records(dataset.records)
        for block_size in (128, 512, 4096):
            blocks = split_ndjson_blocks(raw, block_size)
            self.assertEqual(b"".join(blocks), raw)
            for algorithm in (
                "store",
                "zlib-1",
                "zlib-6",
                "zlib-9",
                "bz2-9",
                "lzma-6",
            ):
                restored = b"".join(
                    decompress_bytes(
                        compress_bytes(block, algorithm), algorithm
                    )
                    for block in blocks
                )
                self.assertEqual(restored, raw)
                self.assertEqual(
                    [record.to_dict() for record in deserialize_records(restored)],
                    [record.to_dict() for record in dataset.records],
                )

    def test_latest_resend_wins(self) -> None:
        records = [
            MonitoringRecord(
                "old", "P01", 10, 5.0, 20.0, 7.0, False, arrival_order=1
            ),
            MonitoringRecord(
                "new", "P01", 10, 8.0, 26.0, 7.8, True, arrival_order=9
            ),
        ]
        resolved, resend_count = resolve_resends(records)
        self.assertEqual([record.record_id for record in resolved], ["new"])
        self.assertEqual(resend_count, 1)
        query = QueryRequest("q", 60, 0, 60, ("P01",))
        rows = aggregate_records(records, query)
        self.assertEqual(rows[0]["record_count"], 1)
        self.assertEqual(rows[0]["raw_record_count"], 2)
        self.assertEqual(rows[0]["resend_selected_count"], 1)
        self.assertEqual(rows[0]["metrics"]["dissolved_oxygen"]["mean"], 8.0)

    def test_missing_values_do_not_enter_means_or_extremes(self) -> None:
        records = [
            MonitoringRecord("a", "P01", 1, 4.0, None, None, arrival_order=0),
            MonitoringRecord("b", "P01", 2, 8.0, None, 7.0, arrival_order=1),
        ]
        query = QueryRequest("q", 60, 0, 60, ("P01",))
        row = aggregate_records(records, query)[0]
        oxygen = row["metrics"]["dissolved_oxygen"]
        self.assertEqual(oxygen["count"], 2)
        self.assertEqual(oxygen["mean"], 6.0)
        self.assertEqual(oxygen["min"], 4.0)
        self.assertEqual(oxygen["max"], 8.0)
        temperature = row["metrics"]["temperature"]
        self.assertEqual(temperature["count"], 0)
        self.assertIsNone(temperature["mean"])
        self.assertIsNone(temperature["min"])
        self.assertEqual(temperature["missing"], 2)

    def test_compressed_result_matches_reference_and_formulas(self) -> None:
        dataset = generate_dataset(
            seed=31, pools=6, records_per_pool=18, append_batches=0
        )
        config = KernelConfig(
            bandwidth_mbps=8.0,
            cpu_budget_ms=100_000.0,
            sample_max_rows=64,
            block_sizes=(512, 1024),
            algorithms=("store", "zlib-6", "bz2-9"),
        )
        report = run_kernel(dataset, config)
        repeated = run_kernel(dataset, config)
        self.assertTrue(report["input"]["assignment_consistent"])
        self.assertTrue(report["consistency"]["passed"])
        self.assertEqual(
            report["decision_signature"], repeated["decision_signature"]
        )
        self.assertEqual(
            report["consistency"]["groups_expected"],
            len(report["aggregates"]),
        )
        self.assertEqual(
            report["consistency"]["group_rows_checked"],
            len(report["reference"]["aggregates"]),
        )
        throughput = report["throughput"]
        expected_ratio = (
            throughput["raw_bytes"] / throughput["compressed_bytes"]
        )
        self.assertAlmostEqual(
            throughput["compression_ratio"], expected_ratio, places=12
        )
        expected_transfer = (
            throughput["compressed_bytes"]
            * 8.0
            / (config.bandwidth_mbps * 1_000_000.0)
        )
        self.assertAlmostEqual(
            throughput["transfer_seconds_estimated"],
            expected_transfer,
            places=12,
        )
        expected_effective = throughput["record_count"] / (
            throughput["wall_seconds"] + expected_transfer
        )
        self.assertAlmostEqual(
            throughput["effective_throughput_records_per_second"],
            expected_effective,
            places=8,
        )
        self.assertAlmostEqual(
            throughput["cpu_utilization_percent"],
            throughput["cpu_seconds"]
            / throughput["wall_seconds"]
            * 100.0,
            places=8,
        )
        for partition in report["partitions"]:
            decision = partition["decision"]
            self.assertIn(decision["algorithm"], config.algorithms)
            self.assertIn(decision["block_size"], config.block_sizes)
            self.assertGreater(decision["selected_estimate"]["sample_rows"], 0)
            self.assertTrue(partition["execution"]["payload_verified"])
            self.assertEqual(
                decision["feature_basis"]["record_count"],
                partition["record_count"],
            )

    def test_zero_cpu_budget_is_marked_not_met(self) -> None:
        dataset = generate_dataset(
            seed=4, pools=2, records_per_pool=10, append_batches=0
        )
        config = KernelConfig(
            cpu_budget_ms=0.0,
            sample_max_rows=16,
            block_sizes=(256,),
            algorithms=("store", "zlib-6"),
        )
        report = run_kernel(dataset, config)
        self.assertFalse(report["budget"]["within_budget"])
        self.assertFalse(report["passed"])
        self.assertTrue(report["budget"]["unmet_partitions"])
        self.assertTrue(
            all(
                "global_cpu_budget_exceeded" in item["reasons"]
                for item in report["budget"]["unmet_partitions"]
            )
        )

    def test_reference_mean_is_analytically_correct(self) -> None:
        records = [
            MonitoringRecord("a", "P01", 10, 4.0, 20.0, 7.0, arrival_order=0),
            MonitoringRecord("b", "P01", 20, 6.0, 24.0, 8.0, arrival_order=1),
        ]
        query = QueryRequest("q", 60, 0, 60, ("P01",))
        rows = aggregate_records(records, query)
        self.assertAlmostEqual(
            rows[0]["metrics"]["dissolved_oxygen"]["mean"],
            math.fsum([4.0, 6.0]) / 2,
        )
        self.assertAlmostEqual(
            rows[0]["metrics"]["temperature"]["mean"], 22.0
        )
        self.assertAlmostEqual(rows[0]["metrics"]["ph"]["mean"], 7.5)


if __name__ == "__main__":
    unittest.main()
