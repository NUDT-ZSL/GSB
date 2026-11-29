from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np

from exhibit_pipeline.cli import main
from exhibit_pipeline.color import delta_e_2000
from exhibit_pipeline.errors import PipelineError
from exhibit_pipeline.generator import generate_dataset
from exhibit_pipeline.io_utils import read_json, write_json
from exhibit_pipeline.pipeline import process_dataset


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "exhibit.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PipelineEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = Path(tempfile.mkdtemp(prefix="exhibit-tests-"))
        cls.data = cls.temp / "data"
        cls.full = cls.temp / "full"
        cls.full_repeat = cls.temp / "full_repeat"
        cls.single = cls.temp / "single"
        cls.manifest = generate_dataset(
            cls.data,
            seed=20261130,
            count=2,
            width=288,
            height=240,
            force=True,
        )
        cls.full_report = process_dataset(cls.data, CONFIG, cls.full, force=True)
        cls.full_repeat_report = process_dataset(
            cls.data, CONFIG, cls.full_repeat, force=True
        )
        cls.single_report = process_dataset(
            cls.data,
            CONFIG,
            cls.single,
            item_id="artifact_001",
            force=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.temp, ignore_errors=True)

    def test_generator_is_deterministic(self) -> None:
        second = self.temp / "data_repeat"
        second_manifest = generate_dataset(
            second,
            seed=20261130,
            count=2,
            width=288,
            height=240,
            force=True,
        )
        self.assertEqual(
            [item["sha256"] for item in self.manifest["items"]],
            [item["sha256"] for item in second_manifest["items"]],
        )
        for item in self.manifest["items"]:
            first_scan = self.data / item["files"]["scan"]
            second_scan = second / item["files"]["scan"]
            self.assertEqual(_sha256(first_scan), _sha256(second_scan))

    def test_color_correction_and_error_statistics(self) -> None:
        for item in self.full_report["items"]:
            correction = item["correction"]
            self.assertEqual(correction["coefficient_matrix_shape"], [3, 10])
            self.assertTrue(correction["monotonicity"]["monotonic"])
            self.assertGreaterEqual(correction["monotonicity"]["max_negative_step"], -1e-12)
            self.assertLess(float(item["color_error"]["overall"]["mean"]), 3.0)
            self.assertEqual(item["color_error"]["paper"]["count"], 6)
            self.assertEqual(item["color_error"]["ink"]["count"], 6)
            self.assertIn("patch_id", item["color_error"]["max_error_patch"])
            self.assertEqual(
                len(item["color_error"]["max_error_patch"]["channel_residual_rgb"]), 3
            )
            self.assertTrue(item["qualified"])
            self.assertEqual(item["status"], "合格")
            self.assertEqual(
                item["verification"]["max_delta_e_patch_id"],
                item["color_error"]["max_error_patch"]["patch_id"],
            )

    def test_denoise_and_sharpen_are_quantified(self) -> None:
        for item in self.full_report["items"]:
            denoise = item["denoise"]
            self.assertGreater(denoise["noise"]["std_before"], 0.0)
            self.assertLess(denoise["noise"]["std_after"], denoise["noise"]["std_before"])
            self.assertGreaterEqual(denoise["noise"]["reduction_pct"], 20.0)
            self.assertGreaterEqual(denoise["detail_gradient_retention"], 0.9)
            self.assertGreater(denoise["flat_region"]["flat_pixel_count"], 1000)
            sharpen = item["sharpen"]
            self.assertIn(sharpen["selected_tier"], {"fine", "medium", "coarse"})
            self.assertGreater(sharpen["radius"], 0.0)
            self.assertGreater(sharpen["gain"], 0.0)
            self.assertGreater(sharpen["enhancement_mean_abs"], 0.0)
            self.assertGreater(sharpen["detail_gradient_ratio"], 1.0)
            self.assertTrue(sharpen["overshoot_limited"])
            self.assertEqual(sharpen["new_local_extrema_pixels"], 0)

    def test_candidate_table_covers_every_format_and_quality(self) -> None:
        for item in self.full_report["items"]:
            candidates = item["candidates"]
            self.assertEqual(len(candidates), 9)
            self.assertEqual(len({candidate["candidate_id"] for candidate in candidates}), 9)
            formats = {candidate["format"] for candidate in candidates}
            self.assertEqual(formats, {"png", "jpeg", "webp"})
            png = next(candidate for candidate in candidates if candidate["format"] == "png")
            self.assertTrue(png["lossless_reference"])
            self.assertIsNone(png["metrics"]["psnr_db"])
            self.assertEqual(png["metrics"]["ssim"], 1.0)
            self.assertEqual(png["metrics"]["edge"]["delta_e_mean"], 0.0)
            for candidate in candidates:
                self.assertIn(candidate["grade"], {"推荐", "可用", "拒绝"})
                self.assertTrue(candidate["grade_reasons"])
                self.assertIsInstance(candidate["triggered_thresholds"], list)
                self.assertIn("psnr_db", candidate["metrics"])
                self.assertIn("ssim", candidate["metrics"])
                self.assertIn("delta_e_mean", candidate["metrics"])
                self.assertIn("edge", candidate["metrics"])
                self.assertIn("file", candidate)
                self.assertIn(
                    candidate["library_disposition"], {"可入库", "需复核", "不入库"}
                )
                self.assertTrue((self.full / candidate["file"]).exists())
            grades = {candidate["grade"] for candidate in candidates}
            self.assertIn("推荐", grades)
            self.assertTrue(any(candidate["format"] != "png" for candidate in candidates))
            self.assertTrue((self.full / "candidates.csv").exists())

    def test_single_reprocess_matches_full_batch(self) -> None:
        full_item = next(
            item for item in self.full_report["items"] if item["item_id"] == "artifact_001"
        )
        single_item = self.single_report["items"][0]
        self.assertEqual(full_item, single_item)
        for relative in (
            "01_corrected.png",
            "02_denoised.png",
            "03_enhanced.png",
            "edge_mask.png",
            "correction_coefficients.csv",
            "item_report.json",
        ):
            full_path = self.full / "items" / "artifact_001" / relative
            single_path = self.single / "items" / "artifact_001" / relative
            self.assertEqual(_sha256(full_path), _sha256(single_path), relative)
        for candidate in full_item["candidates"]:
            relative = candidate["file"].split("items/artifact_001/", 1)[1]
            self.assertEqual(
                _sha256(self.full / "items" / "artifact_001" / relative),
                _sha256(self.single / "items" / "artifact_001" / relative),
                candidate["candidate_id"],
            )

    def test_repeated_report_is_identical_except_timestamp(self) -> None:
        first = json.loads(json.dumps(self.full_report))
        second = json.loads(json.dumps(self.full_repeat_report))
        first.pop("generated_at_utc")
        second.pop("generated_at_utc")
        self.assertEqual(first, second)
        for item in self.full_report["items"]:
            item_id = item["item_id"]
            for candidate in item["candidates"]:
                relative = candidate["file"]
                self.assertEqual(
                    _sha256(self.full / relative),
                    _sha256(self.full_repeat / relative),
                    f"{item_id}:{candidate['candidate_id']}",
                )

    def _copy_dataset(self, name: str) -> Path:
        destination = self.temp / name
        shutil.copytree(self.data, destination)
        return destination

    def test_patch_count_error_has_no_partial_output(self) -> None:
        dataset = self._copy_dataset("bad_patch_count")
        card_path = dataset / "artifact_001" / "color_card.json"
        card = read_json(card_path)
        card["patches"].pop()
        write_json(card_path, card)
        output = self.temp / "bad_patch_count_output"
        with self.assertRaises(PipelineError) as context:
            process_dataset(dataset, CONFIG, output)
        self.assertEqual(context.exception.code, "E_PATCH_COUNT")
        self.assertFalse(output.exists())

    def test_dimension_mismatch_error_has_no_partial_output(self) -> None:
        dataset = self._copy_dataset("bad_dimension")
        card_path = dataset / "artifact_001" / "color_card.json"
        card = read_json(card_path)
        card["image"]["width"] += 1
        write_json(card_path, card)
        output = self.temp / "bad_dimension_output"
        with self.assertRaises(PipelineError) as context:
            process_dataset(dataset, CONFIG, output)
        self.assertEqual(context.exception.code, "E_DIMENSION_MISMATCH")
        self.assertFalse(output.exists())

    def test_missing_file_error_has_no_partial_output(self) -> None:
        dataset = self._copy_dataset("missing_file")
        (dataset / "artifact_001" / "scan.png").unlink()
        output = self.temp / "missing_file_output"
        with self.assertRaises(PipelineError) as context:
            process_dataset(dataset, CONFIG, output)
        self.assertEqual(context.exception.code, "E_INPUT_MISSING")
        self.assertFalse(output.exists())

    def test_missing_patch_parameter_error_has_no_partial_output(self) -> None:
        dataset = self._copy_dataset("missing_parameter")
        card_path = dataset / "artifact_001" / "color_card.json"
        card = read_json(card_path)
        card["patches"][0].pop("reference_srgb")
        write_json(card_path, card)
        output = self.temp / "missing_parameter_output"
        with self.assertRaises(PipelineError) as context:
            process_dataset(dataset, CONFIG, output)
        self.assertEqual(context.exception.code, "E_INPUT_MISSING")
        self.assertFalse(output.exists())

    def test_cli_emits_business_error_json(self) -> None:
        dataset = self._copy_dataset("cli_error")
        card_path = dataset / "artifact_001" / "color_card.json"
        card = read_json(card_path)
        card["patches"].pop()
        write_json(card_path, card)
        output = self.temp / "cli_error_output"
        stream = StringIO()
        with redirect_stdout(stream):
            code = main(
                [
                    "process",
                    "--input",
                    str(dataset),
                    "--config",
                    str(CONFIG),
                    "--output",
                    str(output),
                ]
            )
        self.assertEqual(code, 2)
        payload = json.loads(stream.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "E_PATCH_COUNT")
        self.assertFalse(output.exists())

    def test_existing_output_requires_force(self) -> None:
        with self.assertRaises(PipelineError) as context:
            process_dataset(self.data, CONFIG, self.full)
        self.assertEqual(context.exception.code, "E_OUTPUT_EXISTS")
        self.assertTrue((self.full / "report.json").exists())

    def test_modified_sharpen_and_threshold_recalculation_matches(self) -> None:
        config = read_json(CONFIG)
        for tier in config["sharpen"]["tiers"]:
            if tier["name"] == "medium":
                tier["gain"] = 0.51
        config["thresholds"]["candidates"]["recommended"]["min_psnr_db"] = 50.0
        modified_config = self.temp / "modified_config.json"
        write_json(modified_config, config)
        modified_full = self.temp / "modified_full"
        modified_single = self.temp / "modified_single"
        full_report = process_dataset(self.data, modified_config, modified_full, force=True)
        single_report = process_dataset(
            self.data,
            modified_config,
            modified_single,
            item_id="artifact_001",
            force=True,
        )
        full_item = next(
            item for item in full_report["items"] if item["item_id"] == "artifact_001"
        )
        self.assertEqual(full_item, single_report["items"][0])
        self.assertEqual(full_item["sharpen"]["gain"], 0.51)
        self.assertNotEqual(
            _sha256(self.full / "items/artifact_001/03_enhanced.png"),
            _sha256(modified_full / "items/artifact_001/03_enhanced.png"),
        )
        for relative in (
            "01_corrected.png",
            "02_denoised.png",
            "03_enhanced.png",
            "item_report.json",
        ):
            self.assertEqual(
                _sha256(modified_full / "items/artifact_001" / relative),
                _sha256(modified_single / "items/artifact_001" / relative),
            )

    def test_single_reprocess_does_not_touch_other_corrupt_items(self) -> None:
        dataset = self._copy_dataset("single_isolated")
        (dataset / "artifact_002" / "scan.png").unlink()
        output = self.temp / "single_isolated_output"
        report = process_dataset(
            dataset,
            CONFIG,
            output,
            item_id="artifact_001",
            force=True,
        )
        self.assertEqual([item["item_id"] for item in report["items"]], ["artifact_001"])
        self.assertTrue((output / "items" / "artifact_001" / "item_report.json").exists())
        self.assertFalse((output / "items" / "artifact_002").exists())


class ColorMathTests(unittest.TestCase):
    def test_ciede2000_matches_published_reference_pairs(self) -> None:
        pairs = [
            ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
            ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
            ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
            ((50.0, -1.3802, -84.2814), (50.0, 0.0, -82.7485), 1.0000),
            ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
            ((50.0, 2.49, -0.001), (50.0, -2.49, 0.0009), 7.1792),
        ]
        for first, second, expected in pairs:
            actual = float(
                delta_e_2000(
                    np.asarray(first, dtype=np.float64),
                    np.asarray(second, dtype=np.float64),
                )
            )
            self.assertAlmostEqual(actual, expected, places=4)


if __name__ == "__main__":
    unittest.main()

