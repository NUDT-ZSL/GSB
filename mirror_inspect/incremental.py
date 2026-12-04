"""增量重算与全量对照。

- 面形网格局部修改：按受影响网格块定位失效光线（交点单元落入
  修改区域 + 1 块余量），只重算这些光线的积分与对应像素。
- 波长变化：相位 = 2*pi*OPD/lambda，直接重标定，无需重追迹。
- 焦距变化：几何改变，全部光线失效，整体重算。
增量结果与全量重算逐光线、逐像素比对，偏差别出归因。
"""
from __future__ import annotations

import numpy as np

from .config import OpticalConfig
from .render import build_phase_map, splat_ray
from .surface import HeightField
from .tracer import chief_opl, trace_rays


def block_of_cell(cell, n_blocks, grid_n):
    """网格单元 -> 分块编号 (bx, by)。"""
    if cell[0] < 0:
        return (-1, -1)
    per = (grid_n - 1) / n_blocks
    return (min(int(cell[0] / per), n_blocks - 1),
            min(int(cell[1] / per), n_blocks - 1))


def region_to_blocks(region, n_blocks, grid_n):
    """网格单元区域 [i0, j0, i1, j1] -> 受影响分块集合（含 1 块余量）。"""
    per = (grid_n - 1) / n_blocks
    bx0 = max(int(region[0] / per) - 1, 0)
    by0 = max(int(region[1] / per) - 1, 0)
    bx1 = min(int(region[2] / per) + 1, n_blocks - 1)
    by1 = min(int(region[3] / per) + 1, n_blocks - 1)
    return {(bx, by) for bx in range(bx0, bx1 + 1)
            for by in range(by0, by1 + 1)}


def find_affected_rays(base_results, blocks, n_blocks, grid_n):
    """按交点单元所属分块定位失效光线。"""
    affected = []
    for rec in base_results:
        cell = rec["cell"] if rec["cell"] is not None else [-1, -1]
        if block_of_cell(cell, n_blocks, grid_n) in blocks:
            affected.append(rec["ray_id"])
    return affected


def incremental_recompute(base, grid_new, cfg_new: OpticalConfig,
                          region=None, param_changes=None):
    """增量重算并与全量对照。

    base: 上一次运行的 dict(grid, cfg, rays, results, sum_map, cnt_map)
    region: 修改的网格单元区域 [i0, j0, i1, j1]（面形修改时给出）
    param_changes: dict，如 {"wavelength": ...} / {"focal_length": ...}
    """
    rays = base["rays"]
    cfg_old = base["cfg"]
    surface_new = HeightField(grid_new, cfg_new.radius, cfg_new.focal_length)

    param_changes = param_changes or {}
    only_wavelength = (set(param_changes) == {"wavelength"})
    affected = []

    # ---- 全量重算（对照基准）----
    full_results = trace_rays(surface_new, rays, cfg_new)
    full_mean, full_sum, full_cnt = build_phase_map(rays, full_results, cfg_new)

    deviations = []

    if only_wavelength:
        # 相位重标定：无需重追迹
        scale = cfg_old.wavelength / cfg_new.wavelength
        inc_results = []
        for rec in base["results"]:
            r2 = dict(rec)
            if rec["phase"] is not None:
                r2["phase"] = rec["phase"] * scale
            inc_results.append(r2)
        mode = "rescale(wavelength)"
        inc_mean, inc_sum, inc_cnt = build_phase_map(rays, inc_results, cfg_new)
    else:
        if "focal_length" in param_changes:
            affected = [r["ray_id"] for r in rays]
            mode = "full(focal_length)"
        else:
            blocks = region_to_blocks(region, cfg_new.n_blocks,
                                      grid_new.shape[0])
            affected = find_affected_rays(base["results"], blocks,
                                          cfg_new.n_blocks,
                                          grid_new.shape[0])
            mode = f"incremental(region, {len(affected)} rays)"

        affected_set = set(affected)
        ray_subset = [r for r in rays if r["ray_id"] in affected_set]
        sub_results = trace_rays(surface_new, ray_subset, cfg_new)
        sub_by_id = {r["ray_id"]: r for r in sub_results}

        inc_results = []
        for rec in base["results"]:
            if rec["ray_id"] in sub_by_id:
                inc_results.append(sub_by_id[rec["ray_id"]])
            else:
                inc_results.append(rec)

        # 主光线基准（活塞项）随面形变化：未重算光线按视场解析平移，
        # 无需逐光线重追迹。
        surface_old = HeightField(base["grid"], cfg_old.radius,
                                  cfg_old.focal_length)
        piston_d = {}
        for fi in range(len(cfg_new.field_angles)):
            o_new = chief_opl(surface_new, cfg_new, fi)
            o_old = chief_opl(surface_old, cfg_old, fi)
            if o_new is not None and o_old is not None:
                piston_d[fi] = o_new - o_old
        for i, rec in enumerate(inc_results):
            if rec["ray_id"] in sub_by_id:
                continue  # 已用新基准重算
            d = piston_d.get(rec["field"])
            if d is not None and rec["opd"] is not None:
                rec = dict(rec)
                rec["opd"] = rec["opd"] - d
                rec["phase"] = 2 * np.pi * rec["opd"] / cfg_new.wavelength
                inc_results[i] = rec

        # 在基准累积图上：撤销受影响光线旧贡献，叠加新贡献
        # 视场 0 的活塞相移 c 作用于所有未重算光线：整图平移 c*cnt
        c_phase = -2 * np.pi * piston_d.get(0, 0.0) / cfg_new.wavelength
        inc_cnt = base["cnt_map"].copy()
        inc_sum = base["sum_map"] + c_phase * base["cnt_map"]
        by_id = {r["ray_id"]: r for r in rays}
        old_by_id = {r["ray_id"]: r for r in base["results"]}
        new_by_id = {r["ray_id"]: r for r in inc_results}
        for rid in affected:
            old = old_by_id.get(rid)
            new = new_by_id.get(rid)
            o = by_id[rid]["origin"]
            xn = float(o[0]) / cfg_new.radius
            yn = float(o[1]) / cfg_new.radius
            if old and old["status"] == "OK" and old["field"] == 0:
                splat_ray(inc_sum, inc_cnt, xn, yn, old["phase"] + c_phase,
                          sign=-1.0)
            if new and new["status"] == "OK" and new["field"] == 0:
                splat_ray(inc_sum, inc_cnt, xn, yn, new["phase"], sign=+1.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            inc_mean = np.where(inc_cnt > 0,
                                inc_sum / np.maximum(inc_cnt, 1e-30), np.nan)

    # ---- 逐光线比对 ----
    full_by_id = {r["ray_id"]: r for r in full_results}
    n_ray_mismatch = 0
    affected_set = set(affected)
    for rec in inc_results:
        ref = full_by_id[rec["ray_id"]]
        d_opd = None
        if rec["opd"] is not None and ref["opd"] is not None:
            d_opd = abs(rec["opd"] - ref["opd"])
        mismatch = (rec["status"] != ref["status"]
                    or (d_opd is not None and d_opd > cfg_new.opd_tol)
                    or ((rec["opd"] is None) != (ref["opd"] is None)))
        if mismatch:
            n_ray_mismatch += 1
            reason = ("增量遗漏：交点单元移出失效范围"
                      if rec["ray_id"] not in affected_set
                      else "重算偏差")
            deviations.append({
                "kind": "ray", "ray_id": rec["ray_id"],
                "delta_opd": d_opd, "attribution": reason,
            })

    # ---- 逐像素比对 ----
    both = np.isfinite(inc_mean) & np.isfinite(full_mean)
    pix_diff = np.abs(np.where(both, inc_mean - full_mean, 0.0))
    tol_phase = 2 * np.pi * cfg_new.opd_tol / cfg_new.wavelength
    bad = np.argwhere(pix_diff > tol_phase)
    for j, i in bad[:50]:
        deviations.append({
            "kind": "pixel", "pixel": [int(i), int(j)],
            "delta_phase": float(pix_diff[j, i]),
            "attribution": "受影响光线溅射足迹未完全覆盖",
        })

    return {
        "mode": mode,
        "n_affected_rays": len(affected),
        "n_rays_total": len(rays),
        "ray_mismatches": n_ray_mismatch,
        "pixel_mismatches": int(len(bad)),
        "max_pixel_diff": float(pix_diff.max()) if pix_diff.size else 0.0,
        "deviations": deviations,
        "results": inc_results,
        "sum_map": inc_sum,
        "cnt_map": inc_cnt,
        "mean_map": inc_mean,
        "consistent": n_ray_mismatch == 0 and len(bad) == 0,
    }
