from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from artifact_qc.evaluator import run_evaluation
from artifact_qc.generator import generate_session
from artifact_qc.incremental import run_incremental
from artifact_qc.io_utils import sha256_file
from artifact_qc.metrics import load_thresholds
from artifact_qc.verify import verify_pipeline


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "thresholds.json"


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        cls.session = generate_session(cls.root / "session", seed=20261205)
        cls.config = load_thresholds(CONFIG_PATH)
        cls.full = cls.root / "full"
        cls.state = run_evaluation(cls.session, cls.config, cls.full)
        cls.report = json.loads((cls.full / "report.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_generator_is_deterministic(self) -> None:
        second = generate_session(self.root / "session_second", seed=20261205)
        first_manifest = (
            self.session / "manifest.json"
        ).read_bytes()
        second_manifest = (
            second / "manifest.json"
        ).read_bytes()
        self.assertEqual(first_manifest, second_manifest)
        for relative in (
            "images/under.png",
            "images/normal.png",
            "images/over.png",
            "masks/all_dark_marker.png",
            "masks/local_highlight_marker.png",
        ):
            self.assertEqual(
                sha256_file(self.session / relative),
                sha256_file(second / relative),
            )

    def test_default_result_matches_truth_and_markers(self) -> None:
        self.assertEqual(self.state["status"], "complete")
        self.assertTrue(self.report["consistency"]["ok"])
        self.assertTrue(self.report["truth_alignment"]["all_match"])
        marker_rows = [
            row
            for row in self.report["conclusions"]
            if row["all_dark_marker"] or row["local_highlight_marker"]
        ]
        self.assertEqual(len(marker_rows), 2)
        self.assertTrue(all(isinstance(row["discernible"], bool) for row in marker_rows))
        all_dark = next(
            row for row in marker_rows if row["region_id"] == "all_dark_marker"
        )
        highlight = next(
            row for row in marker_rows if row["region_id"] == "local_highlight_marker"
        )
        self.assertFalse(all_dark["discernible"])
        self.assertEqual(all_dark["primary_factor"], "exposure")
        self.assertFalse(highlight["discernible"])
        self.assertEqual(highlight["primary_factor"], "exposure")

    def test_resume_is_identical_to_uninterrupted(self) -> None:
        interrupted = self.root / "resumed"
        run_evaluation(
            self.session,
            self.config,
            interrupted,
            interrupt_after_regions=2,
        )
        resumed = run_evaluation(
            self.session,
            self.config,
            interrupted,
            resume=True,
        )
        self.assertEqual(resumed["status"], "complete")
        for relative in (
            "region_scores.csv",
            "over_limit_regions.csv",
            "region_conclusions.csv",
            "report.json",
            "scores/normal/pixel_risk_score.npy",
        ):
            self.assertEqual(
                sha256_file(self.full / relative),
                sha256_file(interrupted / relative),
            )

    def test_threshold_increment_reuses_metrics_and_changes_advice(self) -> None:
        output = self.root / "threshold_incremental"
        incremental = run_incremental(
            self.session,
            self.full,
            output,
            self.config,
            threshold_delta=-0.20,
        )
        self.assertTrue(incremental["accepted"])
        report = json.loads(
            (output / "incremental_report.json").read_text(encoding="utf-8")
        )
        self.assertTrue(report["full_compare"]["match"])
        self.assertEqual(
            report["recomputation"]["region_band_metrics_recomputed"], 0
        )
        self.assertGreater(
            len(report["threshold_update"]["changed_recommendations"]), 0
        )
        for name in (
            "laplacian_energy.npy",
            "sharpness_component.npy",
            "pixel_risk_score.npy",
        ):
            self.assertEqual(
                sha256_file(self.full / "scores" / "over" / name),
                sha256_file(output / "scores" / "over" / name),
            )

    def test_image_increment_touches_only_affected_region_band(self) -> None:
        manifest = json.loads(
            (self.session / "manifest.json").read_text(encoding="utf-8")
        )
        region = next(
            item
            for item in manifest["regions"]
            if item["id"] == "stamp_edge_faded"
        )
        with Image.open(self.session / "images" / "over.png") as image:
            pixels = np.asarray(image.convert("L"), dtype=np.uint8).copy()
        x, y, width, height = region["bbox"]
        pixels[y : y + height, x : x + width] = (
            255 - pixels[y : y + height, x : x + width]
        )
        replacement = self.root / "replacement_over.png"
        Image.fromarray(pixels, mode="L").save(replacement)
        output = self.root / "image_incremental"
        incremental = run_incremental(
            self.session,
            self.full,
            output,
            self.config,
            replacement_band="over",
            replacement_path=replacement,
        )
        self.assertTrue(incremental["accepted"])
        report = json.loads(
            (output / "incremental_report.json").read_text(encoding="utf-8")
        )
        self.assertTrue(report["full_compare"]["match"])
        self.assertEqual(report["replacement"]["changed_region_count"], 1)
        self.assertEqual(
            report["recomputation"]["region_band_metrics_recomputed"], 1
        )

    def test_incremental_rejects_mismatch_and_falls_back_to_full(self) -> None:
        corrupt_baseline = self.root / "corrupt_baseline"
        shutil.copytree(self.full, corrupt_baseline)
        snapshot_path = corrupt_baseline / "state" / "snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot["regions"]["inscription_edge_faded"]["bands"]["normal"][
            "sharpness_score"
        ] += 0.10
        snapshot_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        replacement = self.root / "fallback_replacement.png"
        with Image.open(self.session / "images" / "over.png") as image:
            pixels = np.asarray(image.convert("L"), dtype=np.uint8).copy()
        pixels[0:20, 0:20] = 255 - pixels[0:20, 0:20]
        Image.fromarray(pixels, mode="L").save(replacement)
        output = self.root / "fallback_increment"
        result = run_incremental(
            self.session,
            corrupt_baseline,
            output,
            self.config,
            replacement_band="over",
            replacement_path=replacement,
        )
        self.assertFalse(result["accepted"])
        self.assertTrue(result["rejected"])
        self.assertTrue(result["fallback_to_full"])
        self.assertGreater(result["full_compare"]["difference_count"], 0)
        self.assertTrue((output / "incremental_report.json").exists())
        self.assertTrue((output / "report.json").exists())

    def test_end_to_end_verification(self) -> None:
        report = verify_pipeline(self.root / "verification", CONFIG_PATH)
        self.assertTrue(report["all_checks_passed"])
        self.assertEqual(report["failed_count"], 0)


if __name__ == "__main__":
    unittest.main()
