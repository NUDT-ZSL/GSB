from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from glaze_lab.audit import audit_output
from glaze_lab.pipeline import generate_baseline, replay_candidates, run_incremental


ROOT = Path(__file__).resolve().parents[1]
SEED = 20261208


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_inputs(source: Path, destination: Path) -> None:
    for name in ("config", "gallery", "samples", "patches"):
        shutil.copytree(source / name, destination / name)


def pixel_array(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8).copy()


class PipelineAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.temp_root = Path(cls.temporary.name)
        cls.base_work = cls.temp_root / "work"
        copy_inputs(ROOT / "work", cls.base_work)
        cls.base_output = cls.temp_root / "base"
        cls.base_summary = generate_baseline(cls.base_work, cls.base_output, SEED)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_01_fixed_seed_is_pixel_identical(self) -> None:
        second_work = self.temp_root / "work_second"
        copy_inputs(ROOT / "work", second_work)
        rng = np.random.Generator(np.random.PCG64(12345))
        new_reference = rng.integers(0, 256, size=(96, 96, 3), dtype=np.uint8)
        Image.fromarray(new_reference, mode="RGB").save(
            second_work / "gallery" / "unindexed_new_plate.png"
        )
        second_output = self.temp_root / "second"
        generate_baseline(second_work, second_output, SEED)

        first_db = sqlite3.connect(self.base_output / "glaze_lab.sqlite3")
        first_db.row_factory = sqlite3.Row
        first_rows = [dict(row) for row in first_db.execute("SELECT * FROM frames")]
        first_db.close()
        second_db = sqlite3.connect(second_output / "glaze_lab.sqlite3")
        second_db.row_factory = sqlite3.Row
        second_rows = [dict(row) for row in second_db.execute("SELECT * FROM frames")]
        second_db.close()

        self.assertEqual(len(first_rows), len(second_rows))
        for first, second in zip(
            sorted(first_rows, key=lambda row: row["frame_id"]),
            sorted(second_rows, key=lambda row: row["frame_id"]),
        ):
            self.assertEqual(first["frame_id"], second["frame_id"])
            self.assertEqual(first["pixel_sha256"], second["pixel_sha256"])
            self.assertEqual(first["latent_vector_json"], second["latent_vector_json"])
            self.assertTrue(
                np.array_equal(
                    pixel_array(self.base_output / first["image_path"]),
                    pixel_array(second_output / second["image_path"]),
                )
            )
        self.assertTrue(
            (second_work / "gallery" / "unindexed_new_plate.png").exists()
        )

    def test_02_independent_histogram_audit_matches(self) -> None:
        report = audit_output(
            self.base_output / "glaze_lab.sqlite3",
            self.temp_root / "audit.json",
            tolerance=5e-4,
        )
        self.assertTrue(report["all_match"])
        self.assertEqual(report["frame_count"], 14)
        self.assertLessEqual(report["max_absolute_metric_error"], 5e-4)

    def test_03_conditions_warnings_and_provenance(self) -> None:
        db = sqlite3.connect(self.base_output / "glaze_lab.sqlite3")
        db.row_factory = sqlite3.Row
        warnings = [dict(row) for row in db.execute("SELECT * FROM warnings")]
        codes = {warning["code"] for warning in warnings}
        self.assertIn("E_OXIDE_RANGE", codes)
        self.assertIn("E_GLAZE_UNKNOWN", codes)
        self.assertIn("E_PATTERN_CONFLICT", codes)

        missing = db.execute(
            """
            SELECT p.* FROM provenance p
            WHERE p.component IN ('glaze_name', 'oxide.MgO') AND p.missing = 1
            """
        ).fetchall()
        self.assertGreaterEqual(len(missing), 2)
        self.assertTrue(all(row["source_type"] == "missing_filled" for row in missing))
        self.assertTrue(all(row["reference_id"] for row in missing))

        frame = db.execute(
            "SELECT * FROM frames WHERE frame_id = 'T-002-F01'"
        ).fetchone()
        self.assertEqual(frame["condition_trusted"], 0)
        self.assertIn("MgO_missing", frame["untrusted_reasons_json"])
        db.close()

    def test_04_replay_restores_exact_pixels_and_provenance(self) -> None:
        replay_dir = self.temp_root / "replay"
        manifest = replay_candidates(
            self.base_output / "glaze_lab.sqlite3",
            replay_dir,
            "R-101",
            SEED,
        )
        self.assertTrue(manifest["all_pixels_equal"])
        self.assertTrue(manifest["all_trajectories_equal"])
        self.assertTrue(manifest["all_noise_schedules_equal"])
        self.assertTrue(manifest["all_provenance_equal"])
        for item in manifest["frames"]:
            self.assertEqual(
                item["original_pixel_sha256"], item["replay_pixel_sha256"]
            )

    def test_05_incremental_subset_matches_full_recompute(self) -> None:
        incremental_output = self.temp_root / "incremental"
        summary = run_incremental(
            self.base_work,
            self.base_output,
            incremental_output,
            self.base_work / "patches" / "local_adjustment.json",
        )
        expected_affected = {
            "T-001-F01",
            "T-001-F02",
            "T-001-F03",
            "T-006-F01",
            "T-006-F02",
            "T-006-F03",
        }
        self.assertEqual(set(summary["affected_frame_ids"]), expected_affected)
        self.assertEqual(summary["regenerated_count"], 6)
        self.assertEqual(summary["unchanged_count"], 8)
        manifest = json.loads(
            (incremental_output / "incremental_manifest.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertTrue(manifest["all_unaffected_pixels_equal"])
        self.assertTrue(manifest["all_unaffected_provenance_equal"])

        full_work = self.temp_root / "work_patched_full"
        copy_inputs(ROOT / "work", full_work)
        descriptions = full_work / "samples" / "trial_descriptions.txt"
        text = descriptions.read_text(encoding="utf-8")
        text = text.replace("窑温=1280", "窑温=1305", 1)
        text = text.replace(
            "纹样=流釉:0.40,开片:0.30",
            "纹样=鹧鸪斑:0.42,开片:0.30",
            1,
        )
        descriptions.write_text(text, encoding="utf-8")
        full_output = self.temp_root / "full_patched"
        generate_baseline(full_work, full_output, SEED)

        for frame_id in sorted(expected_affected):
            self.assertTrue(
                np.array_equal(
                    pixel_array(incremental_output / "frames" / f"{frame_id}.png"),
                    pixel_array(full_output / "frames" / f"{frame_id}.png"),
                ),
                msg=frame_id,
            )
        for frame_id in sorted(
            {
                "T-002-F01",
                "T-002-F02",
                "T-003-F01",
                "T-003-F02",
                "T-004-F01",
                "T-004-F02",
                "T-005-F01",
                "T-005-F02",
            }
        ):
            self.assertTrue(
                np.array_equal(
                    pixel_array(incremental_output / "frames" / f"{frame_id}.png"),
                    pixel_array(self.base_output / "frames" / f"{frame_id}.png"),
                ),
                msg=frame_id,
            )

    def test_06_ranking_is_stable(self) -> None:
        first = json.loads(
            (self.base_output / "ranking.json").read_text(encoding="utf-8")
        )
        fresh_output = self.temp_root / "ranking_repeat"
        generate_baseline(self.base_work, fresh_output, SEED)
        second = json.loads(
            (fresh_output / "ranking.json").read_text(encoding="utf-8")
        )
        self.assertEqual(first["stable_sort_key"], second["stable_sort_key"])
        self.assertEqual(
            [item["recipe_id"] for item in first["candidates"]],
            [item["recipe_id"] for item in second["candidates"]],
        )
        self.assertEqual(first["recommendations"], second["recommendations"])


if __name__ == "__main__":
    unittest.main()
