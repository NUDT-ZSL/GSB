"""全量重建流程编排：生成 -> 配准 -> 堆叠 -> 融合 -> 指标 -> 落盘。"""

from __future__ import annotations

import json
import os

import numpy as np
from PIL import Image

from . import fusion, generator, metrics, registration, stacking
from .transforms import decompose, lr_to_hr_matrix, warp_image

# 验收容限
TOL_TRANS_LR = 0.15      # 配准平移误差容限（LR 像素）
TOL_ROT_DEG = 0.25       # 配准旋转误差容限（度，边缘位移≈0.17 LR px，与平移容限相当）
TOL_PSNR = 26.0          # 重建 PSNR 下限（dB）
TOL_SSIM = 0.85          # 重建 SSIM 下限
TOL_METRIC_PSNR = 0.05   # 指标双实现一致性容限
TOL_METRIC_SSIM = 0.05
IBP_ITERS = 8
IBP_LAM = 0.5
METRIC_MARGIN = 6        # 逐帧指标评估时剔除的边界宽度


def save_png(path, arr):
    a = np.clip(arr, 0.0, 1.0)
    Image.fromarray((a * 255.0 + 0.5).astype(np.uint8)).save(path)


def save_state(path, state: dict):
    np.savez_compressed(path, **state)


def load_state(path):
    z = np.load(path, allow_pickle=False)
    return {k: z[k] for k in z.files}


def register_frames(lr_frames, ref_frame, search_range, rot_range, rot_step):
    return registration.estimate_all(lr_frames, ref_frame, search_range,
                                     rot_range, rot_step)


def reconstruct(lr_frames, regs, psf, scale, hr_size,
                iters=IBP_ITERS, lam=IBP_LAM):
    """由 LR 帧与配准结果执行 堆叠 -> 离群检测 -> 融合。返回全部中间量。"""
    stack = stacking.build_stack(lr_frames, regs, scale, hr_size)
    xs, ys, zs, ws = stack["xs"], stack["ys"], stack["zs"], stack["ws"]
    inbounds = stack["inbounds"]

    # 第一遍初始估计（稠密） -> 离群检测
    X0a, _, _ = fusion.normalized_convolution(
        xs[inbounds], ys[inbounds], zs[inbounds], ws[inbounds], hr_size)
    outlier, res, thr = fusion.detect_outliers(
        xs[inbounds], ys[inbounds], zs[inbounds], X0a)
    valid = np.zeros_like(inbounds)
    inb_idx = np.flatnonzero(inbounds)
    valid[inb_idx[~outlier]] = True
    outlier_full = np.zeros_like(inbounds)
    outlier_full[inb_idx[outlier]] = True

    X0, density, gap = fusion.normalized_convolution(
        xs[valid], ys[valid], zs[valid], ws[valid], hr_size)

    confs = [float(np.clip(regs[i]["ncc"], 1e-3, 1.0))
             for i in range(lr_frames.shape[0])]
    X, back_err, traj = fusion.ibp(X0, lr_frames, stack["M_hr"], confs,
                                   psf, scale, iters=iters, lam=lam)
    conf_map = fusion.confidence_map(density, back_err, lr_frames.shape[0])

    return {
        "stack": stack,
        "valid_samples": valid,
        "outlier_samples": outlier_full,
        "outlier_threshold": thr,
        "X0": X0,
        "density": density,
        "gap_mask": gap,
        "X_raw": X,
        "X": np.clip(X, 0.0, 1.0),
        "traj": np.stack(traj),
        "back_err": back_err,
        "confidence": conf_map,
        "confs": confs,
    }


def registration_report(regs, transforms_true, scale, hr_size):
    """配准参数与真值对比（平移换算到 LR 像素）。"""
    c = (hr_size - 1) / 2.0
    S = lr_to_hr_matrix(scale)
    Sinv = np.linalg.inv(S)
    rows = []
    for i, r in enumerate(regs):
        M_est = S @ r["matrix"] @ Sinv
        ex, ey, eth = decompose(M_est, c, c)
        gx, gy, gth = decompose(transforms_true[i], c, c)
        rows.append({
            "frame": i,
            "est_tx_lr": ex / scale, "est_ty_lr": ey / scale,
            "est_theta": eth,
            "gt_tx_lr": gx / scale, "gt_ty_lr": gy / scale,
            "gt_theta": gth,
            "err_tx_lr": (ex - gx) / scale, "err_ty_lr": (ey - gy) / scale,
            "err_theta": eth - gth,
            "ncc": r["ncc"],
            "residual_mean": r["residual_mean"],
            "residual_max": r["residual_max"],
        })
    return rows


def evaluate(X, hr_reference, per_frame_views, hr_clean):
    """画质指标汇总。"""
    out = {
        "consistency": metrics.metric_consistency(X, hr_reference),
        "psnr": metrics.psnr(X, hr_reference),
        "ssim": metrics.ssim(X, hr_reference),
        "zonal": metrics.zonal_metrics(X, hr_reference),
        "sharpness": metrics.edge_sharpness(X, hr_reference),
        "degradation_zones": metrics.degradation_zones(X, hr_reference),
        "per_frame": [],
    }
    m = METRIC_MARGIN
    for i, (v, clean) in enumerate(zip(per_frame_views, hr_clean)):
        out["per_frame"].append({
            "frame": i,
            "psnr": metrics.psnr(v[m:-m, m:-m], clean[m:-m, m:-m]),
            "ssim": metrics.ssim(v[m:-m, m:-m], clean[m:-m, m:-m]),
        })
    return out


def per_frame_views(X, conf_map, M_hr_list):
    views, conf_views = [], []
    for M in M_hr_list:
        views.append(np.clip(warp_image(X, M, order=3), 0.0, 1.0))
        conf_views.append(np.clip(warp_image(conf_map, M, order=1), 0.0, 1.0))
    return views, conf_views


def run_full(cfg: dict, save_dir: str | None = None) -> dict:
    """全量重建主流程。cfg 见 cli.build_config。"""
    seq = generator.generate_sequence(
        seed=cfg["seed"], num_frames=cfg["num_frames"],
        ref_frame=cfg["ref_frame"], hr_size=cfg["hr_size"],
        scale=cfg["scale"], photons=cfg["photons"],
        search_range=cfg["search_range"], rot_range=cfg["rot_range"],
        rot_step=cfg["rot_step"])
    lr_frames = seq["lr_frames"]
    regs = register_frames(lr_frames, cfg["ref_frame"], cfg["search_range"],
                           cfg["rot_range"], cfg["rot_step"])
    rec = reconstruct(lr_frames, regs, seq["psf"], cfg["scale"],
                      cfg["hr_size"], iters=cfg["ibp_iters"], lam=cfg["ibp_lam"])
    views, conf_views = per_frame_views(rec["X"], rec["confidence"],
                                        rec["stack"]["M_hr"])
    reg_rows = registration_report(regs, seq["transforms_true"],
                                   cfg["scale"], cfg["hr_size"])
    quality = evaluate(rec["X"], seq["hr_reference"], views, seq["hr_clean"])

    result = {
        "cfg": cfg, "seq": seq, "regs": regs, "rec": rec,
        "views": views, "conf_views": conf_views,
        "reg_rows": reg_rows, "quality": quality,
    }
    if save_dir:
        save_outputs(save_dir, result)
    return result


def save_outputs(out_dir, result):
    os.makedirs(out_dir, exist_ok=True)
    cfg, seq, rec = result["cfg"], result["seq"], result["rec"]
    regs = result["regs"]

    lr_dir = os.path.join(out_dir, "lr_frames")
    os.makedirs(lr_dir, exist_ok=True)
    for i, f in enumerate(seq["lr_frames"]):
        save_png(os.path.join(lr_dir, f"frame_{i:02d}.png"), f)
    res_dir = os.path.join(out_dir, "residuals")
    os.makedirs(res_dir, exist_ok=True)
    for i, r in enumerate(regs):
        save_png(os.path.join(res_dir, f"residual_{i:02d}.png"),
                 r["residual"] / max(r["residual"].max(), 1e-9))

    save_png(os.path.join(out_dir, "hr_reference.png"), seq["hr_reference"])
    save_png(os.path.join(out_dir, "recon_full.png"), rec["X"])
    save_png(os.path.join(out_dir, "confidence.png"), rec["confidence"])
    save_png(os.path.join(out_dir, "gap_mask.png"), rec["gap_mask"].astype(float))
    view_dir = os.path.join(out_dir, "hr_frames")
    os.makedirs(view_dir, exist_ok=True)
    for i, v in enumerate(result["views"]):
        save_png(os.path.join(view_dir, f"hr_frame_{i:02d}.png"), v)

    # 增量重建所需状态
    state = {
        "lr_frames": seq["lr_frames"],
        "hr_clean": seq["hr_clean"],
        "hr_reference": seq["hr_reference"],
        "transforms_true": seq["transforms_true"],
        "transforms_abs": seq["transforms_abs"],
        "psf": seq["psf"],
        "reg_matrices": np.stack([r["matrix"] for r in regs]),
        "reg_ncc": np.array([r["ncc"] for r in regs]),
        "stack_xs": rec["stack"]["xs"], "stack_ys": rec["stack"]["ys"],
        "stack_zs": rec["stack"]["zs"], "stack_ws": rec["stack"]["ws"],
        "stack_frame": rec["stack"]["frame"],
        "stack_inbounds": rec["stack"]["inbounds"],
        "valid_samples": rec["valid_samples"],
        "outlier_samples": rec["outlier_samples"],
        "X0": rec["X0"], "traj": rec["traj"], "X_raw": rec["X_raw"],
        "density": rec["density"], "back_err": rec["back_err"],
        "confidence": rec["confidence"], "gap_mask": rec["gap_mask"],
        "cfg_json": np.frombuffer(json.dumps(cfg).encode(), dtype=np.uint8),
    }
    save_state(os.path.join(out_dir, "state_full.npz"), state)

    gt = {
        "seed": seq["seed"], "num_frames": seq["num_frames"],
        "ref_frame": seq["ref_frame"], "hr_size": seq["hr_size"],
        "scale": seq["scale"], "params": seq["params"],
        "transforms_true": [M.tolist() for M in seq["transforms_true"]],
    }
    with open(os.path.join(out_dir, "ground_truth.json"), "w") as f:
        json.dump(gt, f, indent=2)
    with open(os.path.join(out_dir, "metrics.json"), "w") as f:
        json.dump(result["quality"], f, indent=2)


def acceptance_checks(result) -> list[dict]:
    """验收判定：配准误差、画质指标、双实现一致性。"""
    rows = result["reg_rows"]
    q = result["quality"]
    max_dt = max(max(abs(r["err_tx_lr"]), abs(r["err_ty_lr"])) for r in rows)
    max_dth = max(abs(r["err_theta"]) for r in rows)
    checks = [
        {"name": "配准平移误差 (LR px)", "value": max_dt,
         "limit": TOL_TRANS_LR, "pass": max_dt <= TOL_TRANS_LR},
        {"name": "配准旋转误差 (deg)", "value": max_dth,
         "limit": TOL_ROT_DEG, "pass": max_dth <= TOL_ROT_DEG},
        {"name": "重建 PSNR (dB)", "value": q["psnr"],
         "limit": TOL_PSNR, "pass": q["psnr"] >= TOL_PSNR},
        {"name": "重建 SSIM", "value": q["ssim"],
         "limit": TOL_SSIM, "pass": q["ssim"] >= TOL_SSIM},
        {"name": "PSNR 双实现偏差", "value": q["consistency"]["psnr_diff"],
         "limit": TOL_METRIC_PSNR,
         "pass": q["consistency"]["psnr_consistent"]},
        {"name": "SSIM 双实现偏差", "value": q["consistency"]["ssim_diff"],
         "limit": TOL_METRIC_SSIM,
         "pass": q["consistency"]["ssim_consistent"]},
    ]
    return checks
