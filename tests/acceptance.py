"""验收检查：包裹对遮挡-层级一致、圆柱轮廓半径解析值、局部与全量逐像素一致."""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from organviz.contour import organ_contour
from organviz.incremental import (affected_by_plane, compare_with_full,
                                  local_update)
from organviz.model import Organ, load_sample, validate_hierarchy
from organviz.pipeline import reference_view, run_step
from organviz.render import render_scene
from organviz.sample import SEED, build_sample
from organviz.steps import render_candidates


def check_determinism(data_dir: str) -> bool:
    build_sample(data_dir, SEED)
    first = open(os.path.join(data_dir, "config.json"), "rb").read()
    meshes1 = np.load(os.path.join(data_dir, "meshes.npz"))
    snap = {k: meshes1[k].copy() for k in meshes1.files}
    build_sample(data_dir, SEED)
    second = open(os.path.join(data_dir, "config.json"), "rb").read()
    meshes2 = np.load(os.path.join(data_dir, "meshes.npz"))
    ok = first == second and all(np.array_equal(snap[k], meshes2[k]) for k in snap)
    print(f"[{'PASS' if ok else 'FAIL'}] 固定种子样本可重复生成")
    return ok


def check_hierarchy(data_dir: str) -> bool:
    sample = load_sample(data_dir)
    errors = validate_hierarchy(sample.organs)
    ok = any(e.code == "E_HIER" and e.organ == 7 for e in errors)
    print(f"[{'PASS' if ok else 'FAIL'}] E_HIER 检出非法父引用 (器官 7)")
    organs = {
        1: Organ(1, "a", 2, (0, 0, 0), np.zeros((3, 3)), np.array([[0, 1, 2]])),
        2: Organ(2, "b", 1, (0, 0, 0), np.zeros((3, 3)), np.array([[0, 1, 2]])),
    }
    cyc = validate_hierarchy(organs)
    ok2 = any(e.code == "E_HIER" and "环" in e.reason for e in cyc)
    print(f"[{'PASS' if ok2 else 'FAIL'}] E_HIER 检出层级成环")
    return ok and ok2


def check_contained_pair(data_dir: str) -> bool:
    """完全包裹器官对 (2,3)：遮挡判定与层级一致."""
    sample = load_sample(data_dir)
    pairs, inconsistencies = reference_view(sample)
    fwd = any(p.front == 2 and p.back == 3 and p.pixels > 0 for p in pairs)
    rev = any(p.front == 3 and p.back == 2 and p.pixels > 0 for p in pairs)
    flagged = any({x.organ_a, x.organ_b} == {2, 3} for x in inconsistencies)
    ok = fwd and not rev and not flagged
    print(f"[{'PASS' if ok else 'FAIL'}] 完全包裹对 (2,3)："
          f"祖先遮挡={fwd} 反向遮挡={rev} 无不一致标记={not flagged}")
    return ok


def check_cylinder_radius(data_dir: str) -> bool:
    """圆柱器官垂直轴切面轮廓为圆，半径符合解析值 0.8."""
    sample = load_sample(data_dir)
    organ = sample.organs[4]
    cr = organ_contour(organ, np.array([1.0, 0.0, 0.0]), 1.0)
    if not cr.closed or len(cr.loops) != 1:
        print(f"[FAIL] 圆柱轮廓未闭合: loops={len(cr.loops)} broken={len(cr.broken)}")
        return False
    loop = cr.loops[0]
    r = np.sqrt((loop[:, 1] - 1.5) ** 2 + (loop[:, 2] - 0.5) ** 2)
    err = float(np.abs(r - 0.8).max())
    # 三角面片离散化引入弦切误差上界 r*(1-cos(pi/n_seg)) ≈ 7.7e-6 (n_seg=720)
    ok = err < 1e-5
    print(f"[{'PASS' if ok else 'FAIL'}] 圆柱轮廓半径解析值误差 {err:.2e}")
    return ok


def check_incremental(data_dir: str) -> bool:
    """切面调整后：局部重算与从零全量重算逐像素一致，无遗漏像素."""
    sample = load_sample(data_dir)
    i = 1
    old = run_step(sample, i)
    old_offset = float(sample.steps[i].get("plane_offset", sample.plane_offset))
    new_offset = 2.2
    sample.steps[i]["plane_offset"] = new_offset
    affected = affected_by_plane(sample, old_offset, new_offset)
    candidates = render_candidates(sample, i)
    local = local_update(sample, candidates, affected, old.renders, old.comp,
                         old.contours, old.camera, new_offset)
    full_renders, full_comp = render_scene(sample, candidates, old.camera, new_offset)
    cmp = compare_with_full(local, full_comp, old.comp, old.camera.resolution)
    ok = cmp.identical and not cmp.missed
    print(f"[{'PASS' if ok else 'FAIL'}] 切面调整局部重算：受影响={sorted(affected)} "
          f"逐像素一致={cmp.identical} 遗漏={len(cmp.missed)}")
    if not ok:
        print(f"  首个不一致像素: {cmp.first_mismatch} 器官 {cmp.first_mismatch_organ}")
    same_contour = all(
        len(local.contours[oid].segments) == len(old.contours[oid].segments)
        and (len(local.contours[oid].segments) == 0
             or np.array_equal(local.contours[oid].segments,
                               old.contours[oid].segments))
        for oid in old.contours if oid not in affected)
    print(f"[{'PASS' if same_contour else 'FAIL'}] 未受影响器官轮廓保持不变")
    return ok and same_contour


def run_all(data_dir: str = "data") -> bool:
    if not os.path.exists(os.path.join(data_dir, "config.json")):
        build_sample(data_dir, SEED)
    checks = [
        check_determinism(data_dir),
        check_hierarchy(data_dir),
        check_contained_pair(data_dir),
        check_cylinder_radius(data_dir),
        check_incremental(data_dir),
    ]
    print("验收结果:", "全部通过" if all(checks) else "存在失败项")
    return all(checks)


if __name__ == "__main__":
    sys.exit(0 if run_all(sys.argv[1] if len(sys.argv) > 1 else "data") else 1)
