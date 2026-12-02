from __future__ import annotations

import unittest

import numpy as np

from camera_planner.config import PlannerConfig
from camera_planner.geometry import (
    pose_has_collision,
    projected_bbox_fraction,
    visible_surface_ratio,
)
from camera_planner.planner import (
    compare_solutions,
    derive_look_targets,
    incremental_replan,
    solve_scene,
)
from camera_planner.scene import DemoScene, make_demo_scene


class CameraPlannerPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = PlannerConfig(seed=20261203)
        cls.scene = make_demo_scene(cls.config.seed)
        cls.solution = solve_scene(cls.scene, cls.config)

    def test_seeded_scene_is_deterministic_and_nested(self) -> None:
        other = make_demo_scene(self.config.seed)
        self.assertTrue(np.array_equal(self.scene.mesh.vertices, other.mesh.vertices))
        self.assertTrue(np.array_equal(self.scene.mesh.faces, other.mesh.faces))
        self.assertTrue(
            np.array_equal(self.scene.steps.ratio_min, other.steps.ratio_min)
        )
        low = self.scene.mesh.bbox_min
        high = self.scene.mesh.bbox_max
        self.assertTrue(np.all(self.scene.mesh.part_bbox_min >= low))
        self.assertTrue(np.all(self.scene.mesh.part_bbox_max <= high))
        self.assertEqual(self.scene.mesh.part_names.shape[0], self.scene.mesh.part_count)
        self.assertEqual(
            self.scene.mesh.part_orientation_labels.shape[0],
            self.scene.mesh.part_count,
        )

    def test_look_targets_are_on_or_just_outside_focus_parts(self) -> None:
        targets = derive_look_targets(self.scene.mesh, self.scene.steps)
        for target in targets:
            low = self.scene.mesh.part_bbox_min[target.part_id]
            high = self.scene.mesh.part_bbox_max[target.part_id]
            inside = bool(
                np.all(target.point > low + 1e-4)
                and np.all(target.point < high - 1e-4)
            )
            self.assertFalse(inside, target.part_name)
            distance_to_bbox = np.minimum(
                np.abs(target.point - low),
                np.abs(high - target.point),
            )
            self.assertLessEqual(float(distance_to_bbox.min()), 0.01)

    def test_every_frame_is_collision_free(self) -> None:
        trajectory = self.solution.trajectory
        self.assertEqual(
            trajectory.frame_count,
            (len(self.solution.keyframes) - 1) * trajectory.frames_per_segment + 1,
        )
        self.assertTrue(bool(trajectory.collision_free.all()))
        for frame in range(trajectory.frame_count):
            pose = trajectory.pose_at(frame)
            self.assertFalse(pose_has_collision(self.scene.mesh, pose, self.config))

    def test_keyframes_meet_visibility_and_framing(self) -> None:
        for keyframe in self.solution.keyframes:
            samples, normals = self.scene.mesh.sample_surface(
                keyframe.part_id,
                self.config.surface_samples_per_triangle,
            )
            ratio = projected_bbox_fraction(
                samples,
                keyframe.pose,
                self.config.fov_deg,
                self.config.aspect,
            )
            visible, _, _ = visible_surface_ratio(
                self.scene.mesh,
                keyframe.part_id,
                samples,
                normals,
                keyframe.pose,
            )
            self.assertGreaterEqual(ratio, keyframe.ratio_min)
            self.assertLessEqual(ratio, keyframe.ratio_max)
            self.assertGreaterEqual(visible, self.config.visibility_threshold)
            self.assertTrue(keyframe.resolved)

    def test_smoothing_thresholds_are_satisfied(self) -> None:
        metrics = self.solution.trajectory.metrics_after
        self.assertLessEqual(
            metrics["max_translation_speed_m_s"],
            self.config.max_translation_speed,
        )
        self.assertLessEqual(
            metrics["max_angular_speed_deg_s"],
            self.config.max_angular_speed_deg,
        )

    def test_local_update_reuses_unaffected_frames(self) -> None:
        changed_index = 3
        changed_steps = self.scene.steps.with_change(
            changed_index,
            ratio_min=0.0015,
            ratio_max=0.0045,
        )
        local, affected_range = incremental_replan(
            self.solution,
            changed_steps,
            changed_index,
        )
        full = solve_scene(
            DemoScene(self.scene.mesh, changed_steps, self.scene.seed),
            self.config,
        )
        comparison = compare_solutions(
            self.solution,
            local,
            full,
            changed_index,
            affected_range,
        )
        self.assertTrue(comparison["local_vs_full"]["unaffected_frames_identical"])
        self.assertEqual(
            comparison["local_vs_full"]["max_unaffected_translation_diff"],
            0.0,
        )
        self.assertLessEqual(
            comparison["local_vs_full"]["max_unaffected_angular_diff_deg"],
            1e-4,
        )


if __name__ == "__main__":
    unittest.main()
