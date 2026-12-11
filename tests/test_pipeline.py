from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mountain_rescue.demo import write_demo_batch
from mountain_rescue.geo import bearing_deg, destination_point
from mountain_rescue.inputs import angle_delta
from mountain_rescue.pipeline import generate_batch
from mountain_rescue.storage import direction_record, review_rows
from mountain_rescue.verify import verify_batch


class PipelineTests(unittest.TestCase):
    def test_geo_bearing_round_trip(self) -> None:
        lat, lon = 29.4, 102.1
        for bearing in (0.0, 47.5, 181.0, 359.0):
            target_lat, target_lon = destination_point(lat, lon, bearing, 2400.0)
            measured = bearing_deg(lat, lon, target_lat, target_lon)
            self.assertLess(abs(angle_delta(measured, bearing)), 0.01)

    def test_normal_batch_passes_all_acceptance_checks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "input.json"
            output_path = root / "out"
            write_demo_batch(
                input_path,
                task_count=3,
                directions_per_task=8,
                width=960,
                height=540,
            )
            manifest = generate_batch(input_path, output_path)
            report = verify_batch(input_path, output_path, root / "verify.json")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))
            self.assertEqual(manifest["task_count"], 3)
            self.assertEqual(manifest["direction_count"], 24)
            self.assertTrue(manifest["resources"]["ok"])
            self.assertEqual(manifest["alternative_count"], 0)

            database = Path(manifest["database_path"])
            connection = sqlite3.connect(database)
            try:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM navigation_frames WHERE run_id = ?",
                        (manifest["run_id"],),
                    ).fetchone()[0],
                    24,
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM directions WHERE run_id = ? AND status = 'ok'",
                        (manifest["run_id"],),
                    ).fetchone()[0],
                    24,
                )
            finally:
                connection.close()

            first_frame = manifest["tasks"][0]
            with (output_path / first_frame["manifest_path"]).open(
                "r", encoding="utf-8"
            ) as handle:
                task_manifest = json.load(handle)
            self.assertEqual(
                len(task_manifest["navigation_frames"]),
                len(task_manifest["directions"]),
            )
            self.assertTrue(all(frame["status_present"] for frame in task_manifest["navigation_frames"]))
            first_direction = task_manifest["directions"][0]
            self.assertTrue((output_path / first_direction["image_path"]).is_file())
            record = direction_record(
                database,
                task_manifest["task_id"],
                first_direction["direction_id"],
                run_id=manifest["run_id"],
            )
            self.assertIsNotNone(record)
            self.assertEqual(record["terrain_version"], task_manifest["versions"]["terrain"])
            self.assertGreater(len(record["text_entries"]), 0)
            self.assertEqual(review_rows(database, run_id=manifest["run_id"]), [])

    def test_anomalies_are_attributed_and_navigation_stays_complete(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "anomalies.json"
            output_path = root / "out"
            write_demo_batch(
                input_path,
                task_count=3,
                directions_per_task=8,
                inject_anomalies=True,
                width=960,
                height=540,
            )
            manifest = generate_batch(input_path, output_path)
            report = verify_batch(input_path, output_path)
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))
            self.assertGreater(manifest["alternative_count"], 0)
            self.assertLessEqual(manifest["regenerated_fraction"], 0.25 + 1e-9)

            database = Path(manifest["database_path"])
            reviews = review_rows(database, run_id=manifest["run_id"])
            self.assertGreater(len(reviews), 0)
            allowed = {"condition_conflict", "outline_break", "landmark_misplacement"}
            for review in reviews:
                self.assertIn(review["reason_category"], allowed)
                self.assertTrue(review["involved_refs"])
                self.assertIsNotNone(review["substitute_source"])
            details = " ".join(review["reason_detail"] for review in reviews)
            self.assertIn("可见性", details)
            self.assertIn("俯仰", details)
            self.assertIn("乱序", details)

            connection = sqlite3.connect(database)
            try:
                contradictions = connection.execute(
                    """
                    SELECT text, terrain_segment_id, reason_category
                    FROM text_entries JOIN reviews USING (run_id, task_id, reported_index)
                    WHERE text_entries.run_id = ? AND is_contradiction = 1
                    """,
                    (manifest["run_id"],),
                ).fetchall()
                self.assertGreater(len(contradictions), 0)
                for text, segment_id, category in contradictions:
                    self.assertTrue(text)
                    self.assertTrue(segment_id)
                    self.assertEqual(category, "condition_conflict")
                nav_missing_status = connection.execute(
                    """
                    SELECT COUNT(*) FROM navigation_frames
                    WHERE run_id = ? AND (status IS NULL OR status = '')
                    """,
                    (manifest["run_id"],),
                ).fetchone()[0]
                self.assertEqual(nav_missing_status, 0)
                duplicate_rows = connection.execute(
                    """
                    SELECT COUNT(*) FROM directions
                    WHERE run_id = ? AND sequence_issue_json LIKE '%duplicate_azimuth%'
                    """,
                    (manifest["run_id"],),
                ).fetchone()[0]
                out_of_order_rows = connection.execute(
                    """
                    SELECT COUNT(*) FROM directions
                    WHERE run_id = ? AND sequence_issue_json LIKE '%out_of_order%'
                    """,
                    (manifest["run_id"],),
                ).fetchone()[0]
                self.assertGreater(duplicate_rows, 0)
                self.assertGreater(out_of_order_rows, 0)
            finally:
                connection.close()

    def test_missing_terrain_segment_becomes_outline_alternative(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = write_demo_batch(
                root / "input.json",
                task_count=3,
                directions_per_task=8,
                width=800,
                height=450,
            )
            for task in payload["tasks"]:
                task["terrain"]["segments"] = [
                    segment
                    for segment in task["terrain"]["segments"]
                    if segment["segment_id"] != "T01-012"
                    or task["task_id"] != "RESCUE-001"
                ]
            input_path = root / "gap.json"
            with input_path.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            manifest = generate_batch(input_path, root / "out")
            report = verify_batch(input_path, root / "out")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))
            database = Path(manifest["database_path"])
            connection = sqlite3.connect(database)
            try:
                row = connection.execute(
                    """
                    SELECT reason_category, reason_detail FROM reviews
                    WHERE run_id = ? AND reason_category = 'outline_break'
                    LIMIT 1
                    """,
                    (manifest["run_id"],),
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertIn("覆盖率", row[1])
            finally:
                connection.close()

    def test_direction_level_missing_visibility_is_not_hidden_by_global_text(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = write_demo_batch(
                root / "input.json",
                task_count=3,
                directions_per_task=8,
                width=800,
                height=450,
            )
            payload["tasks"][0]["directions"][0]["landmark_visibility"] = {
                "L01-01": ""
            }
            input_path = root / "missing-visibility.json"
            with input_path.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            manifest = generate_batch(input_path, root / "out")
            report = verify_batch(input_path, root / "out")
            self.assertTrue(report["ok"], json.dumps(report["checks"], ensure_ascii=False, indent=2))
            reviews = review_rows(
                Path(manifest["database_path"]), run_id=manifest["run_id"]
            )
            self.assertEqual(len(reviews), 1)
            self.assertEqual(reviews[0]["direction_id"], "M01-D001")
            self.assertEqual(reviews[0]["reason_category"], "condition_conflict")
            self.assertIn("L01-01", reviews[0]["involved_refs"])


if __name__ == "__main__":
    unittest.main()
