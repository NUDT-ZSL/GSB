from __future__ import annotations

from copy import deepcopy
import unittest

from camp_teaching.errors import BusinessCode, ValidationFailure
from camp_teaching.sample import generate_project
from camp_teaching.validation import validate_project


class ValidationTests(unittest.TestCase):
    def assert_code(self, mutate, expected_code: int) -> None:
        project = deepcopy(generate_project())
        mutate(project)
        with self.assertRaises(ValidationFailure) as context:
            validate_project(project)
        self.assertIn(expected_code, [error.code for error in context.exception.errors])

    def test_rejects_overlapping_timeline(self) -> None:
        def mutate(project):
            project["steps"][1]["start_seconds"] = 1.0

        self.assert_code(mutate, BusinessCode.STEP_TIMELINE_INVALID)

    def test_rejects_invalid_camera_fov(self) -> None:
        def mutate(project):
            project["cameras"][0]["fov_deg"] = 180.0

        self.assert_code(mutate, BusinessCode.CAMERA_INVALID)

    def test_rejects_invalid_visibility_threshold_order(self) -> None:
        def mutate(project):
            project["thresholds"]["partial_frame_ratio"] = 0.9

        self.assert_code(mutate, BusinessCode.THRESHOLD_INVALID)

    def test_rejects_empty_mesh(self) -> None:
        def mutate(project):
            project["equipment"][0]["mesh"]["triangles"] = []

        self.assert_code(mutate, BusinessCode.MESH_EMPTY)

    def test_rejects_bounds_mismatch(self) -> None:
        def mutate(project):
            project["equipment"][0]["bounds"]["max"][1] += 1.0

        self.assert_code(mutate, BusinessCode.BOUNDS_INVALID)

    def test_rejects_non_contract_blocking_equipment(self) -> None:
        def mutate(project):
            project["equipment"][2]["blocks_view"] = True

        self.assert_code(mutate, BusinessCode.PROJECT_SCHEMA_INVALID)

    def test_rejects_non_monotonic_trajectory(self) -> None:
        def mutate(project):
            project["steps"][0]["hand_trajectory"][1]["time_ratio"] = -0.1

        self.assert_code(mutate, BusinessCode.STEP_ACTION_INVALID)

    def test_validation_error_has_integer_code_and_path(self) -> None:
        project = deepcopy(generate_project())
        project["terrain"]["cell_size"] = [0, 1]
        with self.assertRaises(ValidationFailure) as context:
            validate_project(project)
        payload = context.exception.to_dict()
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["computed"])
        self.assertIsInstance(payload["errors"][0]["code"], int)
        self.assertEqual(payload["errors"][0]["path"], "terrain.cell_size")


if __name__ == "__main__":
    unittest.main()
