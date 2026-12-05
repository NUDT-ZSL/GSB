import unittest

from signmath.datasynth import generate_sample
from signmath.detection import detect_key_regions
from signmath.layout import compare_layouts, full_relayout
from signmath.segments import aggregate_segments


class ComparisonNegativeTest(unittest.TestCase):
    def test_mismatch_is_reported_with_frame_and_diffs(self):
        sample = generate_sample()
        aggregates = aggregate_segments(sample, detect_key_regions(sample))
        full = full_relayout(sample, aggregates, sample.configs)

        # 人为构造“局部侧”：直接复用全量结果，但替换片段 1 的最优候选，
        # 模拟局部重排漏算导致的两侧分叉
        tampered = dict(full)
        victim = full[1]
        ranked = list(victim.ranked_evaluations)
        if len(ranked) < 2:
            self.skipTest("片段 1 候选不足，无法构造分叉")
        swapped = ranked[1]
        fake = type(victim)(
            index=victim.index,
            label=victim.label,
            start=victim.start,
            end=victim.end,
            font_name=victim.font_name,
            view_name=victim.view_name,
            passed=victim.passed,
            best_candidate_id=swapped.candidate.candidate_id,
            best_slot_name=swapped.candidate.slot_name,
            overlap_area=swapped.segment_overlap_area,
            overlap_ratio=swapped.segment_overlap_ratio,
            gaze_jump_deg=swapped.gaze_jump_deg,
            composite_score=swapped.composite_score,
            threshold_breaches=victim.threshold_breaches,
            failing_frames=victim.failing_frames,
            remediation=victim.remediation,
            ranked_evaluations=tuple([swapped] + ranked),
        )
        tampered[1] = fake

        indices = [spec.index for spec in sample.segments]
        comparison = compare_layouts(
            sample, tampered, full, recomputed=[1], indices=indices
        )
        self.assertFalse(comparison.consistent)
        self.assertTrue(comparison.frame_diffs)
        for diff in comparison.frame_diffs:
            self.assertEqual(diff.segment_index, 1)
            self.assertTrue(diff.diffs)
            self.assertNotEqual(
                diff.local_candidate_id, diff.full_candidate_id
            )


if __name__ == "__main__":
    unittest.main()
