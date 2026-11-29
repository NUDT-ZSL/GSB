from __future__ import annotations

import unittest

from rpd_kernel.sample import build_project
from rpd_kernel.verification import verify_sample

from .helpers import ANNOTATION_PATH, PROJECT_PATH, load_annotations, load_project_data


class SampleTests(unittest.TestCase):
    def test_committed_project_is_fixed_seed_output(self):
        self.assertEqual(
            build_project(424242),
            load_project_data(),
        )

    def test_other_seed_changes_contours_but_keeps_schema(self):
        base = build_project(424242)
        other = build_project(424243)
        self.assertNotEqual(
            base["teeth"][0]["surface_profiles"],
            other["teeth"][0]["surface_profiles"],
        )
        self.assertEqual(len(base["teeth"]), len(other["teeth"]))

    def test_frozen_annotations_acceptance_passes(self):
        report = verify_sample(
            load_project_data(),
            load_annotations(),
        )
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["truth_difference_count"], 0)
        names = {item["name"]: item for item in report["checks"]}
        self.assertEqual(names["fixed_seed_annotation_truth"]["status"], "PASS")
        self.assertEqual(names["revision_incremental_equals_full"]["status"], "PASS")
        self.assertEqual(names["undo_replay_equals_full"]["status"], "PASS")

    def test_data_files_are_present(self):
        self.assertTrue(PROJECT_PATH.exists())
        self.assertTrue(ANNOTATION_PATH.exists())


if __name__ == "__main__":
    unittest.main()
