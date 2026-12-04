import math
import unittest

import numpy as np

from puppet_skinning.generator import make_sample
from puppet_skinning.mathutil import quat_from_axis_angle
from puppet_skinning.pipeline import AnalysisPipeline


class IncrementalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sample = make_sample(seed=20260214)
        self.pipeline = AnalysisPipeline(self.sample, 0.8)
        self.pipeline.ensure_all()
        self.pipeline.verify_against_full_recompute()
        self.pipeline.reset_run_counters()

    def test_single_frame_pose_update_reuses_unaffected_frames(self) -> None:
        target = 8
        cache_before = {idx: id(a) for idx, a in self.pipeline.cache.items()}
        positions_before = {idx: a.lbs.positions.copy() for idx, a in self.pipeline.cache.items()}
        new_angle = 200.0
        self.pipeline.update_pose(
            target,
            rotations={
                "forearm": quat_from_axis_angle(self.sample.twist_axis, math.radians(new_angle))
            },
            twist_angle_deg=new_angle,
        )
        stats = self.pipeline.stats_snapshot()
        self.assertEqual(stats["palette_recomputed_frames"], [target])
        self.assertEqual(stats["deformation_recomputed_frames"], [target])
        self.assertEqual(stats["frames_recomputed"], 1)
        self.assertEqual(stats["palette_builds"], 1)
        for idx in range(self.pipeline.frame_count):
            if idx != target:
                self.assertEqual(id(self.pipeline.cache[idx]), cache_before[idx])
                np.testing.assert_array_equal(
                    self.pipeline.cache[idx].lbs.positions, positions_before[idx]
                )
        consistency = self.pipeline.verify_against_full_recompute()
        self.assertTrue(consistency["ok"], consistency)
        self.assertEqual(consistency["max_lbs_position_error"], 0.0)

    def test_threshold_update_recomputes_metrics_only(self) -> None:
        self.pipeline.reset_run_counters()
        positions_before = {idx: a.lbs.positions.copy() for idx, a in self.pipeline.cache.items()}
        self.pipeline.set_threshold(0.5)
        stats = self.pipeline.stats_snapshot()
        self.assertEqual(stats["palette_recomputed_frames"], [])
        self.assertEqual(stats["deformation_recomputed_frames"], [])
        self.assertEqual(stats["palette_builds"], 0)
        self.assertEqual(stats["lbs_evaluations"], 0)
        self.assertEqual(stats["dqs_evaluations"], 0)
        self.assertEqual(stats["metric_evaluations"], self.pipeline.frame_count)
        self.assertEqual(
            sorted(stats["metric_recomputed_frames"]), list(range(self.pipeline.frame_count))
        )
        for idx in range(self.pipeline.frame_count):
            np.testing.assert_array_equal(
                positions_before[idx], self.pipeline.cache[idx].lbs.positions
            )
        consistency = self.pipeline.verify_against_full_recompute()
        self.assertTrue(consistency["ok"], consistency)
        self.assertTrue(consistency["bitwise_lbs_positions_equal"])

    def test_collapse_flags_change_after_threshold_update(self) -> None:
        before = [self.pipeline.cache[i].metrics.collapse_mask.copy() for i in range(self.pipeline.frame_count)]
        self.pipeline.set_threshold(0.5)
        self.assertTrue(
            any(
                not np.array_equal(before[i], self.pipeline.cache[i].metrics.collapse_mask)
                for i in range(self.pipeline.frame_count)
            )
        )


if __name__ == "__main__":
    unittest.main()

