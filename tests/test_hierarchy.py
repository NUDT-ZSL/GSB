import unittest

import numpy as np

from puppet_skinning.hierarchy import (
    build_skinning_palette,
    compute_bind_world_transforms,
    compute_inverse_bind_matrices,
    validate_hierarchy,
)
from puppet_skinning.mathutil import IDENTITY_QUAT, quat_from_axis_angle, transform_matrix
from puppet_skinning.model import Bone, FramePose
from puppet_skinning.constants import E_HIER


def bone(name: str, parent: str | None, translation=(0.0, 0.0, 0.0)) -> Bone:
    return Bone(name, parent, np.array(translation, dtype=float), IDENTITY_QUAT.copy())


class HierarchyTests(unittest.TestCase):
    def test_cycle_returns_e_hier_and_cycle_joints(self) -> None:
        bones = {
            "a": bone("a", "c"),
            "b": bone("b", "a"),
            "c": bone("c", "b"),
        }
        result = build_skinning_palette(bones, FramePose(0), {})
        self.assertFalse(result.ok)
        self.assertEqual(result.code, E_HIER)
        self.assertEqual(result.cycle_joints, ["a", "b", "c"])
        self.assertEqual(result.missing_parents, [])

    def test_missing_parent_returns_e_hier(self) -> None:
        bones = {"child": bone("child", "ghost")}
        result = build_skinning_palette(bones, FramePose(0), {})
        self.assertFalse(result.ok)
        self.assertEqual(result.code, E_HIER)
        self.assertEqual(result.missing_parents, ["ghost"])
        self.assertEqual(result.missing_parent_children, ["child"])

    def test_valid_palette_composes_parent_and_child(self) -> None:
        bones = {
            "root": Bone("root", None, np.array([1.0, 0.0, 0.0]), IDENTITY_QUAT.copy()),
            "child": Bone("child", "root", np.array([0.5, 0.0, 0.0]), IDENTITY_QUAT.copy()),
        }
        pose = FramePose(
            0,
            {"root": quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), np.pi / 2)},
            {"root": np.array([0.2, 0.1, 0.0]), "child": np.array([0.3, 0.0, 0.0])},
        )
        inverse = compute_inverse_bind_matrices(bones)
        result = build_skinning_palette(bones, pose, inverse)
        self.assertTrue(result.ok)
        bind_world = compute_bind_world_transforms(bones)
        expected_root = transform_matrix(
            quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), np.pi / 2),
            np.array([0.2, 0.1, 0.0]),
        )
        np.testing.assert_allclose(result.world_transforms["root"], expected_root, atol=1e-12)
        expected_child = expected_root @ transform_matrix(IDENTITY_QUAT, np.array([0.3, 0.0, 0.0]))
        np.testing.assert_allclose(result.world_transforms["child"], expected_child, atol=1e-12)
        # A child rigid transform weighted only to the child is its skinning matrix.
        np.testing.assert_allclose(
            result.skinning_matrices["child"],
            expected_child @ np.linalg.inv(bind_world["child"]),
            atol=1e-12,
        )

    def test_validate_hierarchy_ok(self) -> None:
        bones = {"root": bone("root", None), "child": bone("child", "root")}
        validation = validate_hierarchy(bones)
        self.assertTrue(validation.ok)
        self.assertIsNone(validation.code)


if __name__ == "__main__":
    unittest.main()

