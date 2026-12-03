#!/usr/bin/env python3
"""Lightweight core tests (run directly: python3 tests/test_core.py).

Also compatible with pytest.  The full data-driven acceptance lives in
scripts/acceptance.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bone_assembly.config import DEFAULT_CONFIG  # noqa: E402
from bone_assembly.errors import BoneErrorCode, FragmentInputError  # noqa: E402
from bone_assembly.features import validate_annotation  # noqa: E402
from bone_assembly.geometry import (  # noqa: E402
    cyclic_profile_distance,
    resample_closed,
    shape_context,
    shape_context_distance,
)
from bone_assembly.incremental import localize_impact_with_synthetic_mismatch  # noqa: E402
from bone_assembly.grouping import UnionFind  # noqa: E402


def _circle_polygon(n=40, radius=120.0):
    theta = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.column_stack([radius * np.cos(theta), radius * np.sin(theta)])


def test_shape_context_translation_scale_rotation_invariant():
    poly = _circle_polygon()
    pts_a, _ = resample_closed(poly, 128)
    rng = np.random.default_rng(0)
    theta = float(rng.uniform(0, 2 * np.pi))
    scale = 0.63
    rot = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
    poly_b = (poly - poly.mean(0)) @ rot.T * scale + np.array([500.0, -300.0])
    pts_b, _ = resample_closed(poly_b, 128)
    ha = shape_context(pts_a)
    hb = shape_context(pts_b)
    dist, shift = shape_context_distance(ha, hb)
    assert dist < 0.02, f"SC not invariant: dist={dist}"
    from bone_assembly.geometry import curvature_profile
    ka, _ = curvature_profile(pts_a, closed=True)
    kb, _ = curvature_profile(pts_b, closed=True)
    curv_dist, corr, _, _ = cyclic_profile_distance(ka, kb)
    assert curv_dist < 0.02 and corr > 0.99


def test_input_error_codes():
    cfg = DEFAULT_CONFIG
    base_contour = [[0, 0], [10, 0], [10, 10], [0, 10], [5, 12], [2, 6]]

    def expect_code(annotation, code):
        try:
            validate_annotation(annotation, cfg)
        except FragmentInputError as exc:
            assert exc.code == code, (exc.code, code)
            return
        raise AssertionError(f"expected {code} but validation passed")

    expect_code({"fragment_id": "T", "fracture_edges": []},
                BoneErrorCode.CONTOUR_POLYGON_MISSING)
    expect_code({"fragment_id": "T", "contour": [[0, 0], [1, 0], [1, 1], [0, 1]],
                "fracture_edges": []},
                BoneErrorCode.CONTOUR_TOO_FEW_POINTS)
    expect_code({
        "fragment_id": "T", "contour": base_contour,
        "fracture_edges": [{"edge_id": "E1"}],
    }, BoneErrorCode.FRACTURE_ANNOTATION_INCOMPLETE)
    expect_code({
        "fragment_id": "T", "contour": base_contour,
        "fracture_edges": [{"edge_id": "E1",
                            "points": [[100, 100], [101, 101], [102, 100], [103, 101]]}],
    }, BoneErrorCode.FRACTURE_EDGE_TOO_SHORT)
    # Valid annotation passes.
    validate_annotation({
        "fragment_id": "T", "contour": base_contour,
        "fracture_edges": [{
            "edge_id": "E1",
            "points": [[0, 0], [20, 2], [40, -1], [60, 3], [80, 0]],
        }],
    }, cfg)


def test_union_find_and_impact_locator():
    uf = UnionFind(["A", "B", "C"])
    uf.union("A", "B")
    assert uf.find("A") == uf.find("B")
    assert uf.find("C") != uf.find("A")
    diff = localize_impact_with_synthetic_mismatch()
    assert not diff["consistent"]
    assert {x["fragment_id"] for x in diff["affected_fragments"]} == {"B"}
    assert {x["pair_key"] for x in diff["affected_pairs"]} == {"A|B"}


def _run_all():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for test in tests:
        test()
        print(f"[ok] {test.__name__}")
    print(f"All {len(tests)} core tests passed.")


if __name__ == "__main__":
    _run_all()
