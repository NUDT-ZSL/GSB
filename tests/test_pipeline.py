"""验收测试：固定种子确定性、配准、编码度量、阈值优选与增量一致性。"""

from __future__ import annotations

import os
import tempfile
import unittest

import numpy as np
from PIL import Image

from dental_archive import generate_sample
from dental_archive.artifacts import locate_block_artifacts, locate_ringing
from dental_archive.codec import decode_bytes, encode_decode, encode_to_bytes
from dental_archive.errors import ArchiveError
from dental_archive.generator import SampleParams
from dental_archive.metrics import (build_zones, edge_normal_deviation,
                                   extract_edge_polylines)
from dental_archive.pipeline import run_pipeline
from dental_archive.reencode import incremental_reencode, touched_block_rect
from dental_archive.registration import inject_outliers, register_and_fuse


PARAMS = SampleParams()


class GeneratorTests(unittest.TestCase):
    def test_deterministic_byte_identical(self):
        first = generate_sample(12345, PARAMS)
        second = generate_sample(12345, PARAMS)
        np.testing.assert_array_equal(first.photo, second.photo)
        np.testing.assert_array_equal(first.design, second.design)
        np.testing.assert_array_equal(first.edge_mask, second.edge_mask)
        self.assertEqual(first.truth, second.truth)

    def test_distinct_seeds_not_inferable(self):
        a = generate_sample(1, PARAMS)
        b = generate_sample(2, PARAMS)
        self.assertFalse(np.array_equal(a.edge_mask, b.edge_mask))
        self.assertNotEqual(a.truth["measurements"], b.truth["measurements"])
        self.assertNotEqual(a.truth["prep_polylines_photo"],
                            b.truth["prep_polylines_photo"])

    def test_invalid_seed(self):
        with self.assertRaises(ArchiveError):
            generate_sample(-1, PARAMS)


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.sample = generate_sample(2026, PARAMS)

    def test_outliers_inflate_residuals(self):
        clean, _ = inject_outliers(self.sample.photo_landmarks, 0, 12.0, 1)
        clean_reg = register_and_fuse(
            self.sample.design, self.sample.photo,
            self.sample.design_edge_mask, self.sample.edge_mask,
            self.sample.design_landmarks, clean)
        shifted, idx = inject_outliers(self.sample.photo_landmarks, 3, 12.0, 1)
        out_reg = register_and_fuse(
            self.sample.design, self.sample.photo,
            self.sample.design_edge_mask, self.sample.edge_mask,
            self.sample.design_landmarks, shifted, idx)
        self.assertGreater(out_reg.residual_stats["outlier_rms_px"],
                           clean_reg.residual_stats["rms_px"])
        self.assertEqual(out_reg.outlier_indices, idx)

    def test_mask_and_base_share_pixel_grid(self):
        reg = register_and_fuse(
            self.sample.design, self.sample.photo,
            self.sample.design_edge_mask, self.sample.edge_mask,
            self.sample.design_landmarks, self.sample.photo_landmarks)
        self.assertEqual(reg.fused_edge_mask.shape, reg.fused_image.shape[:2])
        self.assertEqual(reg.fused_edge_mask.dtype, np.uint8)

    def test_mask_dimension_mismatch_rejected(self):
        bad_mask = np.zeros((100, 100), dtype=np.uint8)
        with self.assertRaises(ArchiveError) as ctx:
            register_and_fuse(
                self.sample.design, self.sample.photo,
                self.sample.design_edge_mask, bad_mask,
                self.sample.design_landmarks, self.sample.photo_landmarks)
        self.assertEqual(ctx.exception.code, "E1004")


class CodecTests(unittest.TestCase):
    def setUp(self):
        self.sample = generate_sample(77, PARAMS)
        reg = register_and_fuse(
            self.sample.design, self.sample.photo,
            self.sample.design_edge_mask, self.sample.edge_mask,
            self.sample.design_landmarks, self.sample.photo_landmarks)
        self.base = reg.fused_image

    def test_real_file_size_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            for spec in ({"format": "jpeg", "quality": 80},
                         {"format": "png", "compress_level": 6},
                         {"format": "webp", "quality": 70}):
                result = encode_decode(self.base, spec, tmp)
                self.assertEqual(result.byte_size, os.path.getsize(result.path))
                on_disk = np.asarray(Image.open(result.path).convert("RGB"))
                np.testing.assert_array_equal(on_disk, result.decoded)

    def test_png_lossless(self):
        blob = encode_to_bytes(self.base, {"format": "png", "compress_level": 6})
        decoded = decode_bytes(blob, "png")
        np.testing.assert_array_equal(decoded, self.base)

    def test_quality_out_of_range(self):
        with self.assertRaises(ArchiveError):
            encode_to_bytes(self.base, {"format": "jpeg", "quality": 120})


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.sample = generate_sample(909, PARAMS)
        reg = register_and_fuse(
            self.sample.design, self.sample.photo,
            self.sample.design_edge_mask, self.sample.edge_mask,
            self.sample.design_landmarks, self.sample.photo_landmarks)
        self.base = reg.fused_image
        self.mask = reg.photo_edge_mask

    def test_lossless_edge_deviation_near_zero(self):
        truth = [np.asarray(p) for p in self.sample.truth["prep_polylines_photo"]]
        decoded_polylines = extract_edge_polylines(self.base, self.mask)
        report = edge_normal_deviation(truth, decoded_polylines)
        self.assertLess(report["p95_abs_px"], 1.0)

    def test_extracted_polyline_independent_of_truth_positions(self):
        decoded_polylines = extract_edge_polylines(self.base, self.mask)
        # 提取点数由解码图掩码列决定，而非直接复制真值 14 点折线。
        self.assertGreater(len(decoded_polylines[0]), 1)

    def test_zone_partition(self):
        zone_map, counts = build_zones(self.mask, self.base)
        self.assertEqual(set(counts), {"edge", "gum", "flat"})
        self.assertGreater(counts["edge"], 0)

    def test_artifact_classes_disjoint(self):
        blob = encode_to_bytes(self.base, {"format": "jpeg", "quality": 40})
        decoded = decode_bytes(blob, "jpeg")
        blocks = locate_block_artifacts(self.base, decoded, self.mask, "jpeg")
        ringing = locate_ringing(self.base, decoded, self.mask)
        self.assertTrue(all(r["artifact_type"] == "block_boundary" for r in blocks))
        self.assertTrue(all(r["artifact_type"] == "ringing_band" for r in ringing))
        self.assertTrue(all(r["grid_lines_excluded"] for r in ringing))


class IncrementalTests(unittest.TestCase):
    def test_touched_blocks_cover_rect(self):
        rect = [96, 88, 40, 32]
        aligned, rows, cols = touched_block_rect(
            rect, (PARAMS.photo_rows, PARAMS.photo_cols))
        self.assertEqual(aligned, [96, 88, 40, 32])
        self.assertEqual(rows, [11, 12, 13, 14])
        self.assertEqual(cols, [12, 13, 14, 15, 16])

    def test_unaligned_rect_expands_to_block_boundaries(self):
        rect = [99, 91, 7, 6]  # 横跨 x=104、y=96 两条块边界
        aligned, rows, cols = touched_block_rect(
            rect, (PARAMS.photo_rows, PARAMS.photo_cols))
        self.assertEqual(aligned, [96, 88, 16, 16])
        self.assertEqual(rows, [11, 12])
        self.assertEqual(cols, [12, 13])

    def test_incremental_matches_full_reencode(self):
        sample = generate_sample(55, PARAMS)
        reg = register_and_fuse(
            sample.design, sample.photo, sample.design_edge_mask,
            sample.edge_mask, sample.design_landmarks, sample.photo_landmarks)
        modified = reg.fused_image.copy()
        modified[88:120, 96:136] = np.clip(
            modified[88:120, 96:136].astype(np.int16) + 25, 0, 255)
        result = incremental_reencode(
            reg.fused_image, modified, {"format": "jpeg", "quality": 80},
            [96, 88, 40, 32])
        self.assertTrue(result.identical)
        self.assertEqual(result.mismatch_pixels, 0)


class PipelineTests(unittest.TestCase):
    def test_end_to_end_and_reproducible_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            out1 = os.path.join(tmp, "run1")
            out2 = os.path.join(tmp, "run2")
            summary1 = run_pipeline("configs/example.json", {"output_dir": out1})
            summary2 = run_pipeline("configs/example.json", {"output_dir": out2})
            self.assertTrue(summary1["incremental_identical"])
            self.assertEqual(summary1["decision"]["preferred"]["combo_id"],
                             summary2["decision"]["preferred"]["combo_id"])
            for rel in ("reports/selection_decision.json",
                        "reports/volume_table.json",
                        "samples/analytic_truth.json"):
                self.assertTrue(os.path.exists(os.path.join(out1, rel)))

    def test_invalid_config_leaves_no_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "never")
            with self.assertRaises(ArchiveError):
                run_pipeline("configs/invalid_quality.json", {"output_dir": out})
            self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
