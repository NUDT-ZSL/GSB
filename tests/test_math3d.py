from __future__ import annotations

import unittest

import numpy as np

from taa_lab.math3d import (
    look_at,
    motion_vectors_for_points,
    perspective,
    project_points,
    unproject_depth,
)


class Math3DTest(unittest.TestCase):
    def test_projection_unprojection_round_trip(self) -> None:
        width, height = 64, 48
        view = look_at([0.2, 0.1, 5.0], [0.0, 0.0, -0.1])
        projection = perspective(width, height, 45.0, 0.05, 30.0)
        ys, xs = np.indices((height, width), dtype=np.float64)
        depth = 5.0 + 0.01 * xs + 0.02 * ys
        world = unproject_depth(depth, view, projection)
        uv, projected_depth, in_front = project_points(
            world, view, projection, width, height
        )
        uv = uv.reshape(height, width, 2)
        self.assertTrue(np.all(in_front))
        np.testing.assert_allclose(uv[..., 0], xs, atol=1e-10)
        np.testing.assert_allclose(uv[..., 1], ys, atol=1e-10)
        np.testing.assert_allclose(projected_depth.reshape(height, width), depth, atol=1e-10)

    def test_static_identity_motion_is_zero(self) -> None:
        width, height = 20, 16
        view = look_at([0.0, 0.0, 4.0], [0.0, 0.0, 0.0])
        projection = perspective(width, height, 50.0, 0.1, 20.0)
        depth = np.full((height, width), 4.0)
        world = unproject_depth(depth, view, projection)
        model = np.eye(4)[None, ...]
        object_ids = np.zeros((height, width), dtype=np.int16)
        motion, inside = motion_vectors_for_points(
            world,
            model,
            model,
            view,
            projection,
            width,
            height,
            object_ids,
        )
        np.testing.assert_allclose(motion, 0.0, atol=1e-12)
        self.assertTrue(np.all(inside))


if __name__ == "__main__":
    unittest.main()

