from __future__ import annotations

import unittest

from photo_repartition.models import DirectoryEstimate, ReplicaRecord
from photo_repartition.subpartition import (
    build_split_plan,
    identify_overloaded,
    salted_bucket,
)


def _record(index: int, label: str, size: int = 100) -> ReplicaRecord:
    return ReplicaRecord(
        replica_id=f"r{index:04d}",
        file_path=f"archive/{label}/shot_{index:04d}.jpg",
        size_bytes=size,
        shot_date="2026-01-01",
        directory_label=label,
    )


class SubPartitionTest(unittest.TestCase):
    def test_salted_bucket_is_deterministic_and_in_range(self) -> None:
        first = salted_bucket("r0001", "dir-a", "salt", 4)
        second = salted_bucket("r0001", "dir-a", "salt", 4)

        self.assertEqual(first, second)
        self.assertIn(first, range(4))
        self.assertNotEqual(
            salted_bucket("r0001", "dir-a", "salt", 4),
            salted_bucket("r0001", "dir-a", "different-salt", 4),
        )

    def test_split_plan_partitions_without_loss_or_duplication(self) -> None:
        records = tuple(_record(index, "hot", size=index + 1) for index in range(100))
        estimates = {
            "hot": DirectoryEstimate(
                directory_label="hot",
                sample_count=100,
                sampled_bytes=5_050,
                estimated_bytes=5_050,
                true_bytes=5_050,
                relative_error=0.0,
                low_confidence=False,
                effective_bytes=5_050,
            )
        }
        decisions = identify_overloaded(
            estimates, true_average_bytes=1_000, threshold=1.5
        )
        plan_first = build_split_plan(records, decisions, salt="salt-1")
        plan_second = build_split_plan(records, decisions, salt="salt-1")

        self.assertEqual(plan_first, plan_second)
        subpartitions = plan_first["hot"]
        all_ids = [
            replica_id
            for subpartition in subpartitions
            for replica_id in subpartition.replica_ids
        ]
        self.assertEqual(sorted(all_ids), sorted(record.replica_id for record in records))
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertEqual(
            sum(subpartition.total_bytes for subpartition in subpartitions), 5_050
        )


if __name__ == "__main__":
    unittest.main()
