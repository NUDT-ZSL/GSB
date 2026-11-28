from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from broadcast_subtitle.incremental import apply_change_sequence
from broadcast_subtitle.pipeline import run_pipeline
from broadcast_subtitle.sample import generate_project
from broadcast_subtitle.verify import verify_workspace


class EndToEndTests(unittest.TestCase):
    def test_seed_is_deterministic(self) -> None:
        first = generate_project(20261129)
        second = generate_project(20261129)
        self.assertEqual(first.to_dict(), second.to_dict())
        different = generate_project(20261130)
        self.assertNotEqual(first.to_dict(), different.to_dict())

    def test_change_scope_is_incremental(self) -> None:
        project = generate_project()
        changes = apply_change_sequence(project, project.changes)
        self.assertEqual(len(changes), len(project.changes))
        self.assertLess(len(changes[0].affected_cue_ids), 9)
        self.assertGreater(len(changes[0].affected_cue_ids), 0)
        self.assertEqual(len(changes[3].affected_cue_ids), 9)
        self.assertEqual(changes[5].affected_cue_ids, ("cue_09",))

    def test_pipeline_truth_and_incremental_verification(self) -> None:
        project = generate_project()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = run_pipeline(project, root)
            self.assertTrue(report["ok"])
            self.assertTrue((root / "ground_truth.json").is_file())
            truth = json.loads((root / "ground_truth.json").read_text(encoding="utf-8"))
            self.assertEqual(len(truth["states"]), len(project.changes) + 1)
            self.assertIn("glyph_sequence", next(iter(truth["states"].values()))["cues"]["cue_01"])
            verification = verify_workspace(root)
            self.assertTrue(verification["ok"])
            self.assertEqual(verification["state_count"], len(project.changes) + 1)
            final = json.loads(
                (root / "final_image_sequence.json").read_text(encoding="utf-8")
            )
            for item in final["cues"]:
                self.assertTrue(Path(item["image_path"]).is_file())
            final_state = json.loads(
                (
                    root
                    / "states"
                    / report["final_state"]
                    / "diagnostic.json"
                ).read_text(encoding="utf-8")
            )
            self.assertTrue(any(record["lines"] for record in final_state))


if __name__ == "__main__":
    unittest.main()
