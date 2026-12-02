"""受控单元测试。运行：python3 tests/test_core.py"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tmap import edges, incremental, pipeline, primitives, subpixel
from tmap.config import DEFAULTS, validate_config
from tmap.subpixel import verify_opposite_sides


def _cfg(**kw):
    cfg = dict(DEFAULTS)
    cfg.update(kw)
    return validate_config(cfg)


def _vertical_line_img(width=3.0, contrast=145.0):
    xs = np.arange(60)
    cover = np.clip(np.minimum(xs + 0.5, 30 + width / 2)
                    - np.maximum(xs - 0.5, 30 - width / 2), 0, 1)
    profile = 205.0 - contrast * cover
    return np.repeat(profile[None, :], 30, axis=0)


def test_subpixel_accuracy_straight_edge():
    """理想直线边缘：亚像素定位误差 < 0.2px，偏移量钳制在半像素内。"""
    img = _vertical_line_img(width=3.0)
    er = edges.detect_edges(img, 1.0, 5.0, 20.0)
    sp = subpixel.refine_subpixel(er)
    left = sp.sub_xy[sp.pixel_yx[:, 1] < 30]
    right = sp.sub_xy[sp.pixel_yx[:, 1] > 30]
    err_l = np.abs(left[:, 0] - 28.5).mean()
    err_r = np.abs(right[:, 0] - 31.5).mean()
    assert err_l < 0.2 and err_r < 0.2, (err_l, err_r)
    assert np.abs(sp.offset).max() <= 0.5 + 1e-9
    print(f"ok straight-edge accuracy left={err_l:.3f} right={err_r:.3f}")


def test_opposite_side_ideal():
    """理想细线：轮廓两侧偏移方向相反（100%）。"""
    img = _vertical_line_img(width=3.0)
    er = edges.detect_edges(img, 1.0, 5.0, 20.0)
    sp = subpixel.refine_subpixel(er)
    checked, passed = verify_opposite_sides(sp)
    assert checked > 0 and passed == checked, (passed, checked)
    print(f"ok opposite-side {passed}/{checked}")


def test_arc_fit_accuracy():
    """合成圆盘：拟合半径/圆心误差 < 0.3px。"""
    yy, xx = np.mgrid[0:100, 0:100]
    rr = np.hypot(yy - 50.0, xx - 50.0)
    img = np.where(rr <= 30.0, 70.0, 205.0)
    er = edges.detect_edges(img, 1.0, 5.0, 20.0)
    sp = subpixel.refine_subpixel(er)
    cfg = _cfg(min_support=10)
    prims = primitives.fit_primitives(sp, er.edge_mask, cfg)
    prims = primitives.merge_compatible_arcs(prims, sp.sub_xy, cfg)
    arcs = [p for p in prims if p.kind == "arc" and p.support > 50]
    assert arcs, "no arc fitted"
    best = max(arcs, key=lambda p: p.support)
    c_err = float(np.hypot(best.params["center"][0] - 50.0,
                           best.params["center"][1] - 50.0))
    r_err = abs(best.params["radius"] - 30.0)
    assert c_err < 0.3 and r_err < 0.3, (c_err, r_err)
    print(f"ok arc fit center_err={c_err:.3f} radius_err={r_err:.3f}")


def test_generator_deterministic():
    from tmap import generator

    cfg = _cfg()
    c1, _ = generator._paint_scene(cfg, (64, 64))
    c2, _ = generator._paint_scene(cfg, (64, 64))
    assert np.array_equal(c1, c2)
    print("ok generator deterministic")


def test_incremental_consistency():
    """小图补丁：增量合并结果与全量重算逐点一致。"""
    rng = np.random.default_rng(7)
    img = np.full((64, 64), 205.0)
    img[10:30, 10:30] = 80.0
    img[40:55, 35:60] = 100.0
    img = img + rng.normal(0, 1.0, img.shape)
    img = np.clip(img, 0, 255).round().astype(np.uint8)
    cfg = _cfg(resolution=[64, 64], block_size=8)
    base = pipeline.run_pipeline(img, cfg)
    arrays = {
        "mag": base["edges"].mag, "ang": base["edges"].ang,
        "edge_mask": base["edges"].edge_mask,
        "strong_mask": base["edges"].strong_mask,
        "weak_mask": base["edges"].weak_mask,
        "kept_weak_mask": base["edges"].kept_weak_mask,
        "pixel_yx": base["subpix"].pixel_yx, "sub_xy": base["subpix"].sub_xy,
        "offset": base["subpix"].offset, "grad_dir": base["subpix"].grad_dir,
        "strength": base["subpix"].strength,
    }
    cache = {"arrays": arrays, "meta": {"primitives": [], "chains": []}}
    new_img = img.copy()
    new_img[20:28, 20:28] = 255
    patch = (20, 20, 8, 8, 255)
    merged, _prims, _chains, _stats = incremental.incremental_recompute(
        img, new_img, cfg, cfg, cache, patch
    )
    full = pipeline.run_pipeline(new_img, cfg)
    report = incremental.compare_with_full(merged, full)
    assert report["consistent"], report["first_mismatch"]
    print(f"ok incremental consistent ({report['compared_points']} points)")


if __name__ == "__main__":
    test_generator_deterministic()
    test_subpixel_accuracy_straight_edge()
    test_opposite_side_ideal()
    test_arc_fit_accuracy()
    test_incremental_consistency()
    print("ALL TESTS PASSED")
