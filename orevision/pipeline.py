"""端到端批处理编排：输入校验 → 两级校正 → 边缘/直径 → 分区统计 → 报告。"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .config import Config
from .correction import apply_flat_field, fit_and_compensate_illumination
from .edges import (Detection, evaluate_frame_edges, match_particles, segment_particles)
from .imaging import save_color_map, save_gray, save_overlay, to_uint8
from .io_data import FrameInput, InputError, emit_stderr, load_camera_table, validate_and_load
from .regions import assign_region, corner_center_ratios, region_boxes
from .report import write_all_reports


@dataclass
class FrameResult:
    frame_input: FrameInput
    flat: Any
    illum: Any
    measures: List[Any]
    frame_edge_stats: Dict[str, Dict[str, float]]
    detections: List[Detection]
    seg_mask: np.ndarray
    otsu_thr: int
    ratios: Dict[str, Dict[str, float]]
    region_rows: List[Dict[str, Any]]
    region_agg: Dict[str, float]
    arrays: Dict[str, np.ndarray] = field(default_factory=dict)
    classification: Dict[str, Any] = field(default_factory=dict)

    @property
    def frame_id(self) -> str:
        return self.frame_input.frame_id


@dataclass
class BatchResult:
    data_dir: Path
    out_dir: Path
    cfg: Config
    frames: List[FrameResult]
    input_errors: List[InputError]
    n_manifest: int
    report_paths: Dict[str, Path] = field(default_factory=dict)
    summary: Dict[str, Any] = field(default_factory=dict)


def _print_stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _build_region_rows(fr: FrameResult, cfg: Config) -> List[Dict[str, Any]]:
    width, height = fr.frame_input.width, fr.frame_input.height
    rcfg = cfg.section("regions")
    boxes = region_boxes(width, height, rcfg)
    rows: List[Dict[str, Any]] = []
    for name in ("TL", "TR", "BL", "BR", "C"):
        members = [m for m in fr.measures if m.region == name]
        raw_rms = np.array([m.raw_stats["rms"] for m in members if m.raw_stats])
        fin_rms = np.array([m.final_stats["rms"] for m in members if m.final_stats])
        raw_mean = float(np.mean(raw_rms)) if raw_rms.size else None
        fin_mean = float(np.mean(fin_rms)) if fin_rms.size else None
        drop = ((raw_mean - fin_mean) / raw_mean) if raw_mean and raw_mean > 1e-9 and fin_mean is not None else None
        ratio_raw = fr.ratios["raw"].get(name)
        ratio_mid = fr.ratios["mid"].get(name)
        ratio_fin = fr.ratios["final"].get(name)
        flags: List[str] = []
        ecfg = cfg.section("edge")
        if name in ("TL", "TR", "BL", "BR") and members:
            if drop is not None and drop < float(ecfg.get("residual_drop_min", 0.25)):
                flags.append("residual_drop_insufficient")
            if fin_mean is not None and fin_mean > float(ecfg.get("dark_region_residual_threshold_px", 2.6)):
                flags.append("residual_absolute_high")
            if ratio_fin is not None and abs(ratio_fin - 1.0) > float(ecfg.get("brightness_ratio_tol", 0.10)):
                flags.append("brightness_ratio_far_from_1")
        rows.append({
            "frame_id": fr.frame_id,
            "frame_no": fr.frame_input.frame_no,
            "camera_id": fr.frame_input.camera_id,
            "region": name,
            "n_particles": len(members),
            "res_raw_mean": round(raw_mean, 4) if raw_mean is not None else "",
            "res_raw_rms": round(raw_mean, 4) if raw_mean is not None else "",
            "res_final_mean": round(fin_mean, 4) if fin_mean is not None else "",
            "res_final_rms": round(fin_mean, 4) if fin_mean is not None else "",
            "drop_ratio": round(drop, 4) if drop is not None else "",
            "ratio_raw": round(ratio_raw, 4) if ratio_raw is not None else "",
            "ratio_mid": round(ratio_mid, 4) if ratio_mid is not None else "",
            "ratio_final": round(ratio_fin, 4) if ratio_fin is not None else "",
            "flagged": int(bool(flags)),
            "flags": ";".join(flags),
        })
    return rows


def _region_aggregates(rows: List[Dict[str, Any]], measures: List[Any]) -> Dict[str, float]:
    corner_rows = [r for r in rows if r["region"] in ("TL", "TR", "BL", "BR") and r["n_particles"] > 0]
    if not corner_rows:
        return {"dark_corner_rms_final": float("nan"), "dark_corner_rms_raw": float("nan"),
                "dark_corner_drop_ratio": float("nan"),
                "dark_corner_rms_max": float("nan"), "dark_corner_drop_min": float("nan"),
                "dark_corner_particle_rms_max": float("nan")}
    raw_vals = [float(r["res_raw_rms"]) for r in corner_rows if r["res_raw_rms"] != ""]
    fin_vals = [float(r["res_final_rms"]) for r in corner_rows if r["res_final_rms"] != ""]
    drop_vals = [float(r["drop_ratio"]) for r in corner_rows if r["drop_ratio"] != ""]
    raw = float(np.mean(raw_vals)) if raw_vals else float("nan")
    fin = float(np.mean(fin_vals)) if fin_vals else float("nan")
    drop = (raw - fin) / raw if raw == raw and raw > 1e-9 else float("nan")
    corner_particle_rms = [m.final_stats["rms"] for m in measures
                           if m.region in ("TL", "TR", "BL", "BR") and m.final_stats]
    worst_particle = float(np.max(corner_particle_rms)) if corner_particle_rms else float("nan")
    return {"dark_corner_rms_final": fin, "dark_corner_rms_raw": raw,
            "dark_corner_drop_ratio": drop,
            "dark_corner_rms_max": float(np.max(fin_vals)) if fin_vals else float("nan"),
            "dark_corner_drop_min": float(np.min(drop_vals)) if drop_vals else float("nan"),
            "dark_corner_particle_rms_max": worst_particle}


def process_frame(fi: FrameInput, camera_record: Dict[str, Any], cfg: Config,
                 keep_arrays: bool = False) -> FrameResult:
    raw_u8 = fi.image
    flat = apply_flat_field(raw_u8, camera_record, cfg)
    mid_u8 = to_uint8(flat.mid)

    if flat.flat_error:
        _print_stderr(
            f"E_FLAT frame={fi.frame_id} frame_no={fi.frame_no} camera={fi.camera_id} "
            f"residual_max={flat.residual_max:.4f} threshold={flat.params['flat_residual_threshold']} "
            f"residual_rms={flat.residual_rms:.4f}")

    illum = fit_and_compensate_illumination(flat.mid, fi.points, cfg)
    if illum.status == "E_FIT":
        _print_stderr(
            f"E_FIT frame={fi.frame_id} frame_no={fi.frame_no} camera={fi.camera_id} "
            f"points={illum.n_points} needed_coefficients={len(illum.term_labels)} "
            f"degree_x={illum.degree_x} degree_y={illum.degree_y}")
    elif illum.status == "E_FIT_RESIDUAL":
        _print_stderr(
            f"E_FIT_RESIDUAL frame={fi.frame_id} frame_no={fi.frame_no} camera={fi.camera_id} "
            f"fit_rmse_rel={illum.rmse_rel:.4f} threshold={cfg.section('illum').get('fit_residual_threshold_rel')}")

    final_u8 = to_uint8(illum.final)
    ecfg = cfg.section("edge")
    detections, seg_mask, otsu_thr = segment_particles(illum.final, ecfg)
    matches = match_particles(fi.contours.get("particles", []), detections)
    measures, edge_stats = evaluate_frame_edges(
        raw_u8, mid_u8, final_u8, fi.contours, ecfg, detections, matches)

    for measure in measures:
        measure.region = assign_region(measure.centroid[0], measure.centroid[1],
                                        fi.width, fi.height, cfg.section("regions"))

    rcfg = cfg.section("regions")
    ratios = {
        "raw": corner_center_ratios(raw_u8, fi.width, fi.height, rcfg, seg_mask),
        "mid": corner_center_ratios(mid_u8, fi.width, fi.height, rcfg, seg_mask),
        "final": corner_center_ratios(final_u8, fi.width, fi.height, rcfg, seg_mask),
    }

    fr = FrameResult(frame_input=fi, flat=flat, illum=illum, measures=measures,
                     frame_edge_stats=edge_stats, detections=detections, seg_mask=seg_mask,
                     otsu_thr=otsu_thr, ratios=ratios, region_rows=[], region_agg={})
    fr.region_rows = _build_region_rows(fr, cfg)
    fr.region_agg = _region_aggregates(fr.region_rows, fr.measures)

    if keep_arrays:
        fr.arrays = {
            "raw": raw_u8.astype(np.float32),
            "mid": flat.mid.astype(np.float32),
            "final": illum.final.astype(np.float32),
            "gain": flat.gain.astype(np.float32),
            "illum_norm": illum.illum_norm.astype(np.float32),
        }
    return fr


def write_frame_artifacts(fr: FrameResult, out_dir: Path, cfg: Config) -> None:
    fi = fr.frame_input
    fid = fi.frame_id
    save_gray(out_dir / "mid" / f"{fid}_mid.png", fr.flat.mid)
    save_gray(out_dir / "final" / f"{fid}_final.png", fr.illum.final)
    gain_vmin = 1.0
    gain_vmax = max(float(fr.flat.params["gain_cap_max"]), float(np.max(fr.flat.gain)))
    save_color_map(out_dir / "gain" / f"{fid}_gain.png", fr.flat.gain,
                   vmin=gain_vmin, vmax=gain_vmax,
                   title=f"{fid} radial gain (peak {fr.flat.params['gain_peak_estimated']:.3f}, cap {gain_vmax:.3f})")
    npy_dir = out_dir / "gain_npy"
    npy_dir.mkdir(parents=True, exist_ok=True)
    np.save(npy_dir / f"{fid}_gain.npy", fr.flat.gain.astype(np.float32))

    boxes = region_boxes(fi.width, fi.height, cfg.section("regions"))
    truth_contours = [p["contour"] for p in fi.contours.get("particles", [])]
    detected_contours = [d.contour for d in fr.detections]
    save_overlay(out_dir / "overlay" / f"{fid}_overlay.png", fr.illum.final,
                 truth_contours, region_boxes=boxes, detected_contours=detected_contours)

    import json
    metrics = {
        "frame_id": fid,
        "frame_no": fi.frame_no,
        "camera_id": fi.camera_id,
        "width": fi.width,
        "height": fi.height,
        "flat": fr.flat.params,
        "illumination": {
            "status": fr.illum.status,
            "degree_x": fr.illum.degree_x,
            "degree_y": fr.illum.degree_y,
            "term_labels": fr.illum.term_labels,
            "coefficients": fr.illum.coefs,
            "n_points": fr.illum.n_points,
            "n_used": fr.illum.n_used,
            "rmse_rel": fr.illum.rmse_rel,
            "rejected_ids": fr.illum.rejected_ids,
            "point_fit": fr.illum.point_fit,
        },
        "edge_frame_stats": fr.frame_edge_stats,
        "otsu_threshold": fr.otsu_thr,
        "n_detections": len(fr.detections),
        "ratios": {stage: {k: round(v, 4) for k, v in mapping.items()}
                   for stage, mapping in fr.ratios.items()},
        "region_rows": fr.region_rows,
        "region_agg": {k: (round(v, 5) if v == v else None) for k, v in fr.region_agg.items()},
        "particles": [
            {
                "particle_id": m.particle_id, "region": m.region,
                "centroid": list(m.centroid), "diameter_truth": m.d_truth,
                "diameter_detected": m.d_detected, "diameter_bias": m.d_bias,
                "diameter_rel_bias": m.d_rel_bias, "matched": m.matched,
                "raw": m.raw_stats, "mid": m.mid_stats, "final": m.final_stats,
            } for m in fr.measures
        ],
    }
    metrics_dir = out_dir / "metrics"
    metrics_dir.mkdir(parents=True, exist_ok=True)
    (metrics_dir / f"{fid}.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def run_dataset(data_dir: str | Path, out_dir: str | Path, cfg: Config,
                camera_table: Optional[Dict[str, Any]] = None,
                scope_cameras: Optional[List[str]] = None,
                write_artifacts: bool = True,
                write_reports_flag: bool = True,
                keep_arrays: bool = False) -> BatchResult:
    """运行一个数据集的完整批处理。

    camera_table: 可选的相机参数表（事件变更后的有效表）；默认读 data_dir/cameras.json。
    scope_cameras: 仅处理这些相机的帧（局部重算）。
    """
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if camera_table is None:
        camera_table = load_camera_table(data_dir)

    frames_input, input_errors = validate_and_load(data_dir, cfg, emit=emit_stderr)
    n_manifest = len(frames_input) + len(input_errors)
    if scope_cameras is not None:
        scope = set(scope_cameras)
        frames_input = [fi for fi in frames_input if fi.camera_id in scope]

    result = BatchResult(data_dir=data_dir, out_dir=out_dir, cfg=cfg, frames=[],
                         input_errors=input_errors, n_manifest=n_manifest)

    for fi in frames_input:
        camera_record = camera_table.get(fi.camera_id, {})
        if not camera_record:
            _print_stderr(f"E_INPUT frame={fi.frame_id} camera={fi.camera_id} "
                          f"kind=missing_camera_record message=cameras.json 中无该相机参数")
            continue
        fr = process_frame(fi, camera_record, cfg, keep_arrays=keep_arrays)
        result.frames.append(fr)
        if write_artifacts:
            write_frame_artifacts(fr, out_dir, cfg)

    if write_reports_flag:
        write_all_reports(result)
    return result
