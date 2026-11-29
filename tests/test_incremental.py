from __future__ import annotations

from copy import deepcopy
import unittest
from unittest.mock import patch

from camp_teaching.errors import BusinessCode, ValidationFailure
from camp_teaching.evaluation import evaluate_project
from camp_teaching.incremental import (
    build_incremental,
    merge_incremental_results,
    verify_incremental,
)
from camp_teaching.sample import generate_project


class IncrementalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = generate_project()

    def test_combined_revision_matches_full_recomputation(self) -> None:
        revision = self.project["sample_revisions"][0]
        result = verify_incremental(self.project, revision)
        self.assertTrue(result["consistent"])
        self.assertIsNone(result["first_divergence"])
        self.assertGreater(result["reuse"]["reused_pairs"], 0)

    def test_duration_revision_closure_includes_shifted_steps(self) -> None:
        revision = {
            "revisions": [
                {
                    "kind": "step_duration",
                    "step_id": 4,
                    "duration_seconds": 3.6,
                    "budget_seconds": 3.0,
                }
            ]
        }
        result = build_incremental(self.project, revision)
        self.assertEqual(result["closure"]["steps"], [4, 5])
        self.assertEqual(
            result["closure"]["cameras"], ["cam_front", "cam_side", "cam_low"]
        )
        self.assertEqual(result["closure"]["pair_count"], 6)
        self.assertEqual(result["reuse"]["recomputed_pairs"], 6)
        self.assertEqual(result["reuse"]["reused_pairs"], 9)
        self.assertTrue(verify_incremental(self.project, revision)["consistent"])

    def test_camera_revision_closure_is_one_camera(self) -> None:
        revision = {
            "revisions": [
                {
                    "kind": "camera",
                    "camera_id": "cam_side",
                    "position": [-2.5, 1.6, -2.6],
                    "fov_deg": 68.0,
                }
            ]
        }
        result = build_incremental(self.project, revision)
        self.assertEqual(result["closure"]["steps"], [1, 2, 3, 4, 5])
        self.assertEqual(result["closure"]["cameras"], ["cam_side"])
        self.assertEqual(result["closure"]["pair_count"], 5)
        self.assertEqual(result["reuse"]["recomputed_pairs"], 5)
        self.assertTrue(verify_incremental(self.project, revision)["consistent"])

    def test_equipment_revision_covers_referencing_steps(self) -> None:
        tent = self.project["equipment"][0]
        position = list(tent["pose"]["position"])
        position[0] += 0.1
        revision = {
            "revisions": [
                {
                    "kind": "equipment_pose",
                    "equipment_id": "tent_a",
                    "pose": {
                        "position": position,
                        "rotation_deg": [0.0, 27.0, 0.0],
                    },
                }
            ]
        }
        result = build_incremental(self.project, revision)
        closure_pairs = {
            (item["step_id"], item["camera_id"])
            for item in result["closure"]["pairs"]
        }
        for camera in self.project["cameras"]:
            for step_id in (1, 2, 5):
                self.assertIn((step_id, camera["camera_id"]), closure_pairs)
        self.assertTrue(verify_incremental(self.project, revision)["consistent"])

    def test_persisted_base_result_is_reused(self) -> None:
        revision = self.project["sample_revisions"][0]
        base = evaluate_project(self.project)
        from_cache = build_incremental(self.project, revision, base)
        from_memory = build_incremental(self.project, revision)
        self.assertEqual(from_cache["closure"], from_memory["closure"])
        self.assertEqual(
            from_cache["visibility"]["results"],
            from_memory["visibility"]["results"],
        )

    def test_wrong_cache_fingerprint_is_rejected(self) -> None:
        base = evaluate_project(self.project)
        base["project_fingerprint"] = "wrong"
        with self.assertRaises(ValidationFailure) as context:
            build_incremental(
                self.project,
                self.project["sample_revisions"][0],
                deepcopy(base),
            )
        self.assertEqual(
            context.exception.errors[0].code, BusinessCode.RESULT_CACHE_INVALID
        )

    def test_incomplete_cache_is_rejected(self) -> None:
        base = evaluate_project(self.project)
        base["visibility"]["results"] = base["visibility"]["results"][:-1]
        with self.assertRaises(ValidationFailure) as context:
            build_incremental(
                self.project,
                self.project["sample_revisions"][0],
                base,
            )
        self.assertEqual(
            context.exception.errors[0].code, BusinessCode.RESULT_CACHE_INVALID
        )

    def test_malformed_revision_ids_use_business_error(self) -> None:
        revision = {
            "revisions": [
                {"kind": "camera", "camera_id": ["not", "hashable"]}
            ]
        }
        with self.assertRaises(ValidationFailure) as context:
            build_incremental(self.project, revision)
        self.assertEqual(
            context.exception.errors[0].code, BusinessCode.REVISION_INVALID
        )

    def test_first_divergence_shape_is_defined(self) -> None:
        result = verify_incremental(
            self.project, self.project["sample_revisions"][0]
        )
        self.assertEqual(result["mode"], "verify")
        self.assertIn("closure", result)
        self.assertIn("checked", result)

    def test_first_divergence_is_reported_when_incremental_is_wrong(self) -> None:
        def corrupt(*args, **kwargs):
            output = merge_incremental_results(*args, **kwargs)
            output["visibility"]["results"][0]["status"] = "invisible"
            return output

        with patch(
            "camp_teaching.incremental.merge_incremental_results",
            side_effect=corrupt,
        ):
            result = verify_incremental(
                self.project, self.project["sample_revisions"][0]
            )
        self.assertFalse(result["consistent"])
        self.assertEqual(result["first_divergence"]["step_id"], 1)
        self.assertEqual(result["first_divergence"]["camera_id"], "cam_front")
        self.assertEqual(
            result["first_divergence"]["field"], "visibility.status"
        )


if __name__ == "__main__":
    unittest.main()
