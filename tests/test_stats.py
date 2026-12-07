from __future__ import annotations

import unittest

from photo_repartition.models import DirectoryStat
from photo_repartition.stats import evaluate_skew


class SkewEvaluationTest(unittest.TestCase):
    def test_aligned_dimensions(self) -> None:
        stats = {
            "hot": DirectoryStat("hot", replica_count=100, total_bytes=10_000),
            "cold": DirectoryStat("cold", replica_count=10, total_bytes=1_000),
        }

        result = evaluate_skew(stats)

        self.assertTrue(result["dimensions_aligned"])
        self.assertEqual(result["dominant_dimension"], "一致")
        self.assertEqual(result["byte_heaviest_directory"], "hot")
        self.assertEqual(result["count_heaviest_directory"], "hot")

    def test_misaligned_dimensions_marks_dominant_dimension(self) -> None:
        stats = {
            "many_small": DirectoryStat("many_small", replica_count=100, total_bytes=1_000),
            "few_huge": DirectoryStat("few_huge", replica_count=10, total_bytes=10_000),
        }

        result = evaluate_skew(stats)

        self.assertFalse(result["dimensions_aligned"])
        self.assertEqual(result["byte_heaviest_directory"], "few_huge")
        self.assertEqual(result["count_heaviest_directory"], "many_small")
        self.assertEqual(result["dominant_dimension"], "字节倾斜")


if __name__ == "__main__":
    unittest.main()
