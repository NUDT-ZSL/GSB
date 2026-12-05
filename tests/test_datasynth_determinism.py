import unittest

import numpy as np

from signmath.datasynth import (
    FRAMES_PER_SEGMENT,
    generate_sample,
)
from signmath.pipeline import determinism_check


class DeterminismTest(unittest.TestCase):
    def test_same_seed_byte_identical(self):
        result = determinism_check()
        self.assertTrue(result["frames_byte_identical"])
        self.assertTrue(result["background_byte_identical"])
        self.assertTrue(result["truth_rect_identical"])

    def test_different_seed_differs(self):
        first = generate_sample(seed=1)
        second = generate_sample(seed=2)
        self.assertFalse(np.array_equal(first.frames, second.frames))

    def test_segment_boundaries_and_dtype(self):
        sample = generate_sample()
        self.assertEqual(sample.frames.dtype, np.uint8)
        expected_frames = len(sample.segments) * FRAMES_PER_SEGMENT
        self.assertEqual(sample.frame_count, expected_frames)
        for index, spec in enumerate(sample.segments):
            self.assertEqual(spec.start, index * FRAMES_PER_SEGMENT)
            self.assertEqual(spec.end, spec.start + FRAMES_PER_SEGMENT - 1)
            if index > 0:
                self.assertEqual(spec.start, sample.segments[index - 1].end + 1)


if __name__ == "__main__":
    unittest.main()
