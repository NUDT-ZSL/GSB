import unittest

from signmath.datasynth import SegmentConfig, generate_sample
from signmath.detection import detect_key_regions
from signmath.layout import full_relayout, local_relayout
from signmath.segments import aggregate_segments


class RelayoutConsistencyTest(unittest.TestCase):
    def setUp(self):
        self.sample = generate_sample()
        self.aggregates = aggregate_segments(
            self.sample, detect_key_regions(self.sample)
        )
        self.baseline = full_relayout(
            self.sample, self.aggregates, self.sample.configs
        )

    def test_local_matches_full_for_view_revision(self):
        configs = dict(self.sample.configs)
        configs[1] = SegmentConfig("中号", "远景机位")
        local, comparison = local_relayout(
            self.sample, self.aggregates, configs, self.baseline, 1
        )
        full = full_relayout(self.sample, self.aggregates, configs)

        self.assertTrue(comparison.consistent)
        self.assertEqual(comparison.frame_diffs, ())
        self.assertEqual(comparison.recomputed_segments, (0, 1, 2))
        self.assertEqual(comparison.reused_segments, (3, 4, 5))
        for index in configs:
            self.assertEqual(
                local[index].best_candidate_id,
                full[index].best_candidate_id,
            )

    def test_local_matches_full_for_font_revision_at_boundary(self):
        configs = dict(self.sample.configs)
        configs[0] = SegmentConfig("小号", "标准机位")
        local, comparison = local_relayout(
            self.sample, self.aggregates, configs, self.baseline, 0
        )
        full = full_relayout(self.sample, self.aggregates, configs)

        self.assertTrue(comparison.consistent)
        self.assertEqual(comparison.recomputed_segments, (0, 1))
        self.assertEqual(comparison.reused_segments, (2, 3, 4, 5))
        for index in configs:
            self.assertEqual(
                local[index].best_candidate_id,
                full[index].best_candidate_id,
            )

    def test_unrevised_segments_reuse_baseline_objects(self):
        configs = dict(self.sample.configs)
        configs[2] = SegmentConfig("中号", "远景机位")
        local, _ = local_relayout(
            self.sample, self.aggregates, configs, self.baseline, 2
        )
        self.assertIs(local[4], self.baseline[4])
        self.assertIs(local[5], self.baseline[5])


if __name__ == "__main__":
    unittest.main()
