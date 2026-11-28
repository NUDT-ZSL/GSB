from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from audiobook_mastering.gating import build_gates
from audiobook_mastering.masking import estimate_masking
from audiobook_mastering.mixing import mix_chapter
from audiobook_mastering.pipeline import (
    analyze_project,
    validate_project,
    verify_remix,
)
from audiobook_mastering.project import (
    generate_project,
    iter_chapter_arrays,
    load_array,
    load_project,
)
from audiobook_mastering.service import create_app


class AcceptanceTests(unittest.TestCase):
    def test_generation_is_sample_deterministic(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first = base / "first"
            second = base / "second"
            generate_project(first, seed=7319, num_chapters=4)
            generate_project(second, seed=7319, num_chapters=4)
            root_first, manifest_first = load_project(first)
            root_second, manifest_second = load_project(second)
            self.assertEqual(
                manifest_first["chapters"], manifest_second["chapters"]
            )
            first_arrays = list(iter_chapter_arrays(root_first, manifest_first))
            second_arrays = list(iter_chapter_arrays(root_second, manifest_second))
            self.assertEqual(len(first_arrays), len(second_arrays))
            for (name_first, array_first), (name_second, array_second) in zip(
                first_arrays, second_arrays
            ):
                self.assertEqual(name_first, name_second)
                self.assertTrue(np.array_equal(array_first, array_second))

    def test_gate_mask_gain_and_remix_acceptance(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "project"
            generate_project(project, seed=20261129, num_chapters=5)
            root, manifest = load_project(project)

            branches = set()
            for chapter in manifest["chapters"]:
                dialogue = load_array(root, chapter["dialogue_path"])
                gates = build_gates(chapter, dialogue=dialogue)
                self.assertTrue(gates["pause_preserved"])
                self.assertTrue(
                    np.all(
                        gates["speech_active"][gates["pause"].astype(bool)] == 0
                    )
                )
                masking = estimate_masking(root, chapter, dialogue, gates)
                branches.add(masking["branch"])
                self.assertTrue(masking["analytic"]["passed"])
                self.assertTrue(
                    np.array_equal(
                        masking["masking_excess_db"], masking["masking_db"]
                    )
                )
                result = mix_chapter(root, chapter)
                gains = result["gains"]
                self.assertTrue(gains["constraints"]["accompaniment_gains_nonpositive"])
                self.assertTrue(gains["constraints"]["cap_respected_during_solve"])
                self.assertTrue(result["stats"]["loudness_ok"])
                self.assertTrue(result["stats"]["accompaniment_cap_ok"])
                self.assertTrue(gains["seam_report"]["passed"])
            self.assertEqual(branches, {"light", "dense"})

            analysis = analyze_project(project)
            self.assertTrue(analysis["all_passed"])
            report = verify_remix(
                project, chapter_id="ch02", pause_id=None, delta_s=0.06
            )
            self.assertTrue(report["verified"])
            self.assertEqual(
                report["comparison"]["mismatch_samples"],
                0,
            )
            self.assertTrue(report["dependency"]["unaffected_samples_preserved"])
            self.assertIn("ch02", report["dependency"]["affected_chapters"])
            self.assertIn("ch03", report["dependency"]["affected_chapters"])
            validation = validate_project(project)
            self.assertTrue(validation["checks"]["passed"])

            client = create_app(project).test_client()
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/api/project").status_code, 200)
            self.assertEqual(
                client.get("/api/chapters/ch02").status_code, 200
            )
            self.assertEqual(
                client.get("/api/remix-verification").status_code, 200
            )


if __name__ == "__main__":
    unittest.main()
