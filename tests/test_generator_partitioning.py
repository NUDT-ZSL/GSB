from __future__ import annotations

import unittest

from seedbed_kernel.generator import generate_dataset
from seedbed_kernel.models import MonitoringRecord, QueryRequest
from seedbed_kernel.partitioning import partition_records, partition_stats


class GeneratorAndPartitioningTests(unittest.TestCase):
    def test_generator_is_deterministic(self) -> None:
        first = generate_dataset(
            seed=1234,
            scenario="mixed",
            pools=6,
            records_per_pool=24,
            append_batches=2,
        )
        second = generate_dataset(
            seed=1234,
            scenario="mixed",
            pools=6,
            records_per_pool=24,
            append_batches=2,
        )
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(
            set(first.profiles.values()),
            {
                "low_repetition",
                "high_repetition",
                "resend",
                "missing",
            },
        )

    def test_mixed_dataset_has_resends_and_missing_values(self) -> None:
        dataset = generate_dataset(
            seed=99, records_per_pool=24, append_batches=1
        )
        self.assertTrue(any(record.resend for record in dataset.records))
        self.assertTrue(
            any(
                record.dissolved_oxygen is None
                or record.temperature is None
                or record.ph is None
                for record in dataset.records
            )
        )
        low_pool = dataset.profiles["P01"]
        high_pool = next(
            pool
            for pool, profile in dataset.profiles.items()
            if profile == "high_repetition"
        )
        self.assertEqual(low_pool, "low_repetition")
        low_stats = partition_stats(
            [record for record in dataset.records if record.pool_id == "P01"]
        )
        high_stats = partition_stats(
            [
                record
                for record in dataset.records
                if record.pool_id == high_pool
            ]
        )
        self.assertGreater(
            high_stats["repeated_payload_ratio"],
            low_stats["repeated_payload_ratio"],
        )

    def test_partition_counts_add_up_row_by_row(self) -> None:
        dataset = generate_dataset(
            seed=7, pools=5, records_per_pool=17, append_batches=2
        )
        partitions, unassigned = partition_records(
            dataset.records, dataset.query
        )
        assigned = sum(len(items) for items in partitions.values())
        self.assertEqual(assigned + len(unassigned), len(dataset.records))
        all_ids = {
            record.record_id
            for items in partitions.values()
            for record in items
        }
        self.assertEqual(len(all_ids), assigned)
        for items in partitions.values():
            self.assertTrue(all(item.pool_id == items[0].pool_id for item in items))

    def test_unassigned_records_are_visible(self) -> None:
        query = QueryRequest(
            query_id="q",
            window_seconds=60,
            start_ts=0,
            end_ts=60,
            pool_ids=("P01",),
        )
        records = [
            MonitoringRecord("a", "P01", 5, 7.0, 22.0, 7.1, arrival_order=0),
            MonitoringRecord("b", "P02", 5, 7.0, 22.0, 7.1, arrival_order=1),
            MonitoringRecord("c", "P01", 60, 7.0, 22.0, 7.1, arrival_order=2),
        ]
        partitions, unassigned = partition_records(records, query)
        self.assertEqual(len(partitions), 1)
        self.assertEqual(
            [record.record_id for record in unassigned], ["b", "c"]
        )


if __name__ == "__main__":
    unittest.main()
