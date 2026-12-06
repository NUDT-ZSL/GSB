from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from cellflow.config import GeneratorConfig, PipelineConfig
from cellflow.geometry import mask_iou, rle_decode, rle_encode
from cellflow.pipeline import run_pipeline
from cellflow.storage import BatchExistsError, BatchRepository


class GeneratorTests(unittest.TestCase):
    def test_deterministic_8bit_sample_and_known_events(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = GeneratorConfig(seed=20261207, frames=24)
            from cellflow.generator import generate_sample

            first = generate_sample(config, root / "a" / "batch")
            second = generate_sample(config, root / "b" / "batch")

            self.assertEqual(first.bright_frames[0].dtype, "uint8")
            self.assertEqual(first.bright_frames[0].shape, (260, 400))
            self.assertEqual(len(first.events), 6)
            self.assertEqual(
                [(event["event_type"], event["frame"]) for event in first.events],
                [
                    ("enter", 4),
                    ("enter", 7),
                    ("division", 8),
                    ("leave", 14),
                    ("leave", 17),
                    ("occlusion_recovery", 12),
                ],
            )
            self.assertEqual(first.truth_masks.shape, (12, 24, 260, 400))
            self.assertTrue(first.truth_masks.any())
            self.assertTrue(
                all("event_type" in record for record in first.cell_records)
            )
            division_records = [
                record
                for record in first.cell_records
                if record["event_type"] in {"division_parent", "division_child"}
            ]
            self.assertGreaterEqual(len(division_records), 24)
            self.assertTrue(
                all(
                    (left == right).all()
                    for left, right in zip(first.bright_frames, second.bright_frames)
                )
            )
            manifest = json.loads(
                (root / "a" / "batch" / "ground_truth.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["config"]["seed"], 20261207)
            self.assertTrue((root / "a" / "batch" / "culture_conditions.csv").exists())

            with Image.open(root / "a" / "batch" / "brightfield" / "frame_008.png") as image:
                self.assertEqual(image.mode, "L")

    def test_16bit_png_support(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            from cellflow.generator import generate_sample

            config = GeneratorConfig(frames=2, bit_depth=16)
            bundle = generate_sample(config, Path(temporary) / "sample")
            self.assertEqual(bundle.bright_frames[0].dtype, "uint16")
            self.assertGreater(int(bundle.bright_frames[0].max()), 255)
            with Image.open(
                Path(temporary) / "sample" / "fluorescence" / "frame_001.png"
            ) as image:
                self.assertIn(image.mode, ("I;16", "I"))
                reopened = np.asarray(image)
                self.assertEqual(reopened.dtype, np.uint16)
                self.assertEqual(reopened.shape, (260, 400))


class GeometryTests(unittest.TestCase):
    def test_iou_and_rle_roundtrip(self) -> None:
        import numpy as np

        mask = np.zeros((5, 5), dtype=bool)
        mask[1:4, 1:4] = True
        self.assertAlmostEqual(mask_iou(mask, mask), 1.0)
        encoded = rle_encode(mask)
        decoded = rle_decode(encoded)
        self.assertTrue(np.array_equal(mask, decoded))


class PipelineAcceptanceTests(unittest.TestCase):
    def test_full_pipeline_db_and_version_immutability(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = PipelineConfig(
                batch_version="unit-v1",
                db_path=str(root / "cellflow.sqlite3"),
                output_dir=str(root / "outputs"),
                sample_dir=str(root / "samples"),
                generator=GeneratorConfig(),
            )
            result = run_pipeline(config, write_overlays=False)

            self.assertTrue(result.acceptance["passed"], result.acceptance)
            checklist_path = (
                Path(config.output_dir)
                / config.batch_version
                / "consistency_checklist.json"
            )
            checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
            self.assertTrue(
                all(row["ok"] for row in checklist["reconciliation"]),
                checklist["reconciliation"],
            )
            self.assertEqual(len(result.tracks), 12)
            self.assertEqual(len(result.events), 6)
            event_keys = [
                (event.event_type, event.frame_index, event.track_id)
                for event in result.events
            ]
            self.assertIn(("division", 8, "T005"), event_keys)
            division = next(
                event for event in result.events if event.event_type == "division"
            )
            self.assertEqual(set(division.child_track_ids), {"T011", "T012"})
            recovery = next(
                event for event in result.events if event.event_type == "occlusion_recovery"
            )
            self.assertEqual(recovery.track_id, "T007")
            self.assertEqual(len(result.issues), 1)
            self.assertEqual(result.issues[0].check_code, "occlusion_gap_recovered")

            with BatchRepository(config.db_path) as repository:
                batches = repository.list_batches()
                self.assertEqual(
                    [batch["batch_version"] for batch in batches], ["unit-v1"]
                )
                events = repository.query_events("unit-v1")
                self.assertEqual(len(events), 6)
                sequence = repository.query_track_sequence("unit-v1", "T007")
                recovery_frames = [
                    observation["frame_index"]
                    for observation in sequence["observations"]
                    if observation["match_method"] == "occlusion_recovery"
                ]
                self.assertEqual(recovery_frames, [12])
                report = repository.get_acceptance_report("unit-v1")
                self.assertTrue(report["passed"])

            with self.assertRaises(BatchExistsError):
                run_pipeline(config, write_overlays=False)


if __name__ == "__main__":
    unittest.main()
