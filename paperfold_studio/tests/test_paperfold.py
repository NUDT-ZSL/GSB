"""Regression tests for the PaperFold Studio core guarantees.

Runs under both ``python3 -m pytest tests -q`` and
``python3 -m unittest discover -s tests -v``.  The seeded generator is run
into a temporary directory so the tests never touch the shipped ``data/`` and
``output/`` artifacts.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from paperfold.cli import load_config
from paperfold.generator import generate_all
from paperfold.intersect import penetration_depth, triangles_intersect
from paperfold.io_utils import read_pgm_mask
from paperfold.pipeline import run_tune_compare
from paperfold.schema import validate_dataset
from paperfold.shadow import rasterize_manual, rasterize_triangles
from paperfold.solver import solve_fold_angles
from paperfold.topology import TopologyError, build_topology


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class GeneratedSampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg, _root = load_config(None)
        cls.tmp = Path(tempfile.mkdtemp(prefix="paperfold_test_"))
        cls.bundle = generate_all(cls.cfg, cls.tmp)
        cls.data = cls.tmp / "data"
        cls.reachable = json.loads((cls.data / "sample_reachable.json").read_text(encoding="utf-8"))
        cls.unreachable = json.loads((cls.data / "sample_unreachable.json").read_text(encoding="utf-8"))
        cls.invalid = json.loads((cls.data / "sample_invalid.json").read_text(encoding="utf-8"))
        cls.chain_conflict = json.loads(
            (cls.data / "sample_chain_conflict.json").read_text(encoding="utf-8")
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_01_generation_is_byte_identical(self) -> None:
        second = Path(tempfile.mkdtemp(prefix="paperfold_det_", dir=self.tmp))
        try:
            manifest_a = self.bundle["manifest"]["files"]
            manifest_b = generate_all(self.cfg, second)["manifest"]["files"]
            self.assertEqual(set(manifest_a), set(manifest_b))
            for relative, digest in manifest_a.items():
                self.assertEqual(digest, manifest_b[relative], msg=relative)
        finally:
            shutil.rmtree(second, ignore_errors=True)

    def test_02_invalid_sample_rejected_with_coded_errors(self) -> None:
        report = validate_dataset(self.invalid)
        codes = {error["code"] for error in report.errors}
        self.assertFalse(report.ok)
        for expected in (
            "E_ID_DUPLICATE",
            "E_RANGE_ORDER",
            "E_RANGE_DEGENERATE",
            "E_EDGE_FACET_REF",
            "E_VERTEX_REF",
        ):
            self.assertIn(expected, codes)
        tagged = [e for e in report.errors if e.get("target_id") is not None]
        self.assertGreaterEqual(len(tagged), report.error_count - 1)

    def test_03_chain_conflict_names_facet_and_fold(self) -> None:
        self.assertTrue(validate_dataset(self.chain_conflict).ok)
        with self.assertRaises(TopologyError) as context:
            build_topology(self.chain_conflict)
        payload = context.exception.to_dict()
        mismatch = [
            error
            for error in payload["errors"]
            if error.get("code") == "E_CHAIN_FACET_MISMATCH"
            and error.get("fold_line_id") == "L_A_0"
            and error.get("facet_id") == "F_B1"
        ]
        self.assertEqual(len(mismatch), 1)

    def test_04_reachable_solver_recovers_truth_and_pixels(self) -> None:
        topology = build_topology(self.reachable)
        result = solve_fold_angles(
            topology, self.reachable["targets"], self.reachable["solver"]
        )
        self.assertTrue(result.converged)
        self.assertLessEqual(result.max_error_mm, self.cfg["solver"]["tol_distance_mm"])
        for joint in result.joint_records:
            self.assertGreaterEqual(joint["final_angle_deg"], joint["min_deg"] - 1e-9)
            self.assertLessEqual(joint["final_angle_deg"], joint["max_deg"] + 1e-9)
            self.assertEqual(joint["clamp_count"], 0)
        truth = self.reachable["ground_truth"]["angles_deg"]
        for fold_id, angle in truth.items():
            self.assertAlmostEqual(
                result.angles_deg[fold_id], angle, delta=2e-8, msg=fold_id
            )
        from paperfold.kinematics import forward_kinematics
        from paperfold.shadow import render_shadow_mask

        pose = forward_kinematics(topology, result.angles_deg)
        mask, _view, _triangles = render_shadow_mask(
            topology, pose, self.reachable["screen"]
        )
        reference = read_pgm_mask(self.data / "reference" / "reachable_shadow_mask.pgm")
        self.assertTrue(np.array_equal(mask, reference))

    def test_05_unreachable_crafts_triangle_collision_and_clamps(self) -> None:
        topology = build_topology(self.unreachable)
        result = solve_fold_angles(
            topology, self.unreachable["targets"], self.unreachable["solver"]
        )
        self.assertFalse(result.converged)
        records = {joint["fold_line_id"]: joint for joint in result.joint_records}
        for push_id in self.unreachable["ground_truth"]["push_joint_ids"]:
            self.assertGreater(records[push_id]["clamp_count"], 0)
            self.assertTrue(records[push_id]["clamped"])
        from paperfold.intersect import detect_intersections
        from paperfold.kinematics import forward_kinematics

        report = detect_intersections(topology, forward_kinematics(topology, result.angles_deg))
        pair_ids = {item["pair_id"] for item in report["intersections"]}
        for expected in self.unreachable["ground_truth"]["design_expected_intersections"]:
            self.assertIn(expected["pair_id"], pair_ids)
        self.assertGreaterEqual(report["adjacent_pair_count_excluded"], 1)

    def test_06_tune_local_matches_full(self) -> None:
        comparison = run_tune_compare(self.cfg, self.tmp)
        self.assertTrue(comparison["all_angles_consistent"])
        self.assertIsNone(comparison["first_inconsistent_fold"])
        self.assertTrue(comparison["shadow_pixel_comparison"]["pixels_identical"])
        ancestor_diffs = [
            item["abs_angle_diff_deg"]
            for item in comparison["angle_comparison"]
            if item["in_ancestor_set"]
        ]
        self.assertEqual(max(ancestor_diffs), 0.0)


class GeometryAndRasterTests(unittest.TestCase):
    def test_crossing_triangles_detected_with_depth(self) -> None:
        tri_a = np.array(
            [[0.0, 0.0, 0.0], [20.0, 0.0, 0.0], [0.0, 20.0, 0.0]]
        )
        tri_b = np.array(
            [[5.0, 2.0, -6.0], [5.0, 8.0, 6.0], [5.0, 2.0, 6.0]]
        )
        hit, _points, kind = triangles_intersect(tri_a, tri_b)
        self.assertTrue(hit, f"expected crossing, kind={kind}")
        depth, d1, d2, depth_kind = penetration_depth(tri_a, tri_b)
        self.assertGreater(depth, 0.0)
        self.assertIn(depth_kind, {"crossing", "coplanar_overlap"})

    def test_rasterizers_agree_on_triangles(self) -> None:
        triangles = [
            np.array([[4.0, 4.0], [30.0, 6.0], [8.0, 26.0]]),
            np.array([[20.0, 20.0], [34.0, 34.0], [12.0, 30.0]]),
        ]
        vectorized = rasterize_triangles(triangles, 40, 36)
        manual = rasterize_manual(triangles, 40, 36)
        self.assertTrue(np.array_equal(vectorized, manual))
        self.assertGreater(int(vectorized.sum()), 10)

    def test_rotation_about_line_preserves_axis_and_lengths(self) -> None:
        from paperfold.geometry3d import apply_transform, rotation_about_line

        axis_point = np.array([10.0, 2.0, 0.0])
        axis_dir = np.array([1.0, 0.0, 0.0])
        matrix = rotation_about_line(axis_point, axis_dir, np.pi / 3.0)
        axis_point_world = apply_transform(matrix, axis_point[None, :])[0]
        self.assertTrue(np.allclose(axis_point_world, axis_point, atol=1e-12))
        point = np.array([[0.0, 5.0, 0.0]])
        moved = apply_transform(matrix, point)[0]
        original_distance = float(np.linalg.norm(point[0] - axis_point))
        self.assertAlmostEqual(
            float(np.linalg.norm(moved - axis_point)), original_distance, places=10
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
