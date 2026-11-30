from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

from panoptic_fusion.fusion import decode_panoptic, encode_panoptic
from panoptic_fusion.output import unpack_label_rgba


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures"


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "panoptic_fusion", *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PipelineAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.output = Path(cls.temp.name) / "run"
        cls.result = run_cli(
            "build",
            "--manifest",
            str(FIXTURE / "frames.json"),
            "--categories",
            str(FIXTURE / "categories.json"),
            "--output",
            str(cls.output),
            "--verify-reference",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_build_and_reference_check(self) -> None:
        self.assertEqual(
            self.result.returncode, 0, msg=self.result.stderr + self.result.stdout
        )
        report = json.loads(
            (self.output / "reference_check.json").read_text(encoding="utf-8")
        )
        self.assertTrue(report["ok"], msg=report["mismatches"])
        self.assertEqual(report["frames_checked"], 5)
        self.assertEqual(report["pixel_comparisons"], 5 * 48 * 64)
        self.assertEqual(report["skipped_frames"], 0)

    def test_pixels_mappings_conflicts_and_stats_reconcile(self) -> None:
        mappings = json.loads(
            (self.output / "instance_mappings.json").read_text(encoding="utf-8")
        )
        stats = json.loads(
            (self.output / "cross_frame_stats.json").read_text(encoding="utf-8")
        )
        conflicts_by_frame: dict[str, int] = {}
        with (self.output / "conflicts.jsonl").open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                record = json.loads(line)
                conflicts_by_frame[record["frame_id"]] = (
                    conflicts_by_frame.get(record["frame_id"], 0) + 1
                )

        countable_ids = {1, 2, 3}
        uncountable_ids = {10, 11, 12, 13}
        for frame_stats in stats["frames"]:
            frame_id = frame_stats["frame_id"]
            labels = np.load(
                self.output / "panoptic" / f"{frame_id}.npy",
                allow_pickle=False,
            )
            category_ids, instance_ids = decode_panoptic(labels)
            self.assertTrue(np.all(np.isin(category_ids, list(countable_ids | uncountable_ids))))
            self.assertEqual(
                conflicts_by_frame.get(frame_id, 0),
                frame_stats["conflict_pixels"],
            )
            self.assertEqual(
                int(np.count_nonzero(np.isin(category_ids, list(uncountable_ids)))),
                frame_stats["uncountable_pixels"],
            )

            with np.load(
                self.output / "uncountable" / f"{frame_id}.npz",
                allow_pickle=False,
            ) as archive:
                uncountable_mask = archive["mask"].astype(bool)
                uncountable_category = archive["category_id"]
            self.assertTrue(
                np.array_equal(
                    uncountable_mask,
                    np.isin(category_ids, list(uncountable_ids)),
                )
            )
            self.assertTrue(
                np.array_equal(
                    uncountable_category[uncountable_mask],
                    category_ids[uncountable_mask],
                )
            )
            for item in frame_stats["uncountable_by_category"]:
                expected = int(np.count_nonzero(category_ids == item["category_id"]))
                self.assertEqual(item["pixel_count"], expected)
                self.assertAlmostEqual(
                    item["fraction"],
                    expected / frame_stats["pixel_count"],
                    places=7,
                )

            frame_mapping = mappings["frames"][frame_id]
            mapped_sources = set()
            for item in frame_mapping["instances"]:
                self.assertIn(item["category_id"], countable_ids)
                mapped_sources.add(item["source_instance_id"])
                self.assertEqual(
                    item["final_pixels"],
                    int(
                        np.count_nonzero(
                            instance_ids == item["panoptic_instance_id"]
                        )
                    ),
                )
                self.assertEqual(
                    item["panoptic_instance_id"],
                    encode_panoptic(
                        item["category_id"], item["panoptic_instance_id"]
                    )
                    & 0xFFFF,
                )
            self.assertEqual(len(mapped_sources), frame_stats["instance_count"])

            with Image.open(
                self.output / "panoptic" / f"{frame_id}_label.png"
            ) as image:
                packed = unpack_label_rgba(np.asarray(image))
            self.assertTrue(np.array_equal(labels, packed))

        totals = stats["totals"]
        self.assertEqual(
            totals["countable_instance_pixels"]
            + totals["semantic_only_countable_pixels"]
            + totals["uncountable_pixels"],
            totals["processed_pixel_count"],
        )
        self.assertEqual(
            totals["conflict_pixels"], sum(conflicts_by_frame.values())
        )
        self.assertGreater(
            totals["conflict_basis_counts"]["instance_overlap_priority"], 0
        )
        self.assertGreater(
            totals["conflict_basis_counts"]["semantic_fallback_low_confidence"], 0
        )

    def test_instance_confidence_basis_with_lower_threshold(self) -> None:
        output = Path(self.temp.name) / "threshold_040"
        result = run_cli(
            "build",
            "--manifest",
            str(FIXTURE / "frames.json"),
            "--categories",
            str(FIXTURE / "categories.json"),
            "--output",
            str(output),
            "--confidence-threshold",
            "0.4",
            "--verify-reference",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        stats = json.loads(
            (output / "cross_frame_stats.json").read_text(encoding="utf-8")
        )
        self.assertGreater(
            stats["totals"]["conflict_basis_counts"]["instance_confidence"], 0
        )
        self.assertGreater(
            stats["totals"]["conflict_basis_counts"][
                "semantic_fallback_low_confidence"
            ],
            0,
        )

    def test_tracking_reuses_ids_and_reports_gap(self) -> None:
        mappings = json.loads(
            (self.output / "instance_mappings.json").read_text(encoding="utf-8")
        )
        tracking = json.loads(
            (self.output / "tracking.json").read_text(encoding="utf-8")
        )
        stats = json.loads(
            (self.output / "cross_frame_stats.json").read_text(encoding="utf-8")
        )

        def panoptic_id(frame_id: str, source_id: str) -> int:
            for item in mappings["frames"][frame_id]["instances"]:
                if item["source_instance_id"] == source_id:
                    return item["panoptic_instance_id"]
            raise AssertionError(f"missing {source_id} in {frame_id}")

        a_ids = {
            panoptic_id(frame_id, "a_athlete")
            for frame_id in (
                "routine_a_000",
                "routine_a_001",
                "routine_a_002",
                "routine_a_003",
            )
        }
        self.assertEqual(len(a_ids), 1)
        b_ids = {
            panoptic_id(frame_id, "b_athlete")
            for frame_id in ("routine_a_000", "routine_a_001", "routine_a_003")
        }
        self.assertEqual(len(b_ids), 1)
        self.assertEqual(stats["totals"]["track_breaks"], 3)
        gap_events = [
            item for item in tracking["events"] if item["type"] == "track_gap_reused"
        ]
        missing_events = [
            item for item in tracking["events"] if item["type"] == "track_missing"
        ]
        self.assertEqual(len(gap_events), 3)
        self.assertEqual(len(missing_events), 3)
        self.assertTrue(all(item["gap_frames"] == 1 for item in gap_events))

    def test_cli_decode_round_trip(self) -> None:
        decoded_path = Path(self.temp.name) / "decoded.npz"
        result = run_cli(
            "decode",
            "--label",
            str(self.output / "panoptic" / "routine_a_000.npy"),
            "--categories",
            str(FIXTURE / "categories.json"),
            "--output",
            str(decoded_path),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with np.load(decoded_path, allow_pickle=False) as archive:
            labels = np.load(
                self.output / "panoptic" / "routine_a_000.npy",
                allow_pickle=False,
            )
            category_ids, instance_ids = decode_panoptic(labels)
            self.assertTrue(
                np.array_equal(archive["category_id"], category_ids.astype(np.uint16))
            )
            self.assertTrue(
                np.array_equal(archive["instance_id"], instance_ids.astype(np.uint16))
            )
            self.assertTrue(
                np.array_equal(archive["category_name"], np.vectorize({
                    1: "athlete",
                    2: "head",
                    3: "hand",
                    10: "mat",
                    11: "floor",
                    12: "apparatus",
                    13: "background",
                }.get)(category_ids))
            )


class BusinessErrorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.fixture = self.base / "fixture"
        shutil.copytree(FIXTURE, self.fixture)
        self.output = self.base / "out"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def build(self) -> subprocess.CompletedProcess[str]:
        return run_cli(
            "build",
            "--manifest",
            str(self.fixture / "frames.json"),
            "--categories",
            str(self.fixture / "categories.json"),
            "--output",
            str(self.output),
        )

    def test_mask_shape_error_is_isolated(self) -> None:
        Image.fromarray(np.zeros((8, 8), dtype=np.uint8), mode="L").save(
            self.fixture / "masks" / "routine_a_001_a_athlete.png"
        )
        result = self.build()
        self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertIn("PF-003", result.stderr)
        self.assertTrue(
            (self.output / "panoptic" / "routine_a_000.npy").exists()
        )
        self.assertFalse(
            (self.output / "panoptic" / "routine_a_001.npy").exists()
        )
        stats = json.loads(
            (self.output / "cross_frame_stats.json").read_text(encoding="utf-8")
        )
        self.assertEqual(stats["totals"]["processed_frame_count"], 4)
        self.assertEqual(stats["totals"]["skipped_frame_count"], 1)
        errors = json.loads(
            (self.output / "errors.json").read_text(encoding="utf-8")
        )
        self.assertEqual(errors[0]["code"], "PF-003")
        self.assertEqual(errors[0]["frame_id"], "routine_a_001")

    def test_semantic_shape_error_is_isolated(self) -> None:
        path = self.fixture / "semantic" / "routine_a_001.npy"
        probabilities = np.load(path, allow_pickle=False)
        np.save(path, probabilities[:-1, :, :])
        result = self.build()
        self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertIn("PF-004", result.stderr)
        self.assertTrue(
            (self.output / "panoptic" / "routine_a_000.npy").exists()
        )
        self.assertFalse(
            (self.output / "panoptic" / "routine_a_001.npy").exists()
        )

    def test_mapping_failure_is_recorded_and_frame_is_skipped(self) -> None:
        path = self.fixture / "instances" / "routine_a_001.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["instances"][0]["category"] = "unknown_body_part"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        result = self.build()
        self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertIn("PF-002", result.stderr)
        failures = json.loads(
            (self.output / "mapping_failures.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["frame_id"], "routine_a_001")
        self.assertEqual(failures[0]["source"], "instances")
        self.assertEqual(failures[0]["code"], "PF-002")
        self.assertFalse(
            (self.output / "panoptic" / "routine_a_001.npy").exists()
        )

    def test_prior_processed_output_is_byte_identical(self) -> None:
        valid_output = self.base / "valid"
        valid = run_cli(
            "build",
            "--manifest",
            str(FIXTURE / "frames.json"),
            "--categories",
            str(FIXTURE / "categories.json"),
            "--output",
            str(valid_output),
        )
        self.assertEqual(valid.returncode, 0, msg=valid.stderr)
        valid_hash = sha256(
            valid_output / "panoptic" / "routine_a_000.npy"
        )

        Image.fromarray(np.zeros((7, 7), dtype=np.uint8), mode="L").save(
            self.fixture / "masks" / "routine_a_002_a_hand.png"
        )
        result = self.build()
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            sha256(self.output / "panoptic" / "routine_a_000.npy"),
            valid_hash,
        )
        self.assertTrue(
            (self.output / "panoptic" / "routine_a_001.npy").exists()
        )
        self.assertFalse(
            (self.output / "panoptic" / "routine_a_002.npy").exists()
        )


if __name__ == "__main__":
    unittest.main()
