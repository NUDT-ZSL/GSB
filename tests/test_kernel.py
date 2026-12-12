from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from coastmotion.demo import write_demo_batch
from coastmotion.model import Camera
from coastmotion.parsing import parse_motion
from coastmotion.pipeline import generate_batch
from coastmotion.storage import compare_segment, frame_lookup
from coastmotion.trajectory import build_trajectory
from coastmotion.verify import verify_batch


class ParsingTests(unittest.TestCase):
    def test_chinese_motion_sentence(self) -> None:
        camera = Camera(width=1024, height=768, focal_px=1000.0, gsd_m_per_px=0.2)
        motion = parse_motion("镜头向右平移 120 像素，轻微上仰 3 度，共 90 帧，30 fps。", {}, camera)
        self.assertEqual(motion.direction, "right")
        self.assertAlmostEqual(motion.pan_px, 120.0)
        self.assertEqual(motion.frames, 90)
        self.assertAlmostEqual(motion.fps, 30.0)
        self.assertEqual(motion.pitch_sign, 1)
        self.assertGreater(motion.pitch_px, 0.0)

    def test_metric_translation_is_converted_with_gsd(self) -> None:
        camera = Camera(width=800, height=600, gsd_m_per_px=0.5)
        motion = parse_motion("向左平移 12 米，共 24 帧，25 帧/秒。", {}, camera)
        self.assertEqual(motion.direction, "left")
        self.assertAlmostEqual(motion.pan_px, 24.0)
        self.assertEqual(motion.frames, 24)
        self.assertAlmostEqual(motion.fps, 25.0)


class TrajectoryTests(unittest.TestCase):
    def test_integer_motion_respects_median_and_max_jump(self) -> None:
        cases = [
            (24, 38, 24),
            (120, 38, 90),
            (180, 0, 90),
            (220, 0, 90),
        ]
        for pan, pitch, frames in cases:
            motion = parse_motion(
                "",
                {
                    "direction": "right",
                    "translation_px": pan,
                    "frames": frames,
                    "fps": 30,
                    "pitch_px": pitch,
                    "pitch_end_deg": 2,
                },
                Camera(100, 100),
            )
            trajectory = build_trajectory(motion)
            self.assertLessEqual(trajectory.max_step, 4.0 + 1e-9, (pan, pitch, frames))
            self.assertLessEqual(trajectory.median_step, 1.5 + 1e-9, (pan, pitch, frames))
            self.assertEqual(trajectory.positions[-1][0], round(pan))

    def test_left_and_up_directions(self) -> None:
        for direction, expected in (("left", (-40, 0)), ("up", (0, -40))):
            motion = parse_motion(
                "",
                {
                    "direction": direction,
                    "translation_px": 40,
                    "frames": 32,
                    "fps": 30,
                    "pitch_px": 0,
                },
                Camera(100, 100),
            )
            trajectory = build_trajectory(motion)
            self.assertEqual(trajectory.positions[-1], expected)


class PipelineTests(unittest.TestCase):
    def test_sidecar_directory_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_payload = write_demo_batch(
                root / "source.json",
                sequence_count=1,
                width=256,
                height=192,
                frames=16,
                pan_px=16,
            )
            sequence = source_payload["sequences"][0]
            images = root / "sidecars"
            images.mkdir()
            shutil.copyfile(root / sequence["image"], images / "COAST-A.png")
            shutil.copyfile(
                root / sequence["extrapolation_sketch"]["image"],
                images / "COAST-A.sketch.png",
            )
            (images / "COAST-A.camera.txt").write_text(
                "width_px=256\nheight_px=192\nfocal_px=1100\ngsd_m_per_px=0.18\nsea_side=top\n",
                encoding="utf-8",
            )
            (images / "COAST-A.motion.txt").write_text(
                "镜头向右平移 16 像素，共 16 帧，30 fps。", encoding="utf-8"
            )
            (images / "COAST-A.shoreline.json").write_text(
                json.dumps(sequence["shoreline_control_points"], ensure_ascii=False),
                encoding="utf-8",
            )
            manifest = generate_batch(images, root / "out")
            self.assertEqual(manifest["sequence_count"], 1)
            report = verify_batch(images, root / "out")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))

    def test_normal_batch_passes_and_is_traceable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "input" / "batch.json"
            write_demo_batch(input_path, sequence_count=2, width=320, height=240, frames=24, pan_px=24)
            manifest = generate_batch(input_path, root / "out")
            self.assertEqual(manifest["sequence_count"], 2)
            self.assertEqual(manifest["frame_count"], 48)
            report = verify_batch(input_path, root / "out", root / "out" / "verify.json")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))

            for result in manifest["sequences"]:
                with Path(result["manifest_path"]).open("r", encoding="utf-8") as handle:
                    sequence_manifest = json.load(handle)
                self.assertEqual(sequence_manifest["low_confidence"], [])
                self.assertTrue(sequence_manifest["frames"][-1]["extension_regions"])
                for region in sequence_manifest["frames"][-1]["extension_regions"]:
                    self.assertTrue(region["basis_control_points"])

            first = manifest["sequences"][0]
            record = frame_lookup(
                root / "out" / "review.sqlite",
                segment_id=first["segment_id"],
                year=first["year"],
                frame_index=12,
                run_id=manifest["run_id"],
                sequence_id=first["sequence_id"],
            )
            self.assertIsNotNone(record)
            self.assertTrue(record["extension_regions"])
            self.assertEqual(record["status"], "ok")

            comparison = compare_segment(root / "out" / "review.sqlite", first["segment_id"])
            self.assertEqual(comparison["year_count"], 2)
            self.assertEqual(len(comparison["trend"]), 2)

    def test_injected_seam_defect_is_explicitly_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "input" / "batch.json"
            write_demo_batch(
                input_path,
                sequence_count=2,
                width=320,
                height=240,
                frames=24,
                pan_px=24,
                anomalies=True,
            )
            manifest = generate_batch(input_path, root / "out")
            report = verify_batch(input_path, root / "out")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))
            result = manifest["sequences"][0]
            with Path(result["manifest_path"]).open("r", encoding="utf-8") as handle:
                sequence_manifest = json.load(handle)
            self.assertGreater(len(sequence_manifest["low_confidence"]), 0)
            reason = sequence_manifest["low_confidence"][0]
            self.assertEqual(reason["reason_key"], "seam_break")
            self.assertEqual(reason["reason_category_zh"], "接缝断裂")
            self.assertIn(
                int(reason["frame_index"]),
                sequence_manifest["metrics"]["low_confidence_frames"],
            )
            self.assertLessEqual(sequence_manifest["metrics"]["false_rejection_fraction"], 0.10)

    def test_new_year_does_not_overwrite_previous_year(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "input" / "batch.json"
            write_demo_batch(input_path, sequence_count=2, width=256, height=192, frames=18, pan_px=18)
            first_manifest = generate_batch(input_path, root / "out")
            first_paths = [Path(item["manifest_path"]) for item in first_manifest["sequences"]]
            self.assertTrue(all(path.exists() for path in first_paths))

            write_demo_batch(input_path, sequence_count=2, width=256, height=192, frames=18, pan_px=20)
            second_manifest = generate_batch(input_path, root / "out")
            second_paths = [Path(item["manifest_path"]) for item in second_manifest["sequences"]]
            self.assertTrue(all(path.exists() for path in second_paths))
            self.assertFalse(set(first_paths) & set(second_paths))

            comparison = compare_segment(root / "out" / "review.sqlite", "SEG-COAST-01")
            self.assertEqual(comparison["year_count"], 2)
            self.assertEqual(sum(len(rows) for rows in comparison["years"].values()), 4)
            connection = sqlite3.connect(root / "out" / "review.sqlite")
            try:
                count = connection.execute("SELECT COUNT(*) FROM batches").fetchone()[0]
                self.assertEqual(count, 2)
            finally:
                connection.close()

    def test_light_load_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "input" / "batch.json"
            write_demo_batch(input_path, sequence_count=3, width=256, height=192, frames=16, pan_px=16)
            manifest = generate_batch(input_path, root / "out")
            report = verify_batch(input_path, root / "out")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))
            self.assertLessEqual(manifest["resources"]["elapsed_sec"], 90.0)
            self.assertLessEqual(manifest["resources"]["peak_rss_mib"], 384.0)


if __name__ == "__main__":
    unittest.main()
