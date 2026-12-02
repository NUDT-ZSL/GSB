import json
import tempfile
import unittest
from pathlib import Path

from puppet_sync.acceptance import run_acceptance
from puppet_sync.generator import apply_camera_revision
from puppet_sync.incremental import compare_pipeline_results, run_incremental
from puppet_sync.mapping import prepare_track
from puppet_sync.pipeline import load_truth_frames, run_pipeline
from puppet_sync.schema import load_project_bundle


class AcceptanceWorkflowTests(unittest.TestCase):
    def test_full_workflow_hand_checks_and_incremental_consistency(self):
        with tempfile.TemporaryDirectory(prefix="puppet_acceptance_") as temp_name:
            workdir = Path(temp_name) / "runtime"
            summary = run_acceptance(workdir)

            self.assertTrue(summary["passed"], json.dumps(summary, ensure_ascii=False, indent=2))
            self.assertTrue(summary["hand_checks_passed"])
            self.assertTrue(summary["schema_guard_passed"])
            self.assertEqual(summary["incremental_conclusion"], "CONSISTENT")

            consistency_path = Path(summary["paths"]["incremental_consistency"])
            consistency = json.loads(consistency_path.read_text(encoding="utf-8"))
            self.assertEqual(consistency["conclusion"], "CONSISTENT")
            self.assertEqual(consistency["affected_shot_ids"], ["S3"])
            self.assertEqual(
                consistency["recomputed_track_keys"],
                ["S3|C3", "S3|C2"],
            )
            self.assertIn("S1|C1", consistency["reused_baseline_track_keys"])
            self.assertTrue(all(consistency["checks"].values()))

            report_dir = Path(summary["paths"]["original_report"])
            for filename in (
                "shot_timebase.csv",
                "shot_frame_table.csv",
                "frame_mapping.csv",
                "interpolation_frames.csv",
                "beat_diagnostics.csv",
                "quality_report.csv",
                "quality_failures.csv",
                "over_threshold_shots.csv",
                "diagnostic_view.md",
                "baseline/mapping_baseline.json",
                "artifacts/interpolated_frames.npz",
            ):
                self.assertTrue((report_dir / filename).is_file(), filename)

            self.assertEqual(summary["counts"]["shots"], 4)
            self.assertEqual(summary["counts"]["camera_tracks"], 8)
            self.assertEqual(summary["counts"]["inserted_frames"], 148)
            over_shots = {item["shot_id"] for item in summary["over_threshold_shots"]}
            self.assertEqual(over_shots, {"S3", "S4"})

            camera_revised_path = apply_camera_revision(
                workdir / "project",
                camera_id="C4",
                field="start_timestamp_s",
                new_value=5.98,
            )
            revised_project, clips = load_project_bundle(camera_revised_path)
            revised_tracks = {camera_id: prepare_track(clip) for camera_id, clip in clips.items()}
            revised_truth = load_truth_frames(revised_project)
            camera_revision = json.loads((camera_revised_path / "revision.json").read_text(encoding="utf-8"))
            camera_incremental, camera_meta = run_incremental(
                revised_project,
                revised_tracks,
                revised_truth,
                workdir / "reports" / "original",
                camera_revision,
            )
            camera_full = run_pipeline(revised_project, revised_tracks, revised_truth)
            camera_comparison = compare_pipeline_results(camera_full, camera_incremental, camera_meta)
            self.assertEqual(camera_comparison["conclusion"], "CONSISTENT")
            self.assertEqual(camera_meta["affected_shot_ids"], ["S4"])
            self.assertEqual(
                set(camera_meta["recomputed_track_keys"]),
                {"S4|C4", "S4|C3"},
            )
            self.assertIn("S3|C3", camera_meta["reused_baseline_track_keys"])


if __name__ == "__main__":
    unittest.main()
