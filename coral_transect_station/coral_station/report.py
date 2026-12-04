"""按深度档位汇总并生成测线级核验报告。

所有汇总数值仅来自逐样方参数表与接缝清单，报告不含任何明细外的新条目；
同时输出 JSON（机器可复算）与 Markdown（调查员阅读）。
"""

from __future__ import annotations

from collections import defaultdict

from .config import Config, ProjectPaths
from .utils import dump_json, load_json


def build_report(cfg: Config, paths: ProjectPaths, validation: dict,
                 parameters: dict, seams: list[dict],
                 correction_check: dict) -> dict:
    bins: dict[str, dict] = defaultdict(lambda: {
        "quadrats": [], "gains": [], "baselines": [],
        "seam_color_diffs": [], "seam_shifts": [], "seam_pairs": [],
    })
    for record in validation["quadrats"]:
        if not record["valid"]:
            continue
        qid = record["quad_id"]
        detail = parameters[qid]
        bin_entry = bins[str(record["depth_bin"])]
        bin_entry["quadrats"].append(qid)
        bin_entry["gains"].append(detail["gain"])
        bin_entry["baselines"].append(detail["baseline"])

    for seam in seams:
        for bin_no in (seam["left_bin"], seam["right_bin"]):
            entry = bins[str(bin_no)]
            entry["seam_color_diffs"].append(seam["color_diff_max"])
            entry["seam_shifts"].append(seam["shift_px_abs"])
            entry["seam_pairs"].append(seam["pair_id"])

    bin_summary: dict[str, dict] = {}
    for bin_no, entry in sorted(bins.items(), key=lambda kv: int(kv[0])):
        gains = entry["gains"]
        baselines = entry["baselines"]
        bin_summary[bin_no] = {
            "quadrat_ids": entry["quadrats"],
            "gain_mean": _mean(gains),
            "gain_min": _min(gains),
            "gain_max": _max(gains),
            "baseline_mean": _mean(baselines),
            "seam_color_diff_mean": _scalar_mean(entry["seam_color_diffs"]),
            "seam_color_diff_max": _scalar_max(entry["seam_color_diffs"]),
            "seam_shift_mean_px": _scalar_mean(entry["seam_shifts"]),
            "seam_shift_max_px": _scalar_max(entry["seam_shifts"]),
            "seam_pair_ids": sorted(set(entry["seam_pairs"])),
        }

    rework: list[dict] = []
    for record in validation["quadrats"]:
        qid = record["quad_id"]
        if not record["valid"]:
            rework.append({
                "quad_id": qid, "action": "reshoot",
                "reasons": list(record["issues"]),
                "evidence_source": "validation",
            })
            continue
        detail = parameters[qid]
        check = correction_check["checks"][qid]
        reasons = []
        if detail.get("clamp_flags"):
            reasons.append(
                f"gain clamped on channels {detail['clamp_flags']}: {detail['clamp_reasons']}")
        if check.get("channel_order_aliased"):
            reasons.append("neutral card channel order aliased without clamping")
        if check.get("saturated_pixel_fraction", 0.0) > 0.02:
            reasons.append(
                f"saturated pixel fraction {check['saturated_pixel_fraction']:.4f} > 0.02")
        if reasons:
            rework.append({
                "quad_id": qid,
                "action": "recalibrate" if detail.get("clamp_flags") else "reshoot",
                "reasons": reasons,
                "evidence_source": "parameters+correction_check",
            })

    seam_flags = [
        {
            "pair_id": seam["pair_id"],
            "color_grade": seam["color_grade"],
            "shift_grade": seam["shift_grade"],
            "color_diff_max": seam["color_diff_max"],
            "shift_px_abs": seam["shift_px_abs"],
        }
        for seam in seams if seam["over_threshold"]
    ]
    report = {
        "depth_edges": validation["depth_edges"],
        "quadrat_count": len(validation["quadrats"]),
        "valid_quadrat_count": validation["valid_count"],
        "invalid_quadrat_count": validation["invalid_count"],
        "bin_summary": bin_summary,
        "over_threshold_seams": seam_flags,
        "rework_list": rework,
        "recomputability_note": "all aggregates derive from calibration_parameters.csv "
                                "and seam_list.csv only",
    }
    dump_json(paths.report_json, report)
    _write_markdown(paths, report)
    return report


def _mean(rows: list[list[float]]) -> list[float]:
    import numpy as np
    return np.asarray(rows, dtype=np.float64).mean(axis=0).tolist() if rows else []


def _min(rows: list[list[float]]) -> list[float]:
    import numpy as np
    return np.asarray(rows, dtype=np.float64).min(axis=0).tolist() if rows else []


def _max(rows: list[list[float]]) -> list[float]:
    import numpy as np
    return np.asarray(rows, dtype=np.float64).max(axis=0).tolist() if rows else []


def _scalar_mean(values: list[float]) -> float | None:
    return float(sum(values) / len(values)) if values else None


def _scalar_max(values: list[float]) -> float | None:
    return float(max(values)) if values else None


def _write_markdown(paths: ProjectPaths, report: dict) -> None:
    lines = [
        "# 测线核验报告",
        "",
        f"- 样方总数：{report['quadrat_count']}（有效 {report['valid_quadrat_count']}，"
        f"异常 {report['invalid_quadrat_count']}）",
        f"- 深度分档边界：{report['depth_edges']}",
        "",
        "## 档位汇总",
        "",
        "| 档位 | 样方 | 增益均值 RGB | 基线均值 RGB | 缝色差均值/最大 | 错位均值/最大(px) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for bin_no, item in report["bin_summary"].items():
        lines.append(
            f"| {bin_no} | {','.join(item['quadrat_ids'])} | "
            f"{_fmt(item['gain_mean'])} | {_fmt(item['baseline_mean'])} | "
            f"{item['seam_color_diff_mean']} / {item['seam_color_diff_max']} | "
            f"{item['seam_shift_mean_px']} / {item['seam_shift_max_px']} |")
    lines += ["", "## 超阈值接缝", ""]
    if report["over_threshold_seams"]:
        for seam in report["over_threshold_seams"]:
            lines.append(
                f"- {seam['pair_id']}: 色差 {seam['color_diff_max']:.2f} "
                f"({seam['color_grade']})，错位 {seam['shift_px_abs']:.2f}px "
                f"({seam['shift_grade']})")
    else:
        lines.append("- 无")
    lines += ["", "## 重拍 / 重校清单", ""]
    if report["rework_list"]:
        for item in report["rework_list"]:
            lines.append(
                f"- {item['quad_id']} [{item['action']}]: "
                + "；".join(item["reasons"]))
    else:
        lines.append("- 无")
    lines.append("")
    paths.report_md.write_text("\n".join(lines), encoding="utf-8")


def _fmt(values: list[float]) -> str:
    return "(" + ",".join(f"{v:.4f}" for v in values) + ")"


def load_report(paths: ProjectPaths) -> dict:
    return load_json(paths.report_json)
