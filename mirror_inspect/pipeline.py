"""检测主流程：生成 -> 校验 -> 追迹 -> 拟合 -> 渲染 -> 持久化 -> 核验。"""
from __future__ import annotations

import json
import os

import numpy as np

from .config import OpticalConfig, validate_config
from .db import ResultDB
from .errors import E_FIT
from .generator import generate_dataset, generate_rays
from .render import (build_phase_map, find_aberration_regions,
                     phase_map_summary, render_preview, write_param_snapshot)
from .surface import HeightField
from .tracer import trace_rays
from .zernike import TERMS, piston_tilt_removed_std, strehl_ratio, zernike_fit


def _pupil_coverage(rays, results, cfg):
    """有效光线覆盖口径比例（64x64 占用格子 / 口径内格子）。"""
    n = 64
    occ = np.zeros((n, n), dtype=bool)
    by_id = {r["ray_id"]: r for r in rays}
    for rec in results:
        if rec["status"] != "OK" or rec["field"] != 0:
            continue
        o = by_id[rec["ray_id"]]["origin"]
        fx = (float(o[0]) / cfg.radius * 0.5 + 0.5) * (n - 1)
        fy = (float(o[1]) / cfg.radius * 0.5 + 0.5) * (n - 1)
        occ[int(round(fy)), int(round(fx))] = True
    g = np.linspace(-1, 1, n)
    gx, gy = np.meshgrid(g, g)
    disk = gx ** 2 + gy ** 2 <= 0.98 ** 2
    return float(occ[disk].mean()) if disk.any() else 0.0


def run_inspection(cfg: OpticalConfig, workdir, db_path, kind="full"):
    """执行一次完整检测。返回报告 dict。"""
    validate_config(cfg)  # 非法参数 -> E_PARA（附带快照）
    os.makedirs(workdir, exist_ok=True)
    db = ResultDB(db_path)
    report = {"mirror_id": cfg.mirror_id, "kind": kind, "errors": []}
    try:
        db.register_mirror(cfg)
        paths = generate_dataset(cfg, workdir)
        grid = np.load(paths["grid"])
        with open(paths["truth"], encoding="utf-8") as fh:
            truth_doc = json.load(fh)
        truth = truth_doc["truth"]
        rays = generate_rays(cfg)

        surface = HeightField(grid, cfg.radius, cfg.focal_length)
        results = trace_rays(surface, rays, cfg)
        n_valid = sum(1 for r in results if r["status"] == "OK")

        run_id = db.start_run(cfg, kind, "RUNNING", len(rays), n_valid)
        db.save_rays(run_id, results)
        report["run_id"] = run_id
        report["n_rays"] = len(rays)
        report["n_valid"] = n_valid
        report["degraded"] = [
            {"ray_id": r["ray_id"], **r["error"]}
            for r in results if r["status"] != "OK"
        ]
        for r in results:
            if r["status"] != "OK":
                db.save_error(run_id, r["error"]["code"],
                              {"ray_id": r["ray_id"],
                               "reason": r["error"]["reason"]})

        # ---- 泽尼克拟合（视场 0 有效光线）----
        by_id = {r["ray_id"]: r for r in rays}
        fit_pts, fit_w = [], []
        for rec in results:
            if rec["status"] == "OK" and rec["field"] == 0:
                o = by_id[rec["ray_id"]]["origin"]
                fit_pts.append((float(o[0]) / (cfg.radius * 0.98),
                                float(o[1]) / (cfg.radius * 0.98)))
                fit_w.append(rec["opd"])
        fit_pts = np.array(fit_pts)
        fit_w = np.array(fit_w)
        n_fit = len(fit_w)
        coverage = _pupil_coverage(rays, results, cfg)
        coeffs, residual, rank = zernike_fit(
            fit_pts[:, 0], fit_pts[:, 1], fit_w, cfg.zernike_terms)
        fit_diag = {"n_valid_rays": n_fit, "aperture_coverage": coverage,
                    "residual_rms": residual, "rank": rank}
        report["fit"] = fit_diag
        if residual > cfg.fit_residual_tol or n_fit < cfg.zernike_terms:
            err = {"code": E_FIT,
                   "reason": "泽尼克拟合残差超限或有效光线不足",
                   **fit_diag}
            report["errors"].append(err)
            db.save_error(run_id, E_FIT, err)

        theory = truth["zernike_theory"]
        theory_coeffs = [t["coeff"] for t in theory]
        names = [TERMS[j][0] for j in range(cfg.zernike_terms)]
        db.save_zernike(run_id, coeffs, theory_coeffs, names)

        # ---- 像质指标 ----
        w0_recs = [rec for rec in results
                   if rec["status"] == "OK" and rec["field"] == 0]
        w0 = np.array([rec["opd"] for rec in w0_recs])
        if w0.size:
            pts0 = np.array([[by_id[rec["ray_id"]]["origin"][0] / cfg.radius,
                              by_id[rec["ray_id"]]["origin"][1] / cfg.radius]
                             for rec in w0_recs])
            sigma = piston_tilt_removed_std(pts0[:, 0], pts0[:, 1], w0)
        else:
            sigma = None
        strehl = strehl_ratio(sigma, cfg.wavelength) if sigma is not None else None
        metrics = {
            "sigma_opd": sigma,
            "strehl": strehl,
            "strehl_theory": truth["strehl_theory"],
            "fit_residual": residual,
            "aperture_coverage": coverage,
        }
        db.save_metrics(run_id, metrics)
        report["metrics"] = metrics

        # ---- 相位图与渲染 ----
        mean_map, sum_map, cnt_map = build_phase_map(rays, results, cfg)
        regions = find_aberration_regions(mean_map)
        render_path = os.path.join(workdir, f"preview_s{cfg.rays_per_field}.png")
        sha = render_preview(render_path, surface, rays, results, cfg,
                             mean_map, regions)
        snap_path = render_path.replace(".png", "_params.json")
        write_param_snapshot(snap_path, cfg,
                             {"render": os.path.basename(render_path),
                              "phase_map": phase_map_summary(mean_map, cnt_map)})
        db.save_render(run_id, render_path, sha,
                       {"params": cfg.snapshot(),
                        "phase_map_summary": phase_map_summary(mean_map, cnt_map)})
        report["render"] = {"path": render_path, "sha256": sha,
                            "aberration_regions": regions}

        # ---- 与解析真值核验 ----
        truth_by_id = {t["ray_id"]: t["opd_truth"] for t in truth["rays"]}
        opd_errs = []
        for rec in results:
            if rec["status"] == "OK":
                e = abs(rec["opd"] - truth_by_id[rec["ray_id"]])
                opd_errs.append((rec["ray_id"], e))
        over = [(rid, e) for rid, e in opd_errs if e > cfg.opd_tol]
        max_opd_err = max((e for _, e in opd_errs), default=None)
        zern_errs = [abs(float(coeffs[j]) - float(theory_coeffs[j]))
                     for j in range(cfg.zernike_terms)]
        n_low = min(11, cfg.zernike_terms)
        zern_over = [
            {"term": j + 1, "name": names[j], "err": zern_errs[j]}
            for j in range(n_low) if zern_errs[j] > cfg.zernike_tol
        ]
        strehl_err = (abs(strehl - truth["strehl_theory"])
                      if strehl is not None else None)
        report["verification"] = {
            "opd_tol": cfg.opd_tol,
            "max_opd_err": max_opd_err,
            "opd_over_tolerance": [
                {"ray_id": rid, "err": e} for rid, e in over],
            "zernike_tol": cfg.zernike_tol,
            "zernike_over_tolerance": zern_over,
            "strehl": strehl,
            "strehl_theory": truth["strehl_theory"],
            "strehl_err": strehl_err,
            "strehl_ok": (strehl_err is not None
                          and strehl_err <= cfg.strehl_tol),
        }

        status = "OK"
        if over or zern_over or not report["verification"]["strehl_ok"]:
            status = "MISMATCH"
        if report["errors"]:
            status = "DEGRADED" if status == "OK" else status
        db.conn.execute("UPDATE runs SET status=? WHERE run_id=?",
                        (status, run_id))
        db.conn.commit()
        report["status"] = status
        report["_cache"] = {"grid": grid, "cfg": cfg, "rays": rays,
                            "results": results, "sum_map": sum_map,
                            "cnt_map": cnt_map, "mean_map": mean_map}
        return report
    finally:
        db.close()
