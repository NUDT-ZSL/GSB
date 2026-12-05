from __future__ import annotations

import unittest

import numpy as np

from pv_thermal.config import GenerationConfig
from pv_thermal.generator import generate_sequence


class GenerationTests(unittest.TestCase):
    def test_fixed_seed_is_pixel_repeatable(self) -> None:
        config = GenerationConfig(
            seed=123,
            component_ids=("A", "B"),
            frames_per_component=2,
            height=40,
            width=48,
        )
        first = generate_sequence(config)
        second = generate_sequence(config)
        self.assertEqual(len(first.frames), len(second.frames))
        for left, right in zip(first.frames, second.frames):
            self.assertEqual(left.component_id, right.component_id)
            self.assertEqual(left.frame_index, right.frame_index)
            for field in (
                "raw_c",
                "raw_mk",
                "gain_truth",
                "shadow_truth",
                "shadow_annotation",
            ):
                self.assertTrue(
                    np.array_equal(getattr(left, field), getattr(right, field)),
                    msg=field,
                )

    def test_normalization_and_truth_alignment(self) -> None:
        bundle = generate_sequence(
            GenerationConfig(
                seed=9,
                component_ids=("PV-X",),
                frames_per_component=1,
                height=32,
                width=40,
            )
        )
        frame = bundle.frames[0]
        self.assertEqual(frame.raw_c.dtype, np.float32)
        self.assertEqual(frame.raw_mk.dtype, np.int32)
        expected = np.rint(frame.raw_c.astype(np.float64) * 1000.0).astype(np.int32)
        self.assertTrue(np.array_equal(frame.raw_mk, expected))
        self.assertEqual(frame.raw_c.shape, frame.gain_truth.shape)
        self.assertEqual(frame.raw_c.shape, frame.shadow_truth.shape)
        self.assertEqual(frame.component_id, "PV-X")
        self.assertGreater(int(frame.shadow_truth.sum()), 0)


if __name__ == "__main__":
    unittest.main()
