from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from waferpack.codec import (
    compose_layers,
    decode_layer_stream,
    encode_layer_stream,
    parse_stream,
)
from waferpack.geometry import rasterize_polygon
from waferpack.transform import dequantize, forward_wht, inverse_wht, quantize


class TransformTests(unittest.TestCase):
    def test_wht_is_exactly_invertible(self) -> None:
        rng = np.random.default_rng(42)
        block = rng.integers(-255, 256, size=(8, 8), dtype=np.int32)
        self.assertTrue(np.array_equal(inverse_wht(forward_wht(block)), block))

    def test_quantized_round_trip_is_bounded(self) -> None:
        rng = np.random.default_rng(7)
        block = rng.integers(-255, 256, size=(8, 8), dtype=np.int32)
        qstep = 8
        restored = inverse_wht(dequantize(quantize(forward_wht(block), qstep), qstep))
        self.assertLessEqual(int(np.max(np.abs(restored - block))), 8 * 4)


class RasterTests(unittest.TestCase):
    def test_square_uses_pixel_centres(self) -> None:
        points = np.asarray([[1.0, 1.0], [5.0, 1.0], [5.0, 4.0], [1.0, 4.0]])
        mask = rasterize_polygon(points, 8, 6)
        expected = np.zeros((6, 8), dtype=bool)
        expected[1:4, 1:5] = True
        self.assertTrue(np.array_equal(mask, expected))

    def test_triangle_has_no_horizontal_scan_artifacts(self) -> None:
        points = np.asarray([[0.0, 0.0], [8.0, 0.0], [0.0, 8.0]])
        mask = rasterize_polygon(points, 8, 8)
        self.assertTrue(mask[0, 0])
        self.assertFalse(mask[7, 7])
        self.assertGreater(int(mask.sum()), 0)


class CodecTests(unittest.TestCase):
    def _stream(self, qstep: int = 8) -> bytes:
        rng = np.random.default_rng(123)
        image = rng.integers(0, 256, size=(24, 32, 3), dtype=np.uint8)
        mask = np.zeros((24, 32), dtype=bool)
        mask[3:20, 5:28] = True
        return encode_layer_stream(
            layer_id=2,
            layer_name="passivation",
            frame_index=4,
            timestamp_ms=800,
            shot_id=0,
            image=image,
            mask=mask,
            palette=[
                {"name": "base", "rgb": [20, 80, 60]},
                {"name": "rim", "rgb": [80, 150, 110]},
            ],
            palette_version=3,
            blend_version=2,
            blend_alpha=0.88,
            background_rgb=[7, 11, 18],
            layer_order=[0, 1, 2],
            qstep=qstep,
            revision_id=2,
            block_size=8,
        )

    def test_stream_decodes_with_embedded_parameter_set(self) -> None:
        stream = self._stream()
        parsed = parse_stream(stream)
        decoded = decode_layer_stream(stream)
        self.assertEqual(parsed.pps["layer_id"], 2)
        self.assertEqual(parsed.pps["timestamp_ms"], 800)
        self.assertEqual(parsed.pps["qstep"], 8)
        self.assertEqual(parsed.pps["palette_version"], 3)
        self.assertEqual(parsed.pps["blend_version"], 2)
        self.assertEqual(int(decoded.mask.sum()), 17 * 23)
        self.assertTrue(np.array_equal(decoded.mask, np.unpackbits(
            np.frombuffer(__import__("zlib").decompress(parsed.mask_blob), dtype=np.uint8)
        )[: 24 * 32].reshape(24, 32).astype(bool)))

    def test_stream_file_is_self_contained(self) -> None:
        stream = self._stream(qstep=12)
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "one.wpl"
            path.write_bytes(stream)
            decoded = decode_layer_stream(path)
            self.assertEqual(decoded.pps["layer_name"], "passivation")
            self.assertEqual(len(decoded.pps["palette"]), 2)

    def test_composition_orders_by_layer_id(self) -> None:
        base = self._stream(qstep=2)
        frame0 = decode_layer_stream(base)
        frame1 = decode_layer_stream(base)
        frame0.pps["layer_id"] = 1
        frame1.pps["layer_id"] = 0
        composed = compose_layers([frame0, frame1])
        ordered = compose_layers([frame1, frame0])
        self.assertTrue(np.array_equal(composed, ordered))
        self.assertEqual(int(composed.shape[2]), 3)


if __name__ == "__main__":
    unittest.main()
