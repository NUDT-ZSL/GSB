import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from puppet_skinning.cli import run_demo


class ReportingTests(unittest.TestCase):
    def test_cli_artifacts_and_acceptance_checks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = run_demo(
                seed=20260214,
                collapse_threshold=0.8,
                output_dir=temp,
                write_obj=True,
            )
            out = Path(temp)
            required = [
                "manifest.json",
                "rigid_cases.json",
                "weights_degenerate.json",
                "weights_normalization.json",
                "diagnostics.json",
                "incremental_recompute.json",
                "full_recompute_consistency.json",
                "deformed_meshes.npz",
                "summary.md",
                "bind_pose.obj",
                "frames/frame_000.json",
                "frames/frame_000_lbs.obj",
                "frames/frame_000_dqs.obj",
                "frames/frame_008.json",
                "frames/frame_008_lbs.obj",
                "frames/frame_008_dqs.obj",
            ]
            for name in required:
                self.assertTrue((out / name).exists(), name)

            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sample_id"], run["sample"].sample_id)
            self.assertEqual(manifest["seed"], 20260214)
            self.assertTrue(manifest["acceptance_checks"]["rigid_cases_ok"])
            self.assertTrue(manifest["acceptance_checks"]["incremental_full_recompute_ok"])
            self.assertEqual(manifest["acceptance_checks"]["incremental_demo"]["threshold_update"]["palette_recomputed_frames"], [])
            self.assertEqual(
                manifest["acceptance_checks"]["incremental_demo"]["threshold_update"][
                    "deformation_recomputed_frames"
                ],
                [],
            )
            degenerate = json.loads((out / "weights_degenerate.json").read_text(encoding="utf-8"))
            self.assertIn("E_WEIGHT_ZERO_SUM", degenerate["summary"]["reason_counts"])
            self.assertIn("E_WEIGHT_NEGATIVE", degenerate["summary"]["reason_counts"])
            self.assertIn("E_WEIGHT_MISSING_JOINT", degenerate["summary"]["reason_counts"])

            frame = json.loads((out / "frames/frame_008.json").read_text(encoding="utf-8"))
            self.assertEqual(frame["sample_id"], run["sample"].sample_id)
            self.assertGreater(frame["collapse"]["collapse_count"], 0)
            self.assertGreater(frame["dqs_comparison"]["positive_count"], 0)
            self.assertEqual(frame["dqs_comparison"]["negative_count"], 0)

            with np.load(out / "deformed_meshes.npz") as npz:
                self.assertEqual(npz["lbs_positions"].shape[0], run["pipeline"].frame_count)
                self.assertEqual(npz["lbs_positions"].shape[1], run["sample"].vertex_count)
                self.assertEqual(len(str(npz["sample_id"])), len(run["sample"].sample_id))

    def test_sample_id_is_stable_in_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run1 = run_demo(seed=77, collapse_threshold=0.8, output_dir=Path(temp) / "a", write_obj=False)
            run2 = run_demo(seed=77, collapse_threshold=0.8, output_dir=Path(temp) / "b", write_obj=False)
            self.assertEqual(run1["sample"].sample_id, run2["sample"].sample_id)
            manifest1 = json.loads((Path(temp) / "a" / "manifest.json").read_text(encoding="utf-8"))
            manifest2 = json.loads((Path(temp) / "b" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest1["sample_id"], manifest2["sample_id"])
            self.assertEqual(manifest1["frames"], manifest2["frames"])


if __name__ == "__main__":
    unittest.main()

