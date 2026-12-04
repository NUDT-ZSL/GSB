#!/usr/bin/env python3
"""核心算法轻量自测（无 pytest 依赖，直接 python tests/test_core.py）。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dougong.normals import estimate_vertex_normals  # noqa: E402
from dougong.tangent import build_triangle_bases  # noqa: E402
from dougong.pngio import write_png, read_png  # noqa: E402
from dougong.model import Component  # noqa: E402


def _plane_component(uvs):
    V = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=float)
    F = np.array([[0, 1, 2]], dtype=np.int64)
    UV = np.array(uvs, dtype=float)
    Nref = np.tile(np.array([0.0, 0.0, 1.0]), (3, 1))
    return Component(cid="t", name="t", material="t", V=V, F=F, UV=UV,
                     Nref=Nref, region=np.array(["r"] * 3, dtype=object),
                     albedo=np.ones(3))


def test_canonical_basis_det_positive():
    comp = _plane_component([(0, 0), (1, 0), (0, 1)])
    N, _, _, _ = estimate_vertex_normals(comp.V, comp.F)
    tb = build_triangle_bases(comp, N)
    assert np.all(np.isfinite(tb.T)) and np.all(np.isfinite(tb.B))
    assert abs(tb.det[0] - 1.0) < 1e-6, tb.det
    assert tb.valid[0]
    print("PASS canonical UV -> det +1")


def test_mirrored_basis_det_negative():
    comp = _plane_component([(0, 0), (0, 1), (1, 0)])  # UV 绕序翻转
    N, _, _, _ = estimate_vertex_normals(comp.V, comp.F)
    tb = build_triangle_bases(comp, N)
    assert tb.det[0] < -0.9, tb.det
    print("PASS mirrored UV -> det -1")


def test_degenerate_uv_no_nan_and_marker():
    comp = _plane_component([(0.5, 0.5), (0.5, 0.5), (0.5, 0.5)])
    N, _, _, _ = estimate_vertex_normals(comp.V, comp.F)
    tb = build_triangle_bases(comp, N)
    assert not tb.valid[0]
    assert len(tb.markers) >= 1 and "uv_degenerate" in tb.markers[0]["reasons"]
    assert np.all(np.isfinite(tb.T)) and np.all(np.isfinite(tb.B))
    print("PASS degenerate UV -> marker + safe basis, no NaN")


def test_area_weighted_normals_grid():
    xs = np.linspace(0, 1, 5)
    ys = np.linspace(0, 1, 5)
    V = np.array([[x, y, 0.0] for y in ys for x in xs])
    F = []
    for j in range(4):
        for i in range(4):
            a = j * 5 + i
            F.append((a, a + 1, a + 5))
            F.append((a + 1, a + 6, a + 5))
    F = np.array(F)
    N, area, count, _ = estimate_vertex_normals(V, F)
    assert np.allclose(N, [0, 0, 1], atol=1e-8), N[:5]
    assert count.min() >= 1 and area.sum() > 0
    print("PASS area-weighted normals on flat grid -> +Z")


def test_png_roundtrip():
    img = (np.random.default_rng(0).integers(0, 255, size=(17, 23, 3), dtype=np.uint8))
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "t.png"
        write_png(p, img)
        back = read_png(p)
        assert back.shape == img.shape and np.array_equal(back, img)
    print("PASS PNG write/read roundtrip")


if __name__ == "__main__":
    test_canonical_basis_det_positive()
    test_mirrored_basis_det_negative()
    test_degenerate_uv_no_nan_and_marker()
    test_area_weighted_normals_grid()
    test_png_roundtrip()
    print("\n全部核心自测通过 ✅")
