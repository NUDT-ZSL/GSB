from __future__ import annotations

import unittest

from pipeline_stats.stats import (
    build_equi_depth_histogram,
    estimate_ndv,
    stale_degree,
)


class HistogramTests(unittest.TestCase):
    def test_equal_depth_quantile_buckets(self) -> None:
        histogram = build_equi_depth_histogram(range(1, 11), 3)

        self.assertEqual(histogram["effective_buckets"], 3)
        self.assertEqual([bucket["count"] for bucket in histogram["buckets"]], [3, 3, 4])
        self.assertEqual(
            [(bucket["lower"], bucket["upper"]) for bucket in histogram["buckets"]],
            [(1, 3), (4, 6), (7, 10)],
        )
        self.assertEqual(histogram["counts_sum"], 10)
        self.assertEqual(
            [boundary["value"] for boundary in histogram["boundaries"]],
            [1, 4, 7, 10],
        )

    def test_bucket_count_degrades_to_sample_size(self) -> None:
        histogram = build_equi_depth_histogram(["a", "b"], 8)

        self.assertEqual(histogram["effective_buckets"], 2)
        self.assertEqual([bucket["count"] for bucket in histogram["buckets"]], [1, 1])
        self.assertEqual(histogram["counts_sum"], 2)

    def test_every_sample_belongs_to_one_rank_bucket(self) -> None:
        values = [5, 5, 5, 7, 8, 8, 10, 12, 12, 20, 20]
        histogram = build_equi_depth_histogram(values, 4)

        self.assertEqual(histogram["counts_sum"], len(values))
        self.assertEqual(
            histogram["buckets"][-1]["end_rank_exclusive"],
            len(values),
        )
        for previous, current in zip(histogram["buckets"], histogram["buckets"][1:]):
            self.assertEqual(previous["end_rank_exclusive"], current["start_rank"])


class NDVTests(unittest.TestCase):
    def test_low_cardinality_is_exact(self) -> None:
        ndv = estimate_ndv(
            ["gas", "oil", "gas", "gas"],
            population_rows=1000,
            low_cardinality_threshold=8,
        )

        self.assertTrue(ndv["exact"])
        self.assertEqual(ndv["estimate"], 2)
        self.assertEqual(ndv["uncertainty_interval"], [2, 2])
        frequencies = {
            row["value"]: row["count"] for row in ndv["value_frequencies"]
        }
        self.assertEqual(frequencies, {"gas": 3, "oil": 1})

    def test_high_cardinality_is_extrapolated_with_interval(self) -> None:
        sample = [f"value-{index}" for index in range(100)]
        ndv = estimate_ndv(
            sample,
            population_rows=10000,
            low_cardinality_threshold=8,
        )

        self.assertFalse(ndv["exact"])
        self.assertEqual(ndv["method"], "sample_ratio_extrapolation")
        self.assertGreaterEqual(ndv["estimate"], ndv["sample_distinct"])
        self.assertLessEqual(ndv["upper"], 10000)
        self.assertLess(ndv["lower"], ndv["upper"])


class StaleDegreeTests(unittest.TestCase):
    def test_distribution_shift_raises_stale_degree(self) -> None:
        old_histogram = build_equi_depth_histogram(range(1, 21), 4)
        new_histogram = build_equi_depth_histogram(range(11, 31), 4)
        old_ndv = estimate_ndv(list(range(1, 21)), 20)
        new_ndv = estimate_ndv(list(range(11, 31)), 20)

        unchanged = stale_degree(
            {"c": old_histogram},
            {"c": old_ndv},
            {"c": old_histogram},
            {"c": old_ndv},
        )
        shifted = stale_degree(
            {"c": old_histogram},
            {"c": old_ndv},
            {"c": new_histogram},
            {"c": new_ndv},
        )

        self.assertEqual(unchanged["degree"], 0.0)
        self.assertGreater(shifted["degree"], 0.2)


if __name__ == "__main__":
    unittest.main()

