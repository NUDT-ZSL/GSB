from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from component_retrieval.errors import BusinessError
from component_retrieval.imageops import (
    SIGNATURE_DIM,
    cosine_similarity,
    resize_rgb,
    visual_signature,
)
from component_retrieval.pngio import read_png, write_png


class PngAndVisualTests(unittest.TestCase):
    def test_png_round_trip_rgb(self) -> None:
        image = np.zeros((13, 17, 3), dtype=np.uint8)
        image[:, :, 0] = np.arange(17)[None, :]
        image[:, :, 1] = np.arange(13)[:, None]
        image[:, :, 2] = 99
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.png"
            write_png(path, image)
            loaded = read_png(path)
        self.assertEqual(loaded.shape, image.shape)
        np.testing.assert_array_equal(loaded, image)

    def test_corrupt_png_returns_business_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\nnot-a-valid-stream")
            with self.assertRaises(BusinessError) as raised:
                read_png(path)
        self.assertEqual(raised.exception.code, "E_SCREENSHOT_DECODE")

    def test_signature_is_fixed_dimension_and_size_invariant(self) -> None:
        base = np.zeros((40, 60, 3), dtype=np.uint8)
        base[:, :30] = (45, 105, 225)
        base[:, 30:] = (240, 240, 240)
        enlarged = resize_rgb(base, width=120, height=80)
        first = visual_signature(base)
        second = visual_signature(enlarged)
        self.assertEqual(first.shape, (SIGNATURE_DIM,))
        self.assertGreater(cosine_similarity(first, second), 0.98)

    def test_color_change_lowers_visual_similarity(self) -> None:
        left = np.zeros((32, 32, 3), dtype=np.uint8)
        left[:, :] = (45, 105, 225)
        right = np.zeros((32, 32, 3), dtype=np.uint8)
        right[:, :] = (220, 55, 60)
        self.assertGreater(
            cosine_similarity(visual_signature(left), visual_signature(left)), 0.99
        )
        self.assertLess(
            cosine_similarity(visual_signature(left), visual_signature(right)), 0.5
        )


if __name__ == "__main__":
    unittest.main()
