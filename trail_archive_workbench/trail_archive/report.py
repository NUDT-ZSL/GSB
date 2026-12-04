"""分离误差清单：逐页指标、复核触发规则与全局清单（CSV/JSON，按页面标识排序）。"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ERROR_LIST_CSV, ERROR_LIST_JSON, REPORTS_DIR, ReviewThresholds
from .imaging import write_json


def _trigger(code: str, metric: str, value: float, threshold: float, message: str,
             *, op: str = ">=") -> dict[str, Any]:
    return {"code": code, "metric": metric, "value": round(float(value), 4),
            "threshold": threshold, "op": op, "message": message}


def evaluate_triggers(m: dict[str, Any]) -> list[dict[str, Any]]:
    t = ReviewThresholds
    triggers: list[dict[str, Any]] = []

    if m.get("reconstructed_break_count", 0) >= t.break_count:
        triggers.append(_trigger(
            "BREAKS", "reconstructed_break_count", m["reconstructed_break_count"],
            t.break_count, f"重建笔画存在 {m['reconstructed_break_count']} 处断裂（>= {t.break_count}）"))

    if m.get("suspected_deleted_strokes", 0) >= t.deleted_strokes:
        triggers.append(_trigger(
            "MISSING_STROKE", "suspected_deleted_strokes", m["suspected_deleted_strokes"],
            t.deleted_strokes, f"疑似被误删/无法确认的笔画 {m['suspected_deleted_strokes']} 个（>= {t.deleted_strokes}）"))

    conf = m.get("crossing_assignment_conf_mean", 1.0)
    if conf < t.crossing_conf_mean and m.get("crossing_zone_pixels", 0) > 0:
        triggers.append(_trigger(
            "LOW_CROSS_CONF", "crossing_assignment_conf_mean", conf, t.crossing_conf_mean,
            f"交叉区归属平均置信度 {conf:.3f} 低于 {t.crossing_conf_mean}"))

    amb = m.get("crossing_ambiguous_ratio", 0.0)
    if amb > t.ambiguous_ratio and m.get("crossing_zone_pixels", 0) > 0:
        triggers.append(_trigger(
            "HIGH_AMBIGUITY", "crossing_ambiguous_ratio", amb, t.ambiguous_ratio,
            f"交叉区低置信像素占比 {amb:.3f} 超过 {t.ambiguous_ratio}"))

    sc = m.get("seal_coverage", 0.0)
    if not (t.seal_coverage_min <= sc <= t.seal_coverage_max):
        triggers.append(_trigger(
            "SEAL_COVERAGE", "seal_coverage", sc,
            f"[{t.seal_coverage_min},{t.seal_coverage_max}]",
            f"印章掩膜覆盖率 {sc:.4f} 超出预期区间 [{t.seal_coverage_min},{t.seal_coverage_max}]",
            op="outside"))

    tc = m.get("text_coverage", 0.0)
    if not (t.text_coverage_min <= tc <= t.text_coverage_max):
        triggers.append(_trigger(
            "TEXT_COVERAGE", "text_coverage", tc,
            f"[{t.text_coverage_min},{t.text_coverage_max}]",
            f"文字掩膜覆盖率 {tc:.4f} 超出预期区间 [{t.text_coverage_min},{t.text_coverage_max}]",
            op="outside"))

    red = m.get("bg_red_residual_mean", 0.0)
    if red > t.bg_red_residual:
        triggers.append(_trigger(
            "BG_RED_RESIDUAL", "bg_red_residual_mean", red, t.bg_red_residual,
            f"背景层印章区平均红度残差 {red:.2f} 超过 {t.bg_red_residual}"))

    ce = m.get("bg_crease_edge_after", 0.0)
    if ce > t.bg_crease_edge:
        triggers.append(_trigger(
            "CREASE_EDGE_RESIDUAL", "bg_crease_edge_energy_after", ce, t.bg_crease_edge,
            f"背景层折痕带梯度能量 {ce:.2f} 超过 {t.bg_crease_edge}"))

    if m.get("lab_seed_min", 0) < t.lab_seed_min:
        triggers.append(_trigger(
            "LAB_SEED_TOO_FEW", "lab_seed_count_min", m.get("lab_seed_min", 0), t.lab_seed_min,
            f"Lab 颜色种子像素不足（最少类 {m.get('lab_seed_min')} < {t.lab_seed_min}），分布估计不可靠"))
    return triggers


def build_error_report(
    *,
    page_id: str,
    scenario: str,
    version: int,
    seg_stats: dict[str, Any],
    cross_stats: dict[str, Any],
    recon_metrics: dict[str, Any],
    bg_stats: dict[str, Any],
) -> dict[str, Any]:
    m = {
        "seal_coverage": seg_stats["initial_mask_coverage"]["seal_init"],
        "text_coverage": recon_metrics["text_coverage"],
        "init_text_coverage": seg_stats["initial_mask_coverage"]["text_init"],
        "crossing_zone_pixels": cross_stats.get("crossing_zone_pixels", 0),
        "crossing_text_ratio": cross_stats.get("crossing_text_ratio", 0.0),
        "crossing_seal_ratio": cross_stats.get("crossing_seal_ratio", 0.0),
        "crossing_assignment_conf_mean": cross_stats.get("assignment_conf_mean", 1.0),
        "crossing_ambiguous_ratio": cross_stats.get("ambiguous_ratio", 0.0),
        "track_count": cross_stats.get("track_count", 0),
        "tracks_paired": cross_stats.get("tracks_paired", 0),
        "tracks_interior": cross_stats.get("tracks_interior", 0),
        "reconstructed_break_count": recon_metrics["reconstructed_break_count"],
        "suspected_deleted_strokes": recon_metrics["suspected_deleted_strokes"],
        "bg_red_residual_mean": bg_stats.get("red_residual_mean_in_seal", 0.0),
        "bg_red_residual_p95": bg_stats.get("red_residual_p95_in_seal", 0.0),
        "bg_crease_edge_before": bg_stats.get("crease_edge_energy_before", 0.0),
        "bg_crease_edge_after": bg_stats.get("crease_edge_energy_after", 0.0),
        "bg_crease_reduction_ratio": bg_stats.get("crease_edge_reduction_ratio", 0.0),
        "bg_texture_std_repaired": bg_stats.get("texture_std_repaired", 0.0),
        "bg_poisson_iterations": bg_stats.get("poisson_iterations", 0),
        "lab_seed_min": min(seg_stats["seed_counts"]["seal_red"], seg_stats["seed_counts"]["black_ink"]),
    }
    triggers = evaluate_triggers(m)
    report = {
        "schema": "separation_error_report/v1",
        "page_id": page_id,
        "scenario": scenario,
        "mask_version": f"v{version}",
        "mask_version_num": version,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "metrics": m,
        "review_required": bool(triggers),
        "review_triggers": triggers,
        "decision_hint": "manual_review" if triggers else "auto_admit_candidate",
        "track_coverage": recon_metrics.get("track_coverage", []),
    }
    return report


CSV_FIELDS = [
    "page_id", "scenario", "mask_version", "review_required", "trigger_codes",
    "seal_coverage", "text_coverage", "crossing_zone_pixels", "crossing_text_ratio",
    "crossing_assignment_conf_mean", "reconstructed_break_count",
    "suspected_deleted_strokes", "bg_red_residual_mean", "bg_crease_edge_after",
]


def write_global_error_list(reports: list[dict[str, Any]]) -> tuple[Path, Path]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ordered = sorted(reports, key=lambda r: r["page_id"])
    rows = []
    for r in ordered:
        m = r["metrics"]
        rows.append({
            "page_id": r["page_id"],
            "scenario": r.get("scenario", ""),
            "mask_version": r.get("mask_version", ""),
            "review_required": "yes" if r.get("review_required") else "no",
            "trigger_codes": ";".join(t["code"] for t in r.get("review_triggers", [])),
            "seal_coverage": m.get("seal_coverage", 0),
            "text_coverage": m.get("text_coverage", 0),
            "crossing_zone_pixels": m.get("crossing_zone_pixels", 0),
            "crossing_text_ratio": m.get("crossing_text_ratio", 0),
            "crossing_assignment_conf_mean": m.get("crossing_assignment_conf_mean", 1),
            "reconstructed_break_count": m.get("reconstructed_break_count", 0),
            "suspected_deleted_strokes": m.get("suspected_deleted_strokes", 0),
            "bg_red_residual_mean": m.get("bg_red_residual_mean", 0),
            "bg_crease_edge_after": m.get("bg_crease_edge_after", 0),
        })
    with ERROR_LIST_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    payload = {
        "schema": "separation_error_list/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "page_order": [r["page_id"] for r in ordered],
        "pages": ordered,
    }
    write_json(ERROR_LIST_JSON, payload)
    return ERROR_LIST_CSV, ERROR_LIST_JSON
