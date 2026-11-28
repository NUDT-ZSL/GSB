"""
融合内核编排：全量重算、参数变更增量重算、中断续算。

每个指纹（生成配置哈希）拥有独立的 derived/fused 缓存目录，
因此增量重算复用未受影响帧，并可与全量重算逐像素比对。
"""

import os

import numpy as np

from .config import GenConfig
from .fusion import fuse_window, fusion_window
from .generator import generate_dataset
from .metrics import (
    brightness_histograms,
    halo_exposure_markers,
    region_exposure_states,
    region_sharpness,
    tenengrad_sharpness,
)
from .regions import REGION_BASIS, load_frame_assets, region_masks, region_pixel_counts
from .store import (
    dataset_fingerprint,
    ensure_dirs,
    fused_exists,
    load_fusion_cache,
    load_checkpoint,
    load_stage1,
    read_json,
    reset_workdir_outputs,
    save_fusion_cache,
    save_checkpoint,
    save_fused,
    save_stage1,
    stage1_paths,
    stable_config_fingerprint,
    write_json,
    write_ppm,
)
from .verification import verify_frame
from .weight_audit import audit_window
from .weights import exposure_suitability_map, raw_weight_map


def _load_meta(workdir: str, frame: int) -> dict:
    return read_json(os.path.join(
        workdir, "frames", f"frame_{frame:04d}", "meta.json"))


def compute_frame_stage1(workdir: str, cfg: GenConfig, frame: int) -> dict:
    """阶段一：清晰度图、分区掩码、曝光判定与未归一化融合权重。"""
    assets = load_frame_assets(workdir, frame)
    meta = _load_meta(workdir, frame)
    assets["meta"] = meta
    masks = region_masks(assets["region_map"])

    sharpness = tenengrad_sharpness(assets["image"], cfg.sharpness_window)
    sharp_region = region_sharpness(sharpness, masks)
    full_hist, halo_hist, hist_edges = brightness_histograms(
        assets["image"], assets["halo_mask"])
    markers = halo_exposure_markers(
        assets["image"], assets["halo_mask"], cfg)
    exposure_states = region_exposure_states(markers, masks, cfg)
    suitability, pixel_flags = exposure_suitability_map(
        assets["image"], assets["region_map"], cfg)
    weights_raw = raw_weight_map(
        sharpness, suitability, cfg.sharpness_power)

    report = {
        "frame": frame,
        "pose": meta["pose"],
        "exposure_gain": meta["exposure_gain"],
        "focus_sigma": meta["focus_sigma"],
        "region_basis": REGION_BASIS,
        "region_pixel_counts": region_pixel_counts(assets["region_map"]),
        "input_sharpness": sharp_region,
        "luma_histogram": {
            "bins": [float(x) for x in hist_edges],
            "full_counts": [int(x) for x in full_hist],
            "halo_counts": [int(x) for x in halo_hist],
        },
        "exposure_states": exposure_states,
    }
    arrays = {
        "sharpness": sharpness.astype(np.float64),
        "region_map": assets["region_map"].astype(np.uint8),
        "exposure_flags": pixel_flags.astype(np.uint8),
        "halo_markers": markers.astype(np.uint8),
        "suitability": suitability.astype(np.float64),
        "weights_raw": weights_raw.astype(np.float64),
    }
    return {"arrays": arrays, "report": report, "assets": assets}


def prepare_stage1(workdir: str, cfg: GenConfig, frame: int,
                   fingerprint: str, force: bool = False) -> dict:
    """带帧级缓存的阶段一执行。"""
    arr_path, rep_path = stage1_paths(workdir, fingerprint, frame)
    if not force and os.path.exists(arr_path) and os.path.exists(rep_path):
        arrays, report = load_stage1(workdir, fingerprint, frame)
        return {"arrays": dict(arrays), "report": report, "cached": True}
    result = compute_frame_stage1(workdir, cfg, frame)
    save_stage1(workdir, fingerprint, frame,
                result["arrays"], result["report"])
    result["cached"] = False
    return result


def _collect_assets(workdir: str, cfg: GenConfig, frame_ids: list[int]) -> dict:
    cache = {}
    for fid in frame_ids:
        assets = load_frame_assets(workdir, fid)
        assets["meta"] = _load_meta(workdir, fid)
        cache[fid] = assets
    return cache


def run_full(workdir: str, cfg: GenConfig, *,
             reset: bool = False,
             stop_after_stage1: int | None = None,
             emit_ppm: bool = True,
             fingerprint: str | None = None,
             gain_overrides: dict | None = None) -> dict:
    """
    全量流水线。
    stop_after_stage1: 模拟中断——完成指定数量帧的阶段一后停止，
    用于验证中断续算。
    """
    ensure_dirs(workdir)
    if reset:
        reset_workdir_outputs(workdir)
    fingerprint = fingerprint or dataset_fingerprint(cfg, gain_overrides)
    if not os.path.exists(os.path.join(workdir, "frames", "manifest.json")):
        generate_dataset(workdir, cfg, gain_overrides=gain_overrides)

    checkpoint = load_checkpoint(workdir, fingerprint) or {
        "fingerprint": fingerprint,
        "stage1_done": [],
        "fusion_done": [],
    }

    stage1_reports = {}
    for frame in range(cfg.n_frames):
        arr_p, rep_p = stage1_paths(workdir, fingerprint, frame)
        if frame in checkpoint["stage1_done"] and \
                os.path.exists(arr_p) and os.path.exists(rep_p):
            arrays, report = load_stage1(workdir, fingerprint, frame)
            res = {"arrays": dict(arrays), "report": report, "cached": True}
        else:
            res = prepare_stage1(workdir, cfg, frame, fingerprint)
        stage1_reports[frame] = res["report"]
        if frame not in checkpoint["stage1_done"]:
            checkpoint["stage1_done"].append(frame)
            save_checkpoint(workdir, fingerprint, checkpoint)
        if stop_after_stage1 is not None and \
                len(checkpoint["stage1_done"]) >= stop_after_stage1:
            return {
                "status": "interrupted",
                "fingerprint": fingerprint,
                "checkpoint": checkpoint,
            }

    frame_reports = {}
    weight_audits = []
    for out_frame in range(cfg.n_frames):
        if out_frame in checkpoint["fusion_done"] and fused_exists(
                workdir, fingerprint, out_frame):
            cached = load_fusion_cache(workdir, fingerprint, out_frame)
            arrays, report = cached
            frame_reports[out_frame] = report
            continue

        window = fusion_window(cfg, out_frame)
        raw_weights = {}
        for fid in window:
            arr, _ = load_stage1(workdir, fingerprint, fid)
            raw_weights[fid] = arr["weights_raw"]
        assets_cache = _collect_assets(workdir, cfg, window)
        fused_payload = fuse_window(
            workdir, cfg, out_frame, window, raw_weights, assets_cache)

        verification = verify_frame(
            fused_payload["fused"],
            assets_cache[out_frame], cfg)
        audit = audit_window(
            workdir, window,
            fused_payload["normalized_weights"],
            fused_payload["raw_weights_warped"], cfg,
            fused_payload["valid_stack"],
            fused_payload["warped_region_map"])
        weight_audits.append(audit)

        stage1_report = stage1_reports[out_frame]
        frame_report = {
            "frame": out_frame,
            "window": window,
            "stage1": stage1_report,
            "input_sharpness": stage1_report["input_sharpness"],
            "exposure_states": stage1_report["exposure_states"],
            "contribution": fused_payload["contribution"],
            "fallback_pixels": fused_payload["fallback_pixels"],
            "verification": verification,
            "weight_audit_summary": {
                "passed": audit["passed"],
                "mismatch_pixels": audit["mismatch_pixels"],
                "max_abs_diff": audit["max_abs_diff"],
            },
        }
        save_fused(workdir, fingerprint, out_frame,
                   fused_payload["fused"], frame_report)
        if emit_ppm:
            write_ppm(os.path.join(
                workdir, "fused", f"cache_{fingerprint}",
                f"fused_{out_frame:04d}.ppm"),
                fused_payload["fused"])
        # 融合级报告独立缓存，供续算跳过
        save_fusion_cache(
            workdir, fingerprint, out_frame,
            {"fused": fused_payload["fused"],
             "normalized_weights":
                 fused_payload["normalized_weights"].astype(np.float64)},
            frame_report)
        frame_reports[out_frame] = frame_report
        checkpoint["fusion_done"].append(out_frame)
        save_checkpoint(workdir, fingerprint, checkpoint)

    ordered = [frame_reports[i] for i in range(cfg.n_frames)]
    from .trend import build_trend
    trend = build_trend(ordered)
    write_json(os.path.join(workdir, "reports",
                            f"quality_report_{fingerprint}.json"),
               {"fingerprint": fingerprint, "frames": ordered,
                "trend": trend})
    write_json(os.path.join(workdir, "reports",
                            f"weight_audit_{fingerprint}.json"),
               {"fingerprint": fingerprint, "windows": weight_audits})
    return {
        "status": "completed",
        "fingerprint": fingerprint,
        "frame_reports": ordered,
        "trend": trend,
        "weight_audits": weight_audits,
        "checkpoint": checkpoint,
    }


def affected_frames(cfg_old: GenConfig, cfg_new: GenConfig,
                    gain_overrides: dict | None = None) -> list[int]:
    """
    参数变更影响面：
      - 位姿轨迹参数变化 -> 全部帧受影响；
      - 仅曝光参数变化 -> 被覆盖的增益帧及其融合窗口相关帧受影响。
    """
    pose_keys = (
        "seed", "width", "height", "n_frames", "tx_amp", "ty_amp",
        "angle_amp_deg", "ang_vel_amp_deg", "blur_px_per_deg",
        "max_blur_len", "focus_sigma_min", "focus_sigma_max",
        "noise_sigma",
    )
    old_d, new_d = cfg_old.to_dict(), cfg_new.to_dict()
    pose_changed = any(old_d[k] != new_d[k] for k in pose_keys
                       if k in old_d and k in new_d)
    if pose_changed:
        return list(range(cfg_new.n_frames))
    targets = set(gain_overrides.keys()) if gain_overrides else set()
    if not targets:
        return list(range(cfg_new.n_frames))
    affected = set()
    for out_frame in range(cfg_new.n_frames):
        window = fusion_window(cfg_new, out_frame)
        if targets.intersection(window):
            affected.add(out_frame)
    for t in list(targets):
        lo = max(0, t - cfg_new.window_radius)
        hi = min(cfg_new.n_frames - 1, t + cfg_new.window_radius)
        affected.update(range(lo, hi + 1))
    return sorted(affected)


def compare_runs(workdir: str, fp_a: str, fp_b: str,
                 cfg: GenConfig) -> dict:
    """两个指纹的融合结果逐帧逐像素比对。"""
    per_frame, first_div = [], None
    total_div = 0
    for frame in range(cfg.n_frames):
        a = np.load(os.path.join(
            workdir, "fused", f"cache_{fp_a}", f"fused_{frame:04d}.npy"))
        b = np.load(os.path.join(
            workdir, "fused", f"cache_{fp_b}", f"fused_{frame:04d}.npy"))
        div = int(np.count_nonzero(np.abs(a.astype(np.int16) -
                                          b.astype(np.int16))
                                   > cfg.consistency_tol))
        per_frame.append({"frame": frame, "divergent_pixels": div,
                          "total_pixels": int(a.size)})
        total_div += div
        if div and first_div is None:
            first_div = frame
    return {
        "fingerprint_a": fp_a,
        "fingerprint_b": fp_b,
        "tolerance": cfg.consistency_tol,
        "first_divergent_frame": first_div,
        "total_divergent_pixels": total_div,
        "per_frame": per_frame,
        "identical": total_div == 0,
    }


def compare_workdirs(dir_a: str, dir_b: str, fp_a: str, fp_b: str,
                     cfg: GenConfig) -> dict:
    """跨工作目录比对（增量重算目录 vs 全量重算目录）。"""
    per_frame, first_div, total_div = [], None, 0
    for frame in range(cfg.n_frames):
        a = np.load(os.path.join(
            dir_a, "fused", f"cache_{fp_a}", f"fused_{frame:04d}.npy"))
        b = np.load(os.path.join(
            dir_b, "fused", f"cache_{fp_b}", f"fused_{frame:04d}.npy"))
        div = int(np.count_nonzero(np.abs(a.astype(np.int16) -
                                          b.astype(np.int16))
                                   > cfg.consistency_tol))
        per_frame.append({"frame": frame, "divergent_pixels": div,
                          "total_pixels": int(a.size)})
        total_div += div
        if div and first_div is None:
            first_div = frame
    return {
        "incremental_dir": dir_a,
        "full_dir": dir_b,
        "first_divergent_frame": first_div,
        "total_divergent_pixels": total_div,
        "per_frame": per_frame,
        "identical": total_div == 0,
    }


def prepare_dataset(workdir: str, cfg: GenConfig,
                    gain_overrides: dict | None = None) -> str:
    """生成（或复用）样本集，返回配置指纹。"""
    ensure_dirs(workdir)
    generate_dataset(workdir, cfg, gain_overrides=gain_overrides)
    return dataset_fingerprint(cfg, gain_overrides)


def invalidate_frames(workdir: str, fingerprint: str,
                      frames: list[int]) -> None:
    """删除受影响帧的阶段一/融合缓存与融合输出，强制重算。"""
    for frame in frames:
        ddir = os.path.join(
            workdir, "derived", f"cache_{fingerprint}",
            f"frame_{frame:04d}")
        if os.path.isdir(ddir):
            for name in ("stage1_arrays.npz", "stage1_report.json",
                         "fusion_arrays.npz", "fusion_report.json"):
                p = os.path.join(ddir, name)
                if os.path.exists(p):
                    os.remove(p)
        fused_npy = os.path.join(
            workdir, "fused", f"cache_{fingerprint}",
            f"fused_{frame:04d}.npy")
        for p in (fused_npy, fused_npy.replace(".npy", "_summary.json"),
                  fused_npy.replace(".npy", ".ppm")):
            if os.path.exists(p):
                os.remove(p)
    cp = load_checkpoint(workdir, fingerprint)
    if cp:
        cp["stage1_done"] = [f for f in cp["stage1_done"]
                             if f not in frames]
        cp["fusion_done"] = [f for f in cp["fusion_done"]
                             if f not in frames]
        save_checkpoint(workdir, fingerprint, cp)


def run_incremental(workdir: str, cfg: GenConfig,
                    affected: list[int],
                    gain_overrides: dict | None = None) -> dict:
    """仅重算受影响帧及其融合窗口相关的清晰度/权重/融合。"""
    # 与全量重算同一数据集指纹，保证输出目录可直接逐像素比对
    fingerprint = dataset_fingerprint(cfg, gain_overrides)
    base_fingerprint = stable_config_fingerprint(cfg)
    reuse = _reuse_unaffected_cache(workdir, base_fingerprint, fingerprint,
                                    cfg, affected)
    invalidate_frames(workdir, fingerprint, affected)
    result = run_full(workdir, cfg, reset=False,
                      fingerprint=fingerprint,
                      gain_overrides=gain_overrides)
    result["recomputed_frames"] = affected
    result["reused_stage1_frames"] = reuse["reused_stage1_frames"]
    result["reused_fusion_frames"] = reuse["reused_fusion_frames"]
    return result


def _reuse_unaffected_cache(workdir: str, src_fp: str, dst_fp: str,
                            cfg: GenConfig, affected: list[int]) -> None:
    """把未受影响帧的阶段一/融合缓存从基线指纹复制到新指纹目录。"""
    import shutil
    src_derived = os.path.join(workdir, "derived", f"cache_{src_fp}")
    dst_derived = os.path.join(workdir, "derived", f"cache_{dst_fp}")
    src_fused = os.path.join(workdir, "fused", f"cache_{src_fp}")
    dst_fused = os.path.join(workdir, "fused", f"cache_{dst_fp}")
    os.makedirs(dst_derived, exist_ok=True)
    os.makedirs(dst_fused, exist_ok=True)
    affected_set = set(affected)
    reused_stage1, reused_fusion = [], []
    for frame in range(cfg.n_frames):
        if frame in affected_set:
            continue
        name = f"frame_{frame:04d}"
        src_d = os.path.join(src_derived, name)
        if os.path.isdir(src_d):
            dst_d = os.path.join(dst_derived, name)
            os.makedirs(dst_d, exist_ok=True)
            for fn in ("stage1_arrays.npz", "stage1_report.json",
                       "fusion_arrays.npz", "fusion_report.json"):
                p = os.path.join(src_d, fn)
                if os.path.exists(p):
                    shutil.copy2(p, os.path.join(dst_d, fn))
            reused_stage1.append(frame)
        for suffix in (".npy", "_summary.json", ".ppm"):
            p = os.path.join(src_fused, f"fused_{frame:04d}{suffix}")
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(
                    dst_fused, f"fused_{frame:04d}{suffix}"))
        reused_fusion.append(frame)
    # 同步检查点，使续算/复用状态一致
    src_cp = load_checkpoint(workdir, src_fp)
    if src_cp:
        save_checkpoint(workdir, dst_fp, {
            "fingerprint": dst_fp,
            "stage1_done": [f for f in src_cp["stage1_done"]
                            if f not in affected_set],
            "fusion_done": [f for f in src_cp["fusion_done"]
                            if f not in affected_set],
        })
    return {
        "reused_stage1_frames": reused_stage1,
        "reused_fusion_frames": reused_fusion,
    }


def resume_stats(workdir: str, fingerprint: str) -> dict:
    """读取检查点，给出续算起点与已完成帧统计。"""
    cp = load_checkpoint(workdir, fingerprint)
    if not cp:
        return {"resume_from_frame": 0, "stage1_done": [],
                "fusion_done": [], "stage1_completed": 0,
                "fusion_completed": 0}
    stage1 = sorted(cp["stage1_done"])
    fusion = sorted(cp["fusion_done"])
    resume_from = (max(stage1) + 1) if stage1 else 0
    return {
        "resume_from_frame": resume_from,
        "stage1_done": stage1,
        "fusion_done": fusion,
        "stage1_completed": len(stage1),
        "fusion_completed": len(fusion),
    }
