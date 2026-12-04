import math
import unittest

import numpy as np

from puppet_skinning.mathutil import (
    blend_dual_quaternions,
    dual_quaternion_from_rigid,
    dual_quaternion_transform_point,
    quat_from_axis_angle,
    quat_from_matrix,
    quat_rotate,
    quat_to_matrix,
)


class MathUtilTests(unittest.TestCase):
    def test_quaternion_matrix_roundtrip(self) -> None:
        for axis in (
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, 1.0, 0.0]),
            np.array([1.0, 2.0, -3.0]),
        ):
            for angle in (0.0, 17.0, 90.0, 179.0, 270.0):
                q = quat_from_axis_angle(axis, math.radians(angle))
                matrix = quat_to_matrix(q)
                q2 = quat_from_matrix(matrix)
                np.testing.assert_allclose(quat_to_matrix(q2), matrix, atol=1e-12)
                self.assertAlmostEqual(float(np.linalg.norm(q2)), 1.0, places=12)

    def test_quat_rotation_matches_matrix(self) -> None:
        q = quat_from_axis_angle(np.array([1.0, -2.0, 0.5]), math.radians(63.0))
        p = np.array([0.3, -0.7, 0.2])
        np.testing.assert_allclose(quat_rotate(q, p), quat_to_matrix(q) @ p, atol=1e-12)

    def test_dual_quaternion_point_transform(self) -> None:
        q = quat_from_axis_angle(np.array([0.2, 1.0, -0.4]), math.radians(41.0))
        t = np.array([0.7, -0.2, 0.3])
        dq = dual_quaternion_from_rigid(q, t)
        p = np.array([0.2, 0.5, -0.4])
        expected = quat_rotate(q, p) + t
        got = dual_quaternion_transform_point(dq, p)
        np.testing.assert_allclose(got, expected, atol=1e-12)

    def test_dual_quaternion_translation_blend(self) -> None:
        q = quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), math.radians(20.0))
        dq0 = dual_quaternion_from_rigid(q, np.array([0.0, 0.0, 0.0]))
        dq1 = dual_quaternion_from_rigid(q, np.array([2.0, -1.0, 0.5]))
        blended = blend_dual_quaternions(np.array([0.25, 0.75]), [dq0, dq1])
        p = np.array([0.1, 0.2, 0.3])
        expected = quat_rotate(q, p) + np.array([1.5, -0.75, 0.375])
        got = dual_quaternion_transform_point(blended, p)
        np.testing.assert_allclose(got, expected, atol=1e-12)


if __name__ == "__main__":
    unittest.main()

