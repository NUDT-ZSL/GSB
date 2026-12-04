import unittest

import numpy as np

from puppet_skinning.generator import make_sample
from puppet_skinning.hierarchy import build_skinning_palette, compute_inverse_bind_matrices
from puppet_skinning.mathutil import IDENTITY_QUAT, quat_from_axis_angle
from puppet_skinning.model import Bone, FramePose
from puppet_skinning.pipeline import AnalysisPipeline
from puppet_skinning.skinning import dual_quaternion_skin, linear_blend_skin
from puppet_skinning.weights import normalize_weight_table


class SkinningTests(unittest.TestCase):
    def test_frame_zero_lbs_matches_bind_pose(self) -> None:
        sample = make_sample(seed=20260214)
        pipeline = AnalysisPipeline(sample, 0.8)
        pipeline.ensure_all()
        frame0 = pipeline.cache[0]
        np.testing.assert_allclose(frame0.lbs.positions, sample.vertices, atol=1e-12)
        np.testing.assert_allclose(frame0.lbs.normals, sample.bind_normals, atol=1e-12)
        np.testing.assert_allclose(frame0.dqs.positions, sample.vertices, atol=1e-12)

    def test_normals_are_unit_for_valid_vertices(self) -> None:
        sample = make_sample(seed=20260214)
        pipeline = AnalysisPipeline(sample, 0.8)
        pipeline.ensure_all()
        for idx in (0, 4, 8):
            analysis = pipeline.cache[idx]
            norms = np.linalg.norm(analysis.lbs.normals, axis=1)
            np.testing.assert_allclose(norms, np.ones_like(norms), atol=1e-12)
            norms_dqs = np.linalg.norm(analysis.dqs.normals, axis=1)
            np.testing.assert_allclose(norms_dqs, np.ones_like(norms_dqs), atol=1e-12)

    def test_bind_pose_and_unrecoverable_vertices_stay_fixed(self) -> None:
        sample = make_sample(seed=20260214)
        pipeline = AnalysisPipeline(sample, 0.8)
        pipeline.ensure_all()
        fixed = np.flatnonzero(pipeline.normalization.bind_pose_mask)
        self.assertGreater(fixed.size, 0)
        for idx in range(pipeline.frame_count):
            analysis = pipeline.cache[idx]
            np.testing.assert_allclose(
                analysis.lbs.positions[fixed],
                sample.vertices[fixed],
                atol=1e-12,
            )

    def test_single_bone_dqs_matches_lbs(self) -> None:
        bones = {"root": Bone("root", None, np.zeros(3), IDENTITY_QUAT.copy())}
        inverse = compute_inverse_bind_matrices(bones)
        pose = FramePose(
            0,
            {"root": quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), 0.7)},
            {"root": np.array([0.2, 0.1, -0.3])},
        )
        palette = build_skinning_palette(bones, pose, inverse)
        self.assertTrue(palette.ok)
        vertices = np.array([[0.1, 0.2, 0.3], [-0.4, 0.5, 0.6]])
        normals = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        norm = normalize_weight_table([[("root", 1.0)], [("root", 1.0)]], {"root"})
        lbs = linear_blend_skin(vertices, normals, norm, palette)
        dqs = dual_quaternion_skin(vertices, normals, norm, palette)
        np.testing.assert_allclose(lbs.positions, dqs.positions, atol=1e-12)
        np.testing.assert_allclose(lbs.normals, dqs.normals, atol=1e-12)

    def test_strict_degenerate_mode_freezes_every_flagged_vertex(self) -> None:
        sample = make_sample(seed=20260214)
        pipeline = AnalysisPipeline(sample, 0.8, strict_degenerate=True)
        pipeline.ensure_all()
        flagged = np.flatnonzero(pipeline.normalization.flagged)
        self.assertGreater(flagged.size, 0)
        for idx in range(pipeline.frame_count):
            analysis = pipeline.cache[idx]
            np.testing.assert_allclose(
                analysis.lbs.positions[flagged],
                sample.vertices[flagged],
                atol=1e-12,
            )
        self.assertTrue(
            all(
                not pipeline.deformation_weights.normalized_weights[int(i)]
                for i in flagged
            )
        )
        consistency = pipeline.verify_against_full_recompute()
        self.assertTrue(consistency["ok"])


if __name__ == "__main__":
    unittest.main()

