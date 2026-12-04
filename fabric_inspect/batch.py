"""多周期/多方向条纹样本逐一检验：检测值 vs 注入真值偏差与误检/漏检判定。"""

from __future__ import annotations

import os
from typing import Dict, List, Optional

import numpy as np

from .config import PipelineConfig, angle_circular_error
from .imaging import ensure_dir, load_json, save_json, write_text_lines
from .pipeline import run_detection_chain


def judge_detection(truth: Dict, detected_main: Optional[Dict],
                    config: PipelineConfig,
                    peak_amplitude: Optional[float] = None) -> Dict:
    """把检测结果与生成器内嵌真值比较，给出 PASS / MISDETECTED / MISSED 判定。"""
    truth_stripe = truth["stripe_truth"] if "stripe_truth" in truth else truth
    truth_t = float(truth_stripe["period_px"])
    truth_a = float(truth_stripe["angle_deg"])
    truth_bins = truth_stripe.get("freq_bins_signed_yx")

    amplitude = peak_amplitude
    if detected_main is not None and amplitude is None:
        amplitude = float(detected_main["amplitude_gray"])

    if detected_main is None or amplitude is None or amplitude < config.min_peak_amplitude_gray:
        return {
            "verdict": "MISSED",
            "verdict_zh": "漏检：未检出达到幅值门限的条纹主峰",
            "period_error_px": None,
            "period_rel_error": None,
            "angle_error_deg": None,
            "bin_match": False,
            "limits": {"period_rel": config.detect_period_rel_tol,
                       "angle_deg": config.detect_angle_tol_deg,
                       "min_peak_amplitude_gray": config.min_peak_amplitude_gray},
        }

    det_t = float(detected_main["period_px"])
    det_a = float(detected_main["angle_deg"])
    period_abs = abs(det_t - truth_t)
    period_rel = period_abs / truth_t
    angle_err = angle_circular_error(det_a, truth_a)

    bin_match = None
    if truth_bins is not None:
        det_bins = detected_main["signed_bin_offset_yx"]
        truth_signed = [int(truth_bins[0]), int(truth_bins[1])]
        det_signed = [int(det_bins[0]), int(det_bins[1])]
        # 实信号条纹的 ± 对称峰等幅，检测器可能报告任一成员，二者关于零频等价
        bin_match = bool(det_signed == truth_signed
                         or det_signed == [-truth_signed[0], -truth_signed[1]])

    period_ok = period_rel <= config.detect_period_rel_tol
    angle_ok = angle_err <= config.detect_angle_tol_deg
    if period_ok and angle_ok:
        verdict, verdict_zh = "PASS", "检测周期/方向在偏差限内"
    else:
        verdict, verdict_zh = "MISDETECTED", (
            f"误检：周期相对偏差 {period_rel:.3%} 或方向偏差 {angle_err:.2f}° 超限")

    return {
        "verdict": verdict,
        "verdict_zh": verdict_zh,
        "truth_period_px": round(truth_t, 4),
        "detected_period_px": round(det_t, 4),
        "period_error_px": round(period_abs, 4),
        "period_rel_error": round(period_rel, 6),
        "truth_angle_deg": round(truth_a, 4),
        "detected_angle_deg": round(det_a, 4),
        "angle_error_deg": round(angle_err, 4),
        "truth_freq_bins_yx": truth_bins,
        "detected_freq_bins_yx": detected_main["signed_bin_offset_yx"],
        "bin_exact_match": bin_match,
        "main_peak_coord_shifted_yx": detected_main["shifted_coord_yx"],
        "symmetric_peak_coord_shifted_yx": detected_main["symmetric_shifted_coord_yx"],
        "main_amplitude_gray": round(amplitude, 3),
        "limits": {"period_rel": config.detect_period_rel_tol,
                   "angle_deg": config.detect_angle_tol_deg},
        "period_within_tol": bool(period_ok),
        "angle_within_tol": bool(angle_ok),
    }


def run_batch(root: str, config: Optional[PipelineConfig] = None,
              out_name: str = "batch") -> Dict:
    """遍历 data/batch 下全部样本，跑检测链路并逐一对照真值。"""
    config = config or PipelineConfig()
    manifest_path = os.path.join(root, "data", "manifest.json")
    manifest = load_json(manifest_path)
    out_dir = ensure_dir(os.path.join(root, "outputs", out_name))

    rows: List[Dict] = []
    for entry in manifest["batch"]:
        sample_dir = os.path.join(root, entry["dir"])
        sample_out = os.path.join(out_dir, entry["sample_id"])
        chain = run_detection_chain(sample_dir, sample_out, config,
                                    sample_id=entry["sample_id"])
        judgment = judge_detection(entry, chain["analysis_json"]["main_peak"], config)
        judgment["label"] = entry.get("label", "")
        judgment["residual_all_suppressed"] = chain["residual"]["all_suppressed"]
        judgment["residual_max_after_gray"] = chain["residual"]["max_residual_after_gray"]
        save_json(judgment, os.path.join(sample_out, "detection_judgment.json"))
        rows.append(judgment)
        print(f"[batch] {entry['sample_id']} {entry.get('label','')} -> "
              f"{judgment['verdict']} "
              f"dT={judgment.get('period_rel_error')} dA={judgment.get('angle_error_deg')}")

    all_pass = all(row["verdict"] == "PASS" for row in rows)
    report = {
        "sample_count": len(rows),
        "all_pass": all_pass,
        "verdicts": {v: sum(1 for r in rows if r["verdict"] == v)
                     for v in ("PASS", "MISDETECTED", "MISSED")},
        "rows": rows,
        "tolerances": {"period_rel": config.detect_period_rel_tol,
                       "angle_deg": config.detect_angle_tol_deg},
    }
    save_json(report, os.path.join(out_dir, "batch_report.json"))

    lines = ["# 多周期/方向条纹样本检测对照报告", "",
             f"样本数：{len(rows)}；全部通过：{'是' if all_pass else '否'}；"
             f"判定统计：{report['verdicts']}", "",
             "| 样本 | 真值 T(px) | 检出 T | 周期相对偏差 | 真值 α° | 检出 α° | 方向偏差° | 峰坐标 | 判定 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        lines.append(
            f"| {row.get('label','')} | {row.get('truth_period_px')} | "
            f"{row.get('detected_period_px')} | {row.get('period_rel_error')} | "
            f"{row.get('truth_angle_deg')} | {row.get('detected_angle_deg')} | "
            f"{row.get('angle_error_deg')} | {row.get('main_peak_coord_shifted_yx')} | "
            f"{row['verdict']} |")
    lines += ["", "偏差超限样本会被标记为 MISDETECTED（误检）；无显著主峰标记为 MISSED（漏检）。"]
    write_text_lines(lines, os.path.join(out_dir, "batch_report.md"))
    return report
