import unittest

import numpy as np

from tomato_edit.config import (
    LATENT_DIM_AREA_GAIN,
    LATENT_DIM_BASE,
    LATENT_DIM_HASH_SPREAD,
)
from tomato_edit.latent import (
    condition_latent,
    generate_latent,
    generation_steps,
    latent_dim,
    parse_instruction,
)


TEXT = "highlight 果实 成熟 红色 光泽 均匀 高光"


class LatentGenerationTest(unittest.TestCase):
    def _condition(self, *, seed=9, mask_pixels=500, frame_number=3, text=TEXT):
        return condition_latent(
            text,
            frame_id="frame_0003",
            frame_number=frame_number,
            mask_pixels=mask_pixels,
            image_pixels=224 * 160,
            seed=seed,
        )

    def test_actions_and_keywords(self):
        self.assertEqual(parse_instruction("高亮 果实 红色").action, "highlight")
        self.assertEqual(parse_instruction("去遮挡 果实 绿色").action, "deocclude")
        self.assertEqual(parse_instruction("换色 果实 橙色").action, "recolor")
        self.assertIn("成熟", parse_instruction(TEXT).keywords)

    def test_condition_is_element_wise_deterministic(self):
        a = self._condition()
        b = self._condition()
        np.testing.assert_array_equal(a.values, b.values)
        self.assertEqual(a.as_dict()["checksum"], b.as_dict()["checksum"])
        c = self._condition(seed=10)
        self.assertFalse(np.array_equal(a.values, c.values))

    def test_latent_dim_uses_hash_and_area(self):
        area_ratio = 500 / (224 * 160)
        h = parse_instruction(TEXT).keyword_hash
        expected = (
            LATENT_DIM_BASE
            + int.from_bytes(__import__("hashlib").sha256(h.encode()).digest()[:8], "big")
            % LATENT_DIM_HASH_SPREAD
            + int(round(area_ratio * LATENT_DIM_AREA_GAIN))
        )
        self.assertEqual(latent_dim(h, area_ratio), expected)
        small = self._condition(mask_pixels=500)
        large = self._condition(mask_pixels=5000)
        self.assertGreater(large.dim, small.dim)

    def test_step_count_formula(self):
        info = parse_instruction(TEXT)
        area_ratio = 500 / (224 * 160)
        self.assertEqual(
            generation_steps(info.word_count, area_ratio),
            self._condition().step_count,
        )

    def test_generation_log_and_determinism(self):
        cond = self._condition()
        first = generate_latent(cond, seed=9)
        second = generate_latent(cond, seed=9)
        self.assertEqual(first.final_checksum, second.final_checksum)
        self.assertEqual(len(first.log), first.steps)
        weights = [step["weight"] for step in first.log]
        sigmas = [step["noise_sigma"] for step in first.log]
        self.assertGreater(weights[0], weights[-1])
        self.assertGreaterEqual(sigmas[0], sigmas[-1])
        self.assertEqual(sigmas[-1], 0.0)
        for step in first.log:
            for key in ("weight", "noise_sigma", "residual_before", "residual_after"):
                self.assertIn(key, step)
        self.assertLess(first.final_residual, first.log[0]["residual_before"])


if __name__ == "__main__":
    unittest.main()
