"""把逐帧处理结果聚合为 CSV/JSON 报告与不合格清单。"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, TYPE_CHECKING

from .regions import CORNER_NAMES, REGION_NAMES

if TYPE_CHECKING:
    from .pipeline import FrameResult


def _write_csv(path: Path, fieldnames: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def classify_frame(fr: "FrameResult", ecfg: Dict[str, Any]) -> Dict[str, Any]:
    """根据平场/照度/边缘残差阈值给出帧不合格原因与处置动作。"""
    reasons: List[str] = []
    details: Dict[str, Any] = {}

    if fr.flat.flat_error:
        reasons.append("FLAT_RESIDUAL")
        details["flat_residual_max"] = round(fr.flat.residual_max, 5)

    if fr.illum.status == "E_FIT":
        reasons.append("ILLUM_FIT")
        details["illum_status"] = "E_FIT"
        details["illum_points"] = fr.illum.n_points
        details["illum_needed_coef"] = len(fr.illum.term_labels)
    elif fr.illum.status == "E_FIT_RESIDUAL":
        reasons.append("ILLUM_FIT")
        details["illum_status"] = "E_FIT_RESIDUAL"
        details["illum_fit_rmse_rel"] = round(fr.illum.rmse_rel, 5)

    dark_rms = fr.region_agg.get("dark_corner_rms_final")
    edge_rms_final = fr.frame_edge_stats.get("final", {}).get("rms")
    edge_thr = float(ecfg.get("edge_residual_frame_threshold_px", 2.0))
    dark_thr = float(ecfg.get("dark_region_residual_threshold_px", 2.6))
    worst_region_thr = float(ecfg.get("dark_worst_region_threshold_px", 2.5))
    dark_particle_thr = float(ecfg.get("dark_particle_residual_threshold_px", 5.0))
    drop_min = float(ecfg.get("residual_drop_min", 0.25))
    dark_drop = fr.region_agg.get("dark_corner_drop_ratio")
    worst_region_rms = fr.region_agg.get("dark_corner_rms_max")
    worst_drop = fr.region_agg.get("dark_corner_drop_min")
    worst_particle_rms = fr.region_agg.get("dark_corner_particle_rms_max")
    dark_bad = (
        (dark_rms is not None and dark_rms > dark_thr)
        or (worst_region_rms is not None and worst_region_rms > worst_region_thr)
        or (worst_particle_rms is not None and worst_particle_rms > dark_particle_thr)
    )
    frame_edge_bad = edge_rms_final is not None and edge_rms_final > edge_thr
    if dark_bad or frame_edge_bad:
        reasons.append("DARK_EDGE_RESIDUAL")
        details["edge_rms_final_px"] = round(edge_rms_final, 4) if edge_rms_final is not None else None
        details["dark_corner_rms_final_px"] = round(dark_rms, 4) if dark_rms is not None else None
        details["dark_corner_rms_max_px"] = round(worst_region_rms, 4) if worst_region_rms is not None else None
        details["dark_corner_particle_rms_max_px"] = round(worst_particle_rms, 4) if worst_particle_rms is not None else None
        details["dark_corner_drop_ratio"] = round(dark_drop, 4) if dark_drop is not None else None
        details["dark_corner_drop_min"] = round(worst_drop, 4) if worst_drop is not None else None

    actions: List[str] = []
    if "FLAT_RESIDUAL" in reasons or "DARK_EDGE_RESIDUAL" in reasons:
        actions.append("RESHOOT")
    if "ILLUM_FIT" in reasons:
        actions.append("RECALIBRATE")
    action_text = ";".join(actions)
    recommendation = []
    if "FLAT_RESIDUAL" in reasons:
        recommendation.append("重拍：检查镜头偏心/污染遮挡、曝光与平场采集条件")
    if "DARK_EDGE_RESIDUAL" in reasons:
        recommendation.append("重拍：对暗区补光或调整曝光后重新采集")
    if "ILLUM_FIT" in reasons:
        recommendation.append("重标定：重新布设标定板、补测辐照点并拟合照度曲面")
    return {"reasons": reasons, "actions": actions, "action_text": action_text,
            "recommendation": "；".join(recommendation), "details": details,
            "failed": bool(reasons)}


def diameter_bin_label(diameter: float, bins: List[float]) -> str:
    edges = [0.0] + [float(b) for b in bins] + [float("inf")]
    names = ["S", "M", "L", "XL", "XXL", "XXXL"]
    for i in range(len(edges) - 1):
        if edges[i] <= diameter < edges[i + 1]:
            if i == 0:
                name = names[i] if i < len(names) else f"B{i}"
                return f"{name} d<{bins[0]:g}px"
            if i == len(bins):
                name = names[i] if i < len(names) else f"B{i}"
                return f"{name} d>={bins[-1]:g}px"
            name = names[i] if i < len(names) else f"B{i}"
            return f"{name} [{bins[i-1]:g},{bins[i]:g})px"
    return "?"


def write_all_reports(result: "BatchResult") -> Dict[str, Path]:
    out = result.out_dir / "reports"
    out.mkdir(parents=True, exist_ok=True)
    cfg = result.cfg
    bins = [float(v) for v in cfg.top("diameter_bins_px", [20.0, 32.0, 46.0])]
    paths: Dict[str, Path] = {}

    # 输入错误
    err_rows = [e.to_dict() for e in result.input_errors]
    paths["input_errors_csv"] = out / "input_errors.csv"
    _write_csv(paths["input_errors_csv"],
               ["code", "kind", "frame_id", "frame_no", "point_id", "message"], err_rows)
    paths["input_errors_json"] = out / "input_errors.json"
    _write_json(paths["input_errors_json"], err_rows)

    # 逐帧残差统计
    frame_rows: List[Dict[str, Any]] = []
    particle_rows: List[Dict[str, Any]] = []
    region_rows: List[Dict[str, Any]] = []
    flat_rows: List[Dict[str, Any]] = []
    coef_rows: List[Dict[str, Any]] = []
    failed_rows: List[Dict[str, Any]] = []

    bin_acc: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"n": 0, "bias": [], "abs_bias": [], "rel_bias": []})
    region_acc: Dict[str, Dict[str, List[float]]] = defaultdict(
        lambda: {"raw_rms": [], "final_rms": [], "drop": [],
                 "ratio_raw": [], "ratio_mid": [], "ratio_final": [], "frames": 0,
                 "flag_frames": 0})

    for fr in result.frames:
        fi = fr.frame_input
        cls = classify_frame(fr, cfg.section("edge"))
        fr.classification = cls
        es = fr.frame_edge_stats
        ratios = fr.ratios
        frame_rows.append({
            "frame_id": fi.frame_id,
            "frame_no": fi.frame_no,
            "camera_id": fi.camera_id,
            "n_truth_particles": len(fi.contours.get("particles", [])),
            "n_detected": len(fr.detections),
            "n_matched": sum(1 for m in fr.measures if m.matched),
            "otsu_threshold": fr.otsu_thr,
            "flat_residual_max": round(fr.flat.residual_max, 5),
            "flat_residual_rms": round(fr.flat.residual_rms, 5),
            "flat_error": int(fr.flat.flat_error),
            "gain_cap_max": fr.flat.params.get("gain_cap_max"),
            "capped_pixels": fr.flat.params.get("capped_pixels"),
            "fit_status": fr.illum.status,
            "fit_rmse_rel": round(fr.illum.rmse_rel, 5),
            "fit_points_used": fr.illum.n_used,
            "edge_raw_mean": round(es.get("raw", {}).get("mean", float("nan")), 4),
            "edge_raw_rms": round(es.get("raw", {}).get("rms", float("nan")), 4),
            "edge_final_mean": round(es.get("final", {}).get("mean", float("nan")), 4),
            "edge_final_rms": round(es.get("final", {}).get("rms", float("nan")), 4),
            "edge_final_p95": round(es.get("final", {}).get("p95", float("nan")), 4),
            "corner_ratio_raw_mean": round(ratios["raw"].get("corner_mean", float("nan")), 4),
            "corner_ratio_mid_mean": round(ratios["mid"].get("corner_mean", float("nan")), 4),
            "corner_ratio_final_mean": round(ratios["final"].get("corner_mean", float("nan")), 4),
            "dark_corner_rms_final": round(fr.region_agg.get("dark_corner_rms_final", float("nan")), 4),
            "dark_corner_drop_ratio": round(fr.region_agg.get("dark_corner_drop_ratio", float("nan")), 4),
            "failed": int(cls["failed"]),
            "reasons": ";".join(cls["reasons"]),
            "actions": cls["action_text"],
            "recommendation": cls["recommendation"],
        })
        if cls["failed"]:
            failed_rows.append({
                "frame_id": fi.frame_id, "frame_no": fi.frame_no, "camera_id": fi.camera_id,
                "reasons": ";".join(cls["reasons"]), "actions": cls["action_text"],
                "flat_residual_max": fr.flat.residual_max,
                "fit_status": fr.illum.status,
                "fit_rmse_rel": fr.illum.rmse_rel,
                "edge_final_rms": es.get("final", {}).get("rms"),
                "dark_corner_rms_final": fr.region_agg.get("dark_corner_rms_final"),
                "recommendation": cls["recommendation"],
            })

        flat_row = {"frame_id": fi.frame_id, "frame_no": fi.frame_no, "camera_id": fi.camera_id}
        flat_row.update(fr.flat.params)
        flat_rows.append(flat_row)

        for term, coef in zip(fr.illum.term_labels, fr.illum.coefs):
            coef_rows.append({"frame_id": fi.frame_id, "frame_no": fi.frame_no,
                              "term": term, "coefficient": round(coef, 8),
                              "degree_x": fr.illum.degree_x, "degree_y": fr.illum.degree_y,
                              "fit_rmse_rel": round(fr.illum.rmse_rel, 6)})

        for m in fr.measures:
            row = {
                "frame_id": fi.frame_id, "frame_no": fi.frame_no, "camera_id": fi.camera_id,
                "particle_id": m.particle_id, "region": m.region,
                "centroid_x": round(m.centroid[0], 2), "centroid_y": round(m.centroid[1], 2),
                "diameter_truth_px": m.d_truth,
                "diameter_detected_px": m.d_detected if m.d_detected is not None else "",
                "diameter_bias_px": m.d_bias if m.d_bias is not None else "",
                "diameter_rel_bias": m.d_rel_bias if m.d_rel_bias is not None else "",
                "matched": int(m.matched),
                "edge_raw_mean": round(m.raw_stats["mean"], 4),
                "edge_raw_rms": round(m.raw_stats["rms"], 4),
                "edge_mid_rms": round(m.mid_stats["rms"], 4),
                "edge_final_mean": round(m.final_stats["mean"], 4),
                "edge_final_rms": round(m.final_stats["rms"], 4),
                "edge_final_p95": round(m.final_stats["p95"], 4),
            }
            particle_rows.append(row)
            if m.matched and m.d_rel_bias is not None:
                label = diameter_bin_label(m.d_truth, bins)
                acc = bin_acc[label]
                acc["n"] += 1
                acc["bias"].append(m.d_bias)
                acc["abs_bias"].append(abs(m.d_bias))
                acc["rel_bias"].append(abs(m.d_rel_bias))

        for rrow in fr.region_rows:
            region_rows.append(rrow)
            name = rrow["region"]
            acc = region_acc[name]
            if rrow["n_particles"] > 0:
                acc["raw_rms"].append(rrow["res_raw_rms"])
                acc["final_rms"].append(rrow["res_final_rms"])
                if rrow["drop_ratio"] is not None:
                    acc["drop"].append(rrow["drop_ratio"])
            if name in CORNER_NAMES:
                acc["ratio_raw"].append(rrow["ratio_raw"])
                acc["ratio_mid"].append(rrow["ratio_mid"])
                acc["ratio_final"].append(rrow["ratio_final"])
            acc["frames"] += 1
            if rrow["flagged"]:
                acc["flag_frames"] += 1

    paths["frame_residual_csv"] = out / "frame_residual_stats.csv"
    _write_csv(paths["frame_residual_csv"],
               list(frame_rows[0].keys()) if frame_rows else [], frame_rows)
    paths["per_particle_csv"] = out / "per_particle.csv"
    _write_csv(paths["per_particle_csv"],
               list(particle_rows[0].keys()) if particle_rows else [], particle_rows)
    paths["region_stats_csv"] = out / "region_stats.csv"
    _write_csv(paths["region_stats_csv"],
               list(region_rows[0].keys()) if region_rows else [], region_rows)
    paths["flat_params_csv"] = out / "flat_params.csv"
    _write_csv(paths["flat_params_csv"],
               list(flat_rows[0].keys()) if flat_rows else [], flat_rows)
    paths["fit_coefficients_csv"] = out / "fit_coefficients.csv"
    _write_csv(paths["fit_coefficients_csv"],
               ["frame_id", "frame_no", "term", "coefficient", "degree_x", "degree_y", "fit_rmse_rel"],
               coef_rows)
    paths["failed_frames_csv"] = out / "failed_frames.csv"
    _write_csv(paths["failed_frames_csv"],
               ["frame_id", "frame_no", "camera_id", "reasons", "actions", "flat_residual_max",
                "fit_status", "fit_rmse_rel", "edge_final_rms", "dark_corner_rms_final",
                "recommendation"], failed_rows)

    # 尺寸分档直径偏差
    bin_rows = []
    for label in sorted(bin_acc.keys()):
        acc = bin_acc[label]
        bin_rows.append({
            "size_bin": label,
            "n_particles": acc["n"],
            "mean_diameter_bias_px": round(sum(acc["bias"]) / acc["n"], 3),
            "mean_abs_bias_px": round(sum(acc["abs_bias"]) / acc["n"], 3),
            "mean_abs_rel_bias": round(sum(acc["rel_bias"]) / acc["n"], 4),
            "median_abs_rel_bias": round(sorted(acc["rel_bias"])[acc["n"] // 2], 4),
        })
    paths["diameter_bias_csv"] = out / "diameter_bias_by_size.csv"
    _write_csv(paths["diameter_bias_csv"],
               ["size_bin", "n_particles", "mean_diameter_bias_px", "mean_abs_bias_px",
                "mean_abs_rel_bias", "median_abs_rel_bias"], bin_rows)

    # 分区汇总报告
    tol = float(cfg.section("edge").get("brightness_ratio_tol", 0.10))
    drop_min = float(cfg.section("edge").get("residual_drop_min", 0.25))
    dark_thr = float(cfg.section("edge").get("dark_region_residual_threshold_px", 2.6))
    region_report: Dict[str, Any] = {}
    for name in REGION_NAMES:
        acc = region_acc[name]
        raw_vals = [v for v in acc["raw_rms"] if v == v]
        fin_vals = [v for v in acc["final_rms"] if v == v]
        drop_vals = [v for v in acc["drop"] if v == v]
        ratio_fin = [v for v in acc["ratio_final"] if v == v]
        ratio_mid = [v for v in acc["ratio_mid"] if v == v]
        agg_raw = sum(raw_vals) / len(raw_vals) if raw_vals else None
        agg_fin = sum(fin_vals) / len(fin_vals) if fin_vals else None
        agg_drop = (agg_raw - agg_fin) / agg_raw if agg_raw and agg_raw > 1e-9 and agg_fin is not None else None
        med_ratio_fin = sorted(ratio_fin)[len(ratio_fin) // 2] if ratio_fin else None
        med_ratio_mid = sorted(ratio_mid)[len(ratio_mid) // 2] if ratio_mid else None
        flags = []
        if name in CORNER_NAMES:
            if agg_drop is not None and agg_drop < drop_min:
                flags.append("residual_drop_insufficient")
            if agg_fin is not None and agg_fin > dark_thr:
                flags.append("residual_absolute_high")
            if med_ratio_fin is not None and abs(med_ratio_fin - 1.0) > tol:
                flags.append("brightness_ratio_far_from_1")
        region_report[name] = {
            "region": name,
            "frame_region_records": acc["frames"],
            "flagged_frame_records": acc["flag_frames"],
            "mean_edge_rms_before_px": round(agg_raw, 4) if agg_raw is not None else None,
            "mean_edge_rms_after_px": round(agg_fin, 4) if agg_fin is not None else None,
            "residual_drop_ratio": round(agg_drop, 4) if agg_drop is not None else None,
            "median_ratio_after_flat_mid": round(med_ratio_mid, 4) if med_ratio_mid is not None else None,
            "median_ratio_after_final": round(med_ratio_fin, 4) if med_ratio_fin is not None else None,
            "flags": flags,
        }
    paths["region_report_json"] = out / "region_report.json"
    _write_json(paths["region_report_json"], region_report)
    _write_csv(out / "region_report.csv",
               ["region", "frame_region_records", "flagged_frame_records",
                "mean_edge_rms_before_px", "mean_edge_rms_after_px", "residual_drop_ratio",
                "median_ratio_after_flat_mid", "median_ratio_after_final", "flags"],
               [dict(r, flags=";".join(r["flags"])) for r in region_report.values()])

    # 不合格清单（重拍 / 重标定分组）
    reshoot = [r for r in failed_rows if "RESHOOT" in r["actions"].split(";")]
    recalib = [r for r in failed_rows if "RECALIBRATE" in r["actions"].split(";")]
    recheck = {
        "thresholds": {
            "flat_residual_max": cfg.section("flat").get("flat_residual_threshold"),
            "illum_fit_rmse_rel": cfg.section("illum").get("fit_residual_threshold_rel"),
            "edge_residual_frame_px": cfg.section("edge").get("edge_residual_frame_threshold_px"),
            "dark_region_residual_px": cfg.section("edge").get("dark_region_residual_threshold_px"),
            "brightness_ratio_tol": tol,
        },
        "total_frames_processed": len(result.frames),
        "total_input_errors": len(result.input_errors),
        "failed_frame_count": len(failed_rows),
        "reshoot_count": len(reshoot),
        "recalibrate_count": len(recalib),
        "reshoot_frames": reshoot,
        "recalibrate_frames": recalib,
        "all_failed_frames": failed_rows,
    }
    paths["recheck_list_json"] = out / "recheck_list.json"
    _write_json(paths["recheck_list_json"], recheck)
    paths["action_list_csv"] = out / "action_list.csv"
    _write_csv(paths["action_list_csv"],
               ["frame_id", "frame_no", "camera_id", "action", "reasons", "recommendation"],
               [{"frame_id": r["frame_id"], "frame_no": r["frame_no"], "camera_id": r["camera_id"],
                 "action": action, "reasons": r["reasons"], "recommendation": r["recommendation"]}
                for r in failed_rows for action in r["actions"].split(";")])

    summary = {
        "dataset": str(result.data_dir),
        "config": str(cfg.base_dir / "config" / "default.json") if cfg.base_dir else "",
        "seed": cfg.top("seed"),
        "frames_total_manifest": result.n_manifest,
        "frames_processed": len(result.frames),
        "input_errors": len(result.input_errors),
        "failed_frames": len(failed_rows),
        "reshoot_frames": len(reshoot),
        "recalibrate_frames": len(recalib),
        "region_report": region_report,
        "diameter_bias_bins": bin_rows,
        "report_files": {k: str(v) for k, v in paths.items()},
    }
    paths["run_summary_json"] = out / "run_summary.json"
    _write_json(paths["run_summary_json"], summary)
    result.summary = summary
    result.report_paths = paths
    return paths
