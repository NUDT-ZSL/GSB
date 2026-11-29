from __future__ import annotations

import unittest

import numpy as np

from camp_teaching.camera import Camera
from camp_teaching.sample import generate_project
from camp_teaching.scene import Scene
from camp_teaching.validation import validate_project


class GeometryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = generate_project()
        validate_project(self.project)
        self.scene = Scene(self.project)
        self.cameras = self.scene.cameras_from_project(self.project)

    def test_low_camera_hits_slope_before_target(self) -> None:
        camera = self.cameras["cam_low"]
        target = np.asarray([0.2, 1.05, 0.35])
        hit = self.scene.first_blocker(camera.position, target)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.category, "campground_slope")
        self.assertGreater(hit.t, 0.0)
        self.assertLess(hit.t, np.linalg.norm(target - camera.position))
        query = self.scene.query_from_camera(camera, target)
        self.assertGreaterEqual(query["first_blocker"]["t"], 0.0)
        self.assertLessEqual(query["first_blocker"]["t"], 1.0)

    def test_front_camera_hits_tent_body(self) -> None:
        camera = self.cameras["cam_front"]
        hit = self.scene.first_blocker(camera.position, [0.2, 1.05, 0.35])
        self.assertIsNotNone(hit)
        self.assertEqual(hit.category, "tent_body")
        self.assertEqual(hit.object_id, "tent_a")

    def test_camera_fov_rejects_rear_point(self) -> None:
        camera = Camera.from_dict(self.project["cameras"][0])
        behind = camera.position - camera.forward * 2.0
        self.assertFalse(camera.point_in_fov(behind))

    def test_direction_query_reports_continuous_parameter(self) -> None:
        camera = self.cameras["cam_low"]
        result = self.scene.query_direction(camera, [1.0, 0.0, 0.0], 20.0)
        self.assertIsNotNone(result["first_blocker"])
        self.assertGreaterEqual(result["first_blocker"]["t"], 0.0)
        self.assertLessEqual(result["first_blocker"]["t"], 1.0)


if __name__ == "__main__":
    unittest.main()
