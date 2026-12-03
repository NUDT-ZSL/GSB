import math

import numpy as np

from woodcraft.geometry import (
    convex_hull,
    quad_map,
    ray_polygon_t,
    rdp_simplify,
    unit_vector,
)


def test_unit_vector_and_quad_map():
    assert np.allclose(unit_vector((3, 4)), (0.6, 0.8))
    quad = [[0, 0], [100, 0], [100, 50], [0, 50]]
    assert quad_map(quad, 0.0, 0.0) == (0.0, 0.0)
    assert quad_map(quad, 1.0, 1.0) == (100.0, 50.0)
    assert quad_map(quad, 0.5, 0.5) == (50.0, 25.0)


def test_ray_polygon_hits_boundary():
    square = [[0, 0], [100, 0], [100, 100], [0, 100]]
    t = ray_polygon_t((50, 50), (1, 0), square)
    assert t is not None and abs(t - 50.0) < 1e-6
    t_back = ray_polygon_t((50, 50), (-1, 0), square)
    assert abs(t_back - 50.0) < 1e-6
    t_diag = ray_polygon_t((50, 50), (1 / math.sqrt(2), 1 / math.sqrt(2)), square)
    assert abs(t_diag - 50 * math.sqrt(2)) < 1e-6


def test_ray_outside_hits_polygon():
    square = [[0, 0], [10, 0], [10, 10], [0, 10]]
    t = ray_polygon_t((-20, 5), (1, 0), square)
    assert t is not None and abs(t - 20.0) < 1e-6


def test_hull_and_rdp():
    points = [(x, 0) for x in range(0, 11)] + [(10, y) for y in range(1, 11)] + \
             [(x, 10) for x in range(9, -1, -1)] + [(0, y) for y in range(9, 0, -1)]
    hull = convex_hull(points)
    assert len(hull) == 4
    simplified = rdp_simplify(hull + [hull[0]], epsilon=1.0)
    assert len(simplified) <= 5
