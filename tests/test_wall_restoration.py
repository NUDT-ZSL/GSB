from __future__ import annotations

import json
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

import numpy as np

from wall_restoration import (
    MappingParams,
    MaskValidationError,
    ParameterError,
    SnapshotStaleError,
    TargetGamut,
    commit_snapshot,
    fuse_layers,
    generate_sample,
    incremental_recompute,
    load_layers,
    load_sample,
    load_snapshot,
    map_lossless_gamut,
    quantization_boundaries,
    quantize_damage,
    resume_pipeline,
    run_pipeline,
    save_sample,
    validate_layers,
)
from wall_restoration.color import (
    hue_shift_degrees,
    lab_chroma,
    lab_hue_degrees,
    rgb_to_lab,
)
from wall_restoration.verification import (
    expected_outside_gamut,
    expected_quantization_levels,
)


class WallRestorationCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sample = generate_sample(20260517, 160, 112)
        cls.params = MappingParams()
        cls.result = run_pipeline(cls.sample, cls.params, 20260517)

    def test_sample_generation_is_deterministic_and_aligned(self) -> None:
        repeat = generate_sample(20260517, 160, 112)
        self.assertTrue(np.array_equal(self.sample.base, repeat.base))
        self.assertTrue(np.array_equal(self.sample.retouch, repeat.retouch))
        self.assertTrue(np.array_equal(self.sample.damage, repeat.damage))
        self.assertTrue(np.array_equal(self.sample.damage_mask, repeat.damage_mask))
        self.assertTrue(np.array_equal(self.sample.category_labels, self.sample.damage_mask))
        self.assertTrue(np.array_equal(self.sample.region_truth["category_id"], self.sample.damage_mask))
        self.assertEqual(set(np.unique(self.sample.damage_mask).tolist()), {0, 1, 2, 3})
        self.assertEqual(self.sample.base.dtype, np.uint8)
        self.assertEqual(self.sample.retouch.dtype, np.uint8)
        self.assertEqual(self.sample.damage.dtype, np.uint8)

    def test_mask_dimension_error_reports_layer_and_coordinate(self) -> None:
        bad_retouch = self.sample.retouch[:, :-3].copy()
        with self.assertRaises(MaskValidationError) as raised:
            validate_layers(
                self.sample.base,
                bad_retouch,
                self.sample.damage,
                self.sample.damage_mask,
                self.sample.category_labels,
            )
        payload = raised.exception.as_dict()
        self.assertEqual(payload["code"], "E_MASK")
        self.assertEqual(payload["layer"], "retouch_layer")
        self.assertEqual(payload["coordinate"], [0, 157])

    def test_mask_out_of_range_error_reports_layer_and_coordinate(self) -> None:
        bad_mask = self.sample.damage_mask.copy()
        bad_mask[7, 9] = 9
        with self.assertRaises(MaskValidationError) as raised:
            validate_layers(
                self.sample.base,
                self.sample.retouch,
                self.sample.damage,
                bad_mask,
                bad_mask,
            )
        payload = raised.exception.as_dict()
        self.assertEqual(payload["code"], "E_MASK")
        self.assertEqual(payload["layer"], "damage_mask")
        self.assertEqual(payload["coordinate"], [7, 9])
        self.assertEqual(payload["details"]["invalid_value"], 9)

    def test_fusion_is_repeatable_order_independent_and_mask_correct(self) -> None:
        first = fuse_layers(
            self.sample.base,
            self.sample.retouch,
            self.sample.damage,
            self.sample.damage_mask,
            opacity=self.params.opacity,
        )
        first_repeat = fuse_layers(
            self.sample.base,
            self.sample.retouch,
            self.sample.damage,
            self.sample.damage_mask,
            opacity=self.params.opacity,
        )
        layer_map_a = {
            "base_layer": self.sample.base,
            "retouch_layer": self.sample.retouch,
            "damage_layer": self.sample.damage,
            "damage_mask": self.sample.damage_mask,
            "category_labels": self.sample.category_labels,
        }
        layer_map_b = {
            "labels": self.sample.category_labels,
            "damage_mask": self.sample.damage_mask,
            "damage": self.sample.damage,
            "paint_layer": self.sample.retouch,
            "base": self.sample.base,
        }
        second = fuse_layers(layers=layer_map_b, opacity=self.params.opacity)
        self.assertTrue(np.array_equal(first.fused_rgb, first_repeat.fused_rgb))
        self.assertTrue(np.array_equal(first.fused_rgb, second.fused_rgb))
        self.assertTrue(np.array_equal(first.region_class, second.region_class))
        self.assertTrue(np.array_equal(first.region_class, self.sample.damage_mask))
        blend = np.rint(
            (1.0 - self.params.opacity) * self.sample.base.astype(float)
            + self.params.opacity * self.sample.retouch.astype(float)
        ).astype(np.uint8)
        lossless = self.sample.damage_mask == 0
        damage = self.sample.damage_mask > 0
        self.assertTrue(np.array_equal(first.fused_rgb[lossless], blend[lossless]))
        self.assertTrue(np.array_equal(first.fused_rgb[damage], self.sample.damage[damage]))
        self.assertEqual(first.pixel_counts["total"], first.fused_rgb.shape[0] * first.fused_rgb.shape[1])

    def test_invalid_quantization_parameters_return_e_param_with_name(self) -> None:
        bad_levels = MappingParams(levels=0)
        bad_emphasis = MappingParams(emphasis=3.5)
        with self.assertRaises(ParameterError) as raised_levels:
            quantize_damage(self.result.fused_rgb, self.result.region_class, bad_levels)
        self.assertEqual(raised_levels.exception.code, "E_PARAM")
        self.assertEqual(raised_levels.exception.parameter, "levels")
        with self.assertRaises(ParameterError) as raised_emphasis:
            quantize_damage(self.result.fused_rgb, self.result.region_class, bad_emphasis)
        self.assertEqual(raised_emphasis.exception.code, "E_PARAM")
        self.assertEqual(raised_emphasis.exception.parameter, "emphasis")
        with self.assertRaises(ParameterError) as raised_boundary:
            quantization_boundaries(0)
        self.assertEqual(raised_boundary.exception.parameter, "levels")

    def test_quantization_matches_generated_truth_and_boundaries(self) -> None:
        truth = expected_quantization_levels(
            self.result.fused_rgb,
            self.result.region_class,
            self.params,
        )
        self.assertTrue(np.array_equal(truth, self.result.level_map))
        damage = self.result.region_class > 0
        stretched = self.result.quantization.stretched_lightness[damage]
        levels = self.result.level_map[damage]
        lower = self.result.quantization.lower_bound[damage]
        upper = self.result.quantization.upper_bound[damage]
        self.assertTrue(np.all(stretched >= lower))
        self.assertTrue(np.all(stretched <= upper))
        boundaries = self.result.quantization.boundaries
        self.assertEqual(len(boundaries), self.params.levels + 1)
        self.assertEqual(float(boundaries[0]), 0.0)
        self.assertEqual(float(boundaries[-1]), 100.0)
        self.assertEqual(
            int(self.result.quantization.level_counts.sum()),
            int(np.count_nonzero(damage)),
        )

    def test_gamut_mapping_and_hue_violations_match_truth(self) -> None:
        outside_truth = expected_outside_gamut(
            self.result.fused_rgb,
            self.result.region_class,
            self.params,
        )
        self.assertTrue(np.array_equal(outside_truth, self.result.gamut.outside_gamut_mask))
        original_hue = lab_hue_degrees(rgb_to_lab(self.result.fused_rgb))
        mapped_hue = lab_hue_degrees(rgb_to_lab(self.result.gamut.mapped_rgb))
        shift_truth = np.abs(hue_shift_degrees(original_hue, mapped_hue))
        violation_truth = outside_truth & (shift_truth > self.params.hue_shift_limit_deg)
        self.assertTrue(np.array_equal(violation_truth, self.result.gamut.exceeded_mask))
        self.assertEqual(
            len(self.result.gamut.violation_records),
            int(np.count_nonzero(violation_truth)),
        )
        for record in self.result.gamut.violation_records[:20]:
            row = int(record["y"])
            col = int(record["x"])
            self.assertEqual(record["damage_class"], 0)
            self.assertEqual(self.result.region_class[row, col], 0)
            self.assertAlmostEqual(
                float(record["original_hue_deg"]),
                float(original_hue[row, col]),
                places=5,
            )
            self.assertAlmostEqual(
                float(record["hue_shift_deg"]),
                float(shift_truth[row, col]),
                places=5,
            )
        damage = self.result.region_class > 0
        self.assertTrue(np.all(self.result.gamut.mapped_lossless_rgb[damage] == 0))

    def test_contrast_metric_is_independently_recomputable(self) -> None:
        before_l = rgb_to_lab(self.result.quantization.enhanced_rgb)[..., 0]
        after_l = rgb_to_lab(self.result.quantization.quantized_rgb)[..., 0]
        radius = self.params.window // 2
        before_values = []
        after_values = []
        for row, col in np.argwhere(self.result.region_class > 0):
            row_i = int(row)
            col_i = int(col)
            row_start = max(0, row_i - radius)
            row_end = min(before_l.shape[0], row_i + radius + 1)
            col_start = max(0, col_i - radius)
            col_end = min(before_l.shape[1], col_i + radius + 1)
            before_patch = before_l[row_start:row_end, col_start:col_end]
            after_patch = after_l[row_start:row_end, col_start:col_end]
            before_values.append(float(np.max(before_patch) - np.min(before_patch)))
            after_values.append(float(np.max(after_patch) - np.min(after_patch)))
        manual_after_mean = float(np.mean(after_values))
        self.assertAlmostEqual(
            manual_after_mean,
            self.result.contrast.contrast_after_mean,
            places=10,
        )
        self.assertAlmostEqual(
            manual_after_mean / 100.0,
            self.result.contrast.identifiability_index,
            places=12,
        )
        manual_low = np.array(after_values) < self.params.low_contrast_threshold
        self.assertEqual(
            int(np.count_nonzero(manual_low)),
            len(self.result.contrast.low_contrast_points),
        )

    def test_mask_incremental_recompute_matches_full(self) -> None:
        changed_mask = self.sample.damage_mask.copy()
        changed_mask[98:106, 68:76] = 2
        updated_layers = replace(
            self.sample,
            category_labels=changed_mask.copy(),
            damage_mask=changed_mask,
            region_truth=self.sample.region_truth,
        )
        full = run_pipeline(updated_layers, self.params, 20260517)
        incremental = incremental_recompute(
            self.result,
            new_mask=changed_mask,
            full_reference=full,
        )
        self.assertEqual(incremental.changed_mask_pixels.sum(), 64)
        self.assertEqual(incremental.diff_count, 0)
        self.assertEqual(incremental.diff_arrays, ())
        self.assertLess(incremental.recomputed_pixel_count, changed_mask.size / 4)
        self.assertTrue(np.array_equal(full.level_map, incremental.result.level_map))
        self.assertTrue(np.array_equal(full.fused_rgb, incremental.result.fused_rgb))

    def test_emphasis_incremental_recompute_matches_full(self) -> None:
        emphasized = replace(self.params, emphasis=1.72)
        full = run_pipeline(self.sample, emphasized, 20260517)
        incremental = incremental_recompute(
            self.result,
            new_params=emphasized,
            full_reference=full,
        )
        self.assertTrue(incremental.emphasis_changed)
        self.assertEqual(incremental.diff_count, 0)
        self.assertLess(
            incremental.recomputed_pixel_count,
            self.sample.damage_mask.size,
        )
        self.assertTrue(np.array_equal(full.quantized_rgb, incremental.result.quantized_rgb))
        self.assertTrue(np.array_equal(full.contrast.after_map, incremental.result.contrast.after_map))

    def test_snapshot_version_resume_and_stale_detection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            snapshot_dir = Path(temporary) / "snapshot"
            manifest = commit_snapshot(snapshot_dir, self.result)
            loaded = load_snapshot(
                snapshot_dir,
                self.params,
                20260517,
                112,
                160,
            )
            resumed = resume_pipeline(loaded, self.sample, self.params)
            self.assertTrue(np.array_equal(self.result.quantized_rgb, resumed.quantized_rgb))
            self.assertTrue(np.array_equal(self.result.level_map, resumed.level_map))
            self.assertTrue(np.array_equal(self.result.mapped_rgb, resumed.mapped_rgb))
            self.assertEqual(manifest["status"], "committed")
            with self.assertRaises(SnapshotStaleError):
                load_snapshot(
                    snapshot_dir,
                    replace(self.params, emphasis=1.60),
                    20260517,
                    112,
                    160,
                )

    def test_loader_validates_and_loads_aligned_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            save_sample(self.sample, directory, 20260517)
            loaded = load_sample(directory)
            self.assertTrue(np.array_equal(loaded.base, self.sample.base))
            self.assertTrue(np.array_equal(loaded.retouch, self.sample.retouch))
            self.assertTrue(np.array_equal(loaded.damage, self.sample.damage))
            self.assertTrue(np.array_equal(loaded.damage_mask, self.sample.damage_mask))
            self.assertTrue(np.array_equal(loaded.category_labels, self.sample.category_labels))
            direct = load_layers(
                directory / "base_layer.png",
                directory / "retouch_layer.png",
                directory / "damage_layer.png",
                directory / "damage_mask.png",
            )
            self.assertTrue(np.array_equal(direct.base, self.sample.base))
            self.assertTrue(np.array_equal(direct.retouch, self.sample.retouch))
            self.assertTrue(np.array_equal(direct.damage, self.sample.damage))


class WallRestorationIntegrationTests(unittest.TestCase):
    def test_end_to_end_artifacts_report_and_incremental_indexes(self) -> None:
        from main import main

        with tempfile.TemporaryDirectory() as temporary:
            sample_dir = str(Path(temporary) / "sample_output")
            output_dir = str(Path(temporary) / "output")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                status = main(
                    [
                        "all",
                        "--sample-dir",
                        sample_dir,
                        "--output-dir",
                        output_dir,
                    ]
                )
            self.assertEqual(status, 0)
            root = Path(output_dir)
            self.assertTrue((root / "report" / "review_report.json").exists())
            self.assertTrue((root / "diagnostics" / "diagnostic_view.html").exists())
            report = json.loads((root / "report" / "review_report.json").read_text(encoding="utf-8"))
            verification = json.loads((root / "verification" / "verification.json").read_text(encoding="utf-8"))
            self.assertTrue(verification["all_checks_pass"])
            self.assertEqual(
                report["damage_quantization"]["level_count_total"],
                sum(report["damage_quantization"]["level_counts"].values()),
            )
            for scenario in ("mask_change", "emphasis_change"):
                diff = json.loads(
                    (root / "incremental" / scenario / "diff_index.json").read_text(encoding="utf-8")
                )
                self.assertEqual(diff["diff_count"], 0)
                self.assertTrue(diff["all_arrays_equal"])
                self.assertTrue((root / "incremental" / scenario / "full_recompute").exists())
            low_rows = (root / "contrast" / "low_contrast_points.csv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                len(low_rows) - 1,
                report["damage_contrast"]["low_contrast_pixel_count"],
            )
            boundary_rows = (
                root / "quantization" / "boundary_decision_records.csv"
            ).read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                len(boundary_rows) - 1,
                report["damage_quantization"]["level_count_total"],
            )

    def test_interrupted_quantization_stage_can_be_resumed(self) -> None:
        from main import main

        with tempfile.TemporaryDirectory() as temporary:
            sample_dir = str(Path(temporary) / "sample_output")
            output_dir = str(Path(temporary) / "output")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                interrupted_status = main(
                    [
                        "run",
                        "--sample-dir",
                        sample_dir,
                        "--output-dir",
                        output_dir,
                        "--stop-after-quantization",
                    ]
                )
                resumed_status = main(
                    [
                        "resume",
                        "--sample-dir",
                        sample_dir,
                        "--output-dir",
                        output_dir,
                    ]
                )
            self.assertEqual(interrupted_status, 0)
            self.assertEqual(resumed_status, 0)
            root = Path(output_dir)
            interrupted = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
            resumed = json.loads((root / "run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(interrupted["status"], "interrupted_after_quantization")
            self.assertEqual(resumed["status"], "resumed_and_complete")
            self.assertEqual(
                interrupted["snapshot_version_id"],
                resumed["snapshot_version_id"],
            )
            self.assertTrue((root / "snapshot" / "quantized_levels.png").exists())
            self.assertTrue((root / "report" / "review_report.json").exists())


if __name__ == "__main__":
    unittest.main()
