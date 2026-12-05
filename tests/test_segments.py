import unittest

from signmath.datasynth import generate_sample
from signmath.detection import detect_key_regions
from signmath.segments import aggregate_segments


class SegmentBoundaryTest(unittest.TestCase):
    def test_boundaries_match_labels_and_do_not_cross(self):
        sample = generate_sample()
        aggregates = aggregate_segments(sample, detect_key_regions(sample))

        self.assertEqual(len(aggregates), len(sample.segments))
        previous_end = -1
        for aggregate, spec in zip(aggregates, sample.segments):
            self.assertEqual(aggregate.start, spec.start)
            self.assertEqual(aggregate.end, spec.end)
            self.assertEqual(
                len(aggregate.frame_bboxes), spec.end - spec.start + 1
            )
            self.assertEqual(
                len(aggregate.displacements), spec.end - spec.start + 1
            )
            # 相邻片段首尾相接但不共享帧
            self.assertEqual(aggregate.start, previous_end + 1)
            previous_end = aggregate.end

    def test_motion_metrics_present(self):
        sample = generate_sample()
        aggregates = aggregate_segments(sample, detect_key_regions(sample))
        for aggregate in aggregates:
            self.assertGreaterEqual(aggregate.max_displacement, 0.0)
            self.assertGreaterEqual(aggregate.mean_displacement, 0.0)
            self.assertGreater(aggregate.height_span_ratio, 0.0)
            self.assertLessEqual(aggregate.height_span_ratio, 1.0)
            self.assertFalse(aggregate.union_bbox.is_empty)


if __name__ == "__main__":
    unittest.main()
