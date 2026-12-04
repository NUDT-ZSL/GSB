"""验收指标核对：三条验收标准 + 故障路径覆盖 + 事件一致性。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from .config import Config
from .events import run_event_recompute
from .regions import CORNER_NAMES


def _read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _check(name: str, passed: bool, detail: Dict[str, Any], required: bool = True) -> Dict[str, Any]:
    return {"name": name, "passed": bool(passed), "required": required, "detail": detail}


def evaluate_acceptance(cfg: Config, run_event: bool = True) -> Dict[str, Any]:
    sample_out = cfg.resolve_path("sample_out")
    sample_data = cfg.resolve_path("sample_data")
    acc_cfg = cfg.section("acceptance")
    checks: List[Dict[str, Any]] = []

    region_rows = _read_csv(sample_out / "reports" / "region_stats.csv")
    corner_rows = [r for r in region_rows if r["region"] in CORNER_NAMES and r["ratio_mid"] not in ("", None)]
    mid_devs = [abs(float(r["ratio_mid"]) - 1.0) for r in corner_rows]
    final_devs = [abs(float(r["ratio_final"]) - 1.0) for r in corner_rows if r["ratio_final"] not in ("", None)]
    mid_ratios = [float(r["ratio_mid"]) for r in corner_rows]
    final_ratios = [float(r["ratio_final"]) for r in corner_rows if r["ratio_final"] not in ("", None)]
    gate_mid = float(acc_cfg["flat_ratio_max_dev"])
    gate_final = float(acc_cfg["final_ratio_max_dev"])
    checks.append(_check(
        "flat_field_corner_center_ratio_near_1",
        bool(mid_devs and max(mid_devs) <= gate_mid and max(final_devs) <= gate_final),
        {"n_corner_frame_regions": len(corner_rows),
         "max_abs_dev_after_flat_mid": round(max(mid_devs), 4) if mid_devs else None,
         "mean_corner_ratio_after_flat_mid": round(float(np.mean(mid_ratios)), 4) if mid_ratios else None,
         "max_abs_dev_after_final": round(max(final_devs), 4) if final_devs else None,
         "mean_corner_ratio_after_final": round(float(np.mean(final_ratios)), 4) if final_ratios else None,
         "gate_mid_max_dev": gate_mid, "gate_final_max_dev": gate_final}))

    # 估计增益场 vs 暗角真值
    gain_errors: List[float] = []
    gain_max_rel: List[float] = []
    metrics_dir = sample_out / "metrics"
    if metrics_dir.exists():
        for metrics_path in sorted(metrics_dir.glob("frame_*.json")):
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            camera_id = metrics["camera_id"]
            fid = metrics["frame_id"]
            truth_path = sample_data / "truth" / f"vignette_{camera_id}.npz"
            est_path = sample_out / "gain_npy" / f"{fid}_gain.npy"
            if not truth_path.exists() or not est_path.exists():
                continue
            with np.load(truth_path) as npz:
                truth_gain = np.asarray(npz["gain_radial"], dtype=np.float64)
            est_gain = np.load(est_path).astype(np.float64)
            if est_gain.shape != truth_gain.shape:
                continue
            denom = float(np.mean(truth_gain))
            rel_rmse = float(np.sqrt(np.mean((est_gain - truth_gain) ** 2)) / denom)
            rel_max = float(np.max(np.abs(est_gain - truth_gain)) / denom)
            gain_errors.append(rel_rmse)
            gain_max_rel.append(rel_max)
    gate_gain = float(acc_cfg["gain_rmse_rel_max"])
    checks.append(_check(
        "estimated_radial_gain_vs_truth",
        bool(gain_errors and float(np.median(gain_errors)) <= gate_gain),
        {"frames_compared": len(gain_errors),
         "median_rel_rmse": round(float(np.median(gain_errors)), 5) if gain_errors else None,
         "max_rel_rmse": round(float(np.max(gain_errors)), 5) if gain_errors else None,
         "median_max_rel_deviation": round(float(np.median(gain_max_rel)), 5) if gain_max_rel else None,
         "gate_median_rel_rmse": gate_gain}))

    # 暗区边缘残差显著下降、亮区不恶化
    particles = _read_csv(sample_out / "reports" / "per_particle.csv")
    dark, bright = [], []
    for row in particles:
        if row["edge_raw_rms"] == "" or row["edge_final_rms"] == "":
            continue
        item = (float(row["edge_raw_rms"]), float(row["edge_final_rms"]))
        if row["region"] in CORNER_NAMES:
            dark.append(item)
        elif row["region"] == "C":
            bright.append(item)
    dark_raw = float(np.mean([a for a, _ in dark])) if dark else None
    dark_fin = float(np.mean([b for _, b in dark])) if dark else None
    dark_drop = (dark_raw - dark_fin) / dark_raw if dark_raw and dark_raw > 1e-9 and dark_fin is not None else None
    bright_raw = float(np.mean([a for a, _ in bright])) if bright else None
    bright_fin = float(np.mean([b for _, b in bright])) if bright else None
    bright_growth = (bright_fin - bright_raw) / bright_raw if bright_raw and bright_raw > 1e-9 and bright_fin is not None else None
    gate_drop = float(acc_cfg["dark_residual_drop_min"])
    gate_growth = float(acc_cfg["bright_residual_growth_max"])
    gate_abs = float(acc_cfg["bright_residual_abs_max_px"])
    edge_ok = bool(dark and dark_drop is not None and dark_drop >= gate_drop
                   and bright and bright_fin is not None
                   and bright_growth is not None and bright_growth <= gate_growth
                   and bright_fin <= gate_abs)
    checks.append(_check(
        "dark_region_edge_residual_drop_and_bright_no_worsen",
        edge_ok,
        {"dark_particles": len(dark), "center_particles": len(bright),
         "dark_mean_rms_before_px": round(dark_raw, 4) if dark_raw is not None else None,
         "dark_mean_rms_after_px": round(dark_fin, 4) if dark_fin is not None else None,
         "dark_drop_ratio": round(dark_drop, 4) if dark_drop is not None else None,
         "gate_dark_drop_min": gate_drop,
         "center_mean_rms_before_px": round(bright_raw, 4) if bright_raw is not None else None,
         "center_mean_rms_after_px": round(bright_fin, 4) if bright_fin is not None else None,
         "center_growth_ratio": round(bright_growth, 4) if bright_growth is not None else None,
         "gate_center_growth_max": gate_growth, "gate_center_abs_max_px": gate_abs}))

    # 事件局部/全量逐像素一致
    event_out = cfg.resolve_path("event_out")
    diff_path = event_out / "recompute_diff.json"
    event_report = None
    if not diff_path.exists() and run_event:
        event_report = run_event_recompute(cfg, cfg.resolve_path("event_file"), event_out)
    elif diff_path.exists():
        event_report = json.loads(diff_path.read_text(encoding="utf-8"))
    if event_report is not None:
        checks.append(_check(
            "event_local_vs_full_pixel_identical",
            bool(event_report.get("all_local_full_pixel_identical")),
            {"event_id": event_report.get("event_id"),
             "target_camera": event_report.get("target_camera"),
             "compared_frames": event_report.get("compared_frames"),
             "max_abs_diff_overall": event_report.get("max_abs_diff_overall"),
             "total_diff_pixels": event_report.get("total_diff_pixels")}))
    else:
        checks.append(_check("event_local_vs_full_pixel_identical", False,
                             {"reason": "未找到事件比对结果且未运行事件重算"}, required=True))

    # 故障数据集路径覆盖（若已运行 faulty 批处理）
    faulty_out = cfg.resolve_path("faulty_out")
    err_path = faulty_out / "reports" / "input_errors.json"
    failed_path = faulty_out / "reports" / "failed_frames.csv"
    if err_path.exists():
        errors = json.loads(err_path.read_text(encoding="utf-8"))
        kinds = {e["kind"] for e in errors}
        failed_rows = _read_csv(failed_path)
        sample_failed = _read_csv(sample_out / "reports" / "failed_frames.csv")
        reason_blob = " ".join(
            [r.get("reasons", "") for r in failed_rows]
            + [r.get("reasons", "") for r in sample_failed])
        coverage = {
            "input_error_kinds": sorted(kinds),
            "has_missing_image": "missing_image" in kinds,
            "has_size_mismatch": "size_mismatch" in kinds,
            "has_frame_no_gap": "frame_no_gap" in kinds,
            "has_point_out_of_range": "point_out_of_range" in kinds,
            "has_E_FIT_frame": any(r.get("fit_status") == "E_FIT" for r in failed_rows),
            "has_FLAT_RESIDUAL": "FLAT_RESIDUAL" in reason_blob,
            "has_ILLUM_FIT": "ILLUM_FIT" in reason_blob,
            "has_DARK_EDGE_RESIDUAL": "DARK_EDGE_RESIDUAL" in reason_blob,
        }
        coverage["passed"] = all(v for k, v in coverage.items() if k.startswith("has_")) and \
            coverage["has_missing_image"] and coverage["has_size_mismatch"] and \
            coverage["has_frame_no_gap"] and coverage["has_point_out_of_range"]
        checks.append(_check("faulty_dataset_error_path_coverage", coverage["passed"], coverage))
    else:
        checks.append(_check("faulty_dataset_error_path_coverage", False,
                             {"reason": "未找到 faulty 批处理结果（运行 batch --dataset faulty）"},
                             required=False))

    required_pass = all(c["passed"] for c in checks if c["required"])
    report = {"acceptance_passed": required_pass, "checks": checks}
    out_path = sample_out / "reports" / "acceptance_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
