"""人工构造两类样本核对遮挡判定：
1. 字幕条压住指尖（应判遮挡、产生不达标帧、标注指尖部位）；
2. 字幕条完全在手势外（应判零重叠、无遮挡帧）。
"""
import unittest

from signmath.assessment import assess_segment
from signmath.config import DEFAULT_RULES
from signmath.datasynth import HandTruth, Sample, generate_sample
from signmath.geometry import Rect
from signmath.segments import aggregate_segments
from signmath.detection import detect_key_regions


def _sample_with_single_hand(tip_rect: Rect, palm_rect: Rect) -> Sample:
    """构造单片段样本：所有帧的手部真值与检测框固定为给定矩形。"""
    sample = generate_sample()
    truth = HandTruth(
        union=Rect(
            min(tip_rect.x, palm_rect.x),
            min(tip_rect.y, palm_rect.y),
            max(tip_rect.x2, palm_rect.x2) - min(tip_rect.x, palm_rect.x),
            max(tip_rect.y2, palm_rect.y2) - min(tip_rect.y, palm_rect.y),
        ),
        palm=palm_rect,
        fingertip=tip_rect,
    )
    # 直接复用样本容器，逐帧真值替换为人工构造的固定手部
    object.__setattr__(
        sample,
        "hand_truth",
        tuple(truth for _ in range(sample.frame_count)),
    )
    return sample


class OverlapAcceptanceTest(unittest.TestCase):
    def test_subtitle_pressing_fingertip_fails(self):
        # 指尖落在画面下部，与底部字幕条相交；掌根在指尖下方
        tip = Rect(50, 70, 12, 10)
        palm = Rect(46, 78, 20, 14)
        sample = _sample_with_single_hand(tip, palm)

        # 用与真值同构的检测框：在帧上直接绘制手部，保证检测框等于人工框
        for frame in sample.frames:
            frame[:] = sample.background
            frame[tip.y : tip.y2, tip.x : tip.x2] = 210
            frame[palm.y : palm.y2, palm.x : palm.x2] = 200

        detections = detect_key_regions(sample)
        aggregates = aggregate_segments(sample, detections)
        verdict = assess_segment(
            aggregates[0], sample, "大号", "标准机位", DEFAULT_RULES
        )

        # 至少存在一个压住指尖的候选，且其逐帧表标注“指尖”
        pressing = next(
            evaluation
            for evaluation in verdict.ranked_evaluations
            if evaluation.segment_overlap_area > 0
        )
        self.assertTrue(pressing.occludes_union)
        self.assertGreater(pressing.segment_overlap_ratio, 0.0)
        occluded_frames = [
            row for row in pressing.frame_occlusions if row.occludes
        ]
        self.assertTrue(occluded_frames)
        self.assertIn("指尖", occluded_frames[0].parts)

    def test_subtitle_outside_hand_passes_overlap(self):
        # 手部固定在画面顶部，任何安全区候选都不应与之重叠
        tip = Rect(50, 8, 12, 8)
        palm = Rect(48, 14, 16, 10)
        sample = _sample_with_single_hand(tip, palm)
        for frame in sample.frames:
            frame[:] = sample.background
            frame[tip.y : tip.y2, tip.x : tip.x2] = 210
            frame[palm.y : palm.y2, palm.x : palm.x2] = 200

        detections = detect_key_regions(sample)
        aggregates = aggregate_segments(sample, detections)
        verdict = assess_segment(
            aggregates[0], sample, "中号", "远景机位", DEFAULT_RULES
        )

        best = verdict.ranked_evaluations[0]
        self.assertEqual(best.segment_overlap_area, 0)
        self.assertEqual(best.segment_overlap_ratio, 0.0)
        self.assertFalse(any(row.occludes for row in best.frame_occlusions))
        self.assertEqual(
            [frame.frame_index for frame in verdict.failing_frames], []
        )


if __name__ == "__main__":
    unittest.main()
