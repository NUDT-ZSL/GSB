import unittest

import numpy as np

from puppet_skinning.generator import make_sample
from puppet_skinning.pipeline import AnalysisPipeline


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sample = make_sample(seed=20260214)
        self.pipeline = AnalysisPipeline(self.sample, 0.8)
        self.pipeline.ensure_all()

    def test_bind_frame_ratios_are_one(self) -> None:
        analysis = self.pipeline.cache[0]
        np.testing.assert_allclose(analysis.metrics.volume_ratio, 1.0, atol=1e-12)
        np.testing.assert_allclose(analysis.metrics.perimeter_ratio, 1.0, atol=1e-12)
        self.assertEqual(analysis.metrics.collapsed_vertices, [])

    def test_collapse_begins_at_large_twist(self) -> None:
        frame45 = self.pipeline.cache[3]
        frame60 = self.pipeline.cache[4]
        frame180 = self.pipeline.cache[8]
        self.assertEqual(len(frame45.metrics.collapsed_vertices), 0)
        self.assertGreater(len(frame60.metrics.collapsed_vertices), 0)
        self.assertGreater(len(frame180.metrics.collapsed_vertices), 0)
        self.assertAlmostEqual(frame60.metrics.min_volume_ratio, 0.75, places=10)
        self.assertAlmostEqual(frame180.metrics.min_volume_ratio, 0.0, places=10)
        self.assertAlmostEqual(frame180.metrics.max_collapse_ratio, 1.0, places=10)
        # Every collapsed vertex belongs to the eligible twist region.
        self.assertTrue(
            np.all(frame180.metrics.twist_region_mask[frame180.metrics.collapsed_vertices])
        )

    def test_collapse_threshold_is_configurable(self) -> None:
        pipeline = AnalysisPipeline(self.sample, 0.5)
        pipeline.ensure_all()
        strict_count = sum(len(pipeline.cache[i].metrics.collapsed_vertices) for i in range(pipeline.frame_count))
        loose_count = sum(
            len(self.pipeline.cache[i].metrics.collapsed_vertices)
            for i in range(self.pipeline.frame_count)
        )
        self.assertLess(strict_count, loose_count)

    def test_dqs_improves_collapsed_volume_and_reports_deviation(self) -> None:
        analysis = self.pipeline.cache[8]
        collapsed = np.asarray(analysis.metrics.collapsed_vertices, dtype=int)
        self.assertEqual(collapsed.size, 48)
        self.assertEqual(analysis.comparison.positive_count, int(collapsed.size))
        self.assertEqual(analysis.comparison.negative_count, 0)
        self.assertGreater(analysis.comparison.mean_volume_improvement, 0.5)
        self.assertAlmostEqual(analysis.comparison.dqs_min_volume_ratio, 1.0, places=10)
        self.assertGreater(analysis.comparison.mean_position_deviation, 0.0)
        self.assertGreater(np.max(analysis.comparison.position_deviation), 0.0)

    def test_offset_frame_reports_new_bbox_escapes(self) -> None:
        analysis = self.pipeline.cache[6]
        self.assertGreater(analysis.comparison.new_outside_count, 0)
        self.assertTrue(np.any(analysis.comparison.new_outside_bbox))
        # New escapes are DQS-only by definition.
        self.assertTrue(
            np.all(
                analysis.comparison.dqs_outside_bbox[analysis.comparison.new_outside_bbox]
            )
        )
        self.assertTrue(
            np.all(
                ~analysis.comparison.lbs_outside_bbox[analysis.comparison.new_outside_bbox]
            )
        )

    def test_per_vertex_improvement_labels_match_sign(self) -> None:
        analysis = self.pipeline.cache[7]
        improvement = analysis.comparison.volume_improvement[
            np.asarray(analysis.metrics.collapsed_vertices, dtype=int)
        ]
        labels = analysis.comparison.improvement_label
        self.assertEqual(len(labels), len(improvement))
        for delta, label in zip(improvement, labels):
            if delta > 1e-9:
                self.assertEqual(label, "positive")
            elif delta < -1e-9:
                self.assertEqual(label, "negative")
            else:
                self.assertEqual(label, "zero")


if __name__ == "__main__":
    unittest.main()

