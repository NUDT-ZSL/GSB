"""端到端处理流程编排与结构化质量报告（要求 1-6 的主入口逻辑）。"""
from __future__ import annotations

import numpy as np

from .detection import (
    build_suspicious_list,
    injection_coverage,
    out_of_range_pixels,
    residual_vignette_pixels,
    substandard_corners,
)
from .flatfield import estimate_and_correct, estimate_shared_center, gain_field_error
from .fusion import analyze_and_fuse
from .metrics import (
    edge_sharpness,
    fixed_region_mask,
    illumination_nonuniformity,
    nonuniformity,
)
from .utils import (
    colorize_mask,
    ensure_dir,
    normalize_for_display,
    save_json,
    save_npy,
    save_png,
    save_rgb_png,
    write_csv,
)


def _pct_drop(before: float, after: float) -> float:
    if before <= 1e-8:
        return 0.0
    return round((before - after) / before * 100.0, 3)


def run_pipeline(sample: dict, out_dir: str, residual_threshold: float = 0.22) -> dict:
    root = ensure_dir(out_dir)
    cfg = sample["config"]
    n_focus = cfg.n_focus
    images = sample["images"].astype(np.float64)
    region = fixed_region_mask(images.shape[1:])

    flat_dir = ensure_dir(f"{root}/flatfield")
    gain_dir = ensure_dir(f"{root}/gain_estimate")
    corrected_stack = np.empty_like(images)
    gain_stack = np.empty_like(images)
    per_focus_report = []
    shared_center = estimate_shared_center(images)

    for k in range(n_focus):
        result = estimate_and_correct(
            images[k], true_peak=sample["true_peak"], fixed_center=shared_center
        )
        corrected_stack[k] = result.corrected
        gain_stack[k] = result.gain_estimate
        save_png(result.corrected_uint8, f"{flat_dir}/flat_{k:02d}.png")
        save_npy(result.gain_estimate, f"{gain_dir}/gain_est_{k:02d}.npy")
        save_png(normalize_for_display(result.gain_estimate), f"{gain_dir}/gain_est_{k:02d}.png")
        save_png(normalize_for_display(result.background), f"{gain_dir}/background_{k:02d}.png")

        before = illumination_nonuniformity(images[k], region)
        after = illumination_nonuniformity(result.corrected, region)
        std_drop = _pct_drop(before["std"], after["std"])
        range_drop = _pct_drop(before["range"], after["range"])
        gain_err = gain_field_error(result.gain_estimate, sample["gains"][k])
        per_focus_report.append(
            {
                "focus_index": k,
                "focal_plane": round(float(sample["focal_planes"][k]), 4),
                "nonuniformity_before": before,
                "nonuniformity_after": after,
                "std_drop_pct": std_drop,
                "range_drop_pct": range_drop,
                "under_corrected": bool(std_drop < 15.0),
                "gain_field_error": gain_err,
                "gain_params": result.params,
            }
        )

    # 焦点度量与融合
    focus = analyze_and_fuse(corrected_stack)
    measure_dir = ensure_dir(f"{root}/focus_measure")
    for k in range(n_focus):
        for radius in focus.measure_radii:
            save_png(
                normalize_for_display(focus.measures[radius][k]),
                f"{measure_dir}/measure_r{radius}_focus_{k:02d}.png",
            )
        save_png(
            colorize_mask(
                normalize_for_display(focus.primary_measures[k]),
                focus.defocus_by_focus[k],
            ),
            f"{measure_dir}/defocus_overlay_focus_{k:02d}.png",
        )
    index_colors = (focus.index_map.astype(np.float64) * (255.0 / max(n_focus - 1, 1))).astype(np.uint8)
    save_png(index_colors, f"{root}/focus_index_map.png")
    save_png(normalize_for_display(focus.confidence), f"{root}/focus_confidence.png")
    save_png((focus.defocus_mask.astype(np.uint8) * 255), f"{root}/defocus_detected.png")
    save_npy(focus.defocus_mask.astype(np.uint8), f"{root}/defocus_detected.npy")
    save_png(focus.fused_uint8, f"{root}/fused.png")
    save_png(to_uint8_safe(focus.hard_fused), f"{root}/fused_hard.png")
    save_npy(focus.fused, f"{root}/fused_float.npy")

    # 离焦标注核对
    truth_any = sample["any_defocus"].astype(bool)
    detected = focus.defocus_mask
    intersection = np.count_nonzero(truth_any & detected)
    defocus_check = {
        "truth_defocus_ratio": round(float(truth_any.mean()), 4),
        "detected_defocus_ratio": round(float(detected.mean()), 4),
        "mask_iou": round(
            intersection / max(np.count_nonzero(truth_any | detected), 1), 4
        ),
        "truth_recall": round(intersection / max(np.count_nonzero(truth_any), 1), 4),
    }

    # 整体与边缘质量
    reference = sample["reference"].astype(np.float64)
    edge = sample["facet_edge"].astype(bool)
    fused_nu = illumination_nonuniformity(focus.fused, region)
    reference_nu = illumination_nonuniformity(reference, region)
    edge_fused = edge_sharpness(focus.fused, edge)
    edge_reference = edge_sharpness(reference, edge)
    sharpness_retention = round(
        edge_fused["mean_gradient"] / max(edge_reference["mean_gradient"], 1e-8), 4
    )

    # 可疑像素与覆盖率
    oor = out_of_range_pixels(corrected_stack)
    residual_mask, residual_per_focus = residual_vignette_pixels(
        corrected_stack,
        gain_stack,
        residual_threshold=residual_threshold,
        structure_mask=sample.get("gap_mask"),
    )
    corners = substandard_corners(corrected_stack)
    suspicious = build_suspicious_list(oor, residual_mask)
    suspicious_mask = oor | residual_mask
    coverage = injection_coverage(suspicious_mask, sample["residual_patch"])
    save_png((oor.astype(np.uint8) * 255), f"{root}/suspicious_out_of_range.png")
    save_png((residual_mask.astype(np.uint8) * 255), f"{root}/suspicious_residual.png")
    save_rgb_png(
        colorize_mask(focus.fused_uint8, suspicious_mask, rgb=(255, 60, 60), alpha=0.6),
        f"{root}/suspicious_overlay.png",
    )
    write_csv(
        suspicious,
        ["y", "x", "reason"],
        f"{root}/suspicious_pixels.csv",
    )

    under_corrected = [row["focus_index"] for row in per_focus_report if row["under_corrected"]]
    recommendation = _recommendation(
        under_corrected, corners, coverage, sharpness_retention, defocus_check
    )
    report = {
        "sample": {
            "seed": cfg.seed,
            "n_focus": n_focus,
            "image_shape": list(images.shape[1:]),
            "true_peak": sample["true_peak"],
        },
        "per_focus": per_focus_report,
        "defocus_check": defocus_check,
        "overall": {
            "fused_nonuniformity": fused_nu,
            "reference_nonuniformity": reference_nu,
            "edge_sharpness_fused": edge_fused,
            "edge_sharpness_reference": edge_reference,
            "sharpness_retention": sharpness_retention,
            "detected_defocus_ratio": defocus_check["detected_defocus_ratio"],
        },
        "suspicious": {
            "out_of_range_pixels": int(oor.sum()),
            "vignette_residual_pixels": int(residual_mask.sum()),
            "substandard_corners": corners,
            "list_rows": len(suspicious),
            "injection_coverage": coverage,
        },
        "recommendation": recommendation,
    }
    save_json(report, f"{root}/quality_report.json")
    _write_text_report(report, f"{root}/quality_report.txt")
    return report


def to_uint8_safe(image: np.ndarray):
    from .utils import to_uint8

    return to_uint8(image)


def _recommendation(under_corrected, corners, coverage, sharpness_retention, defocus_check) -> dict:
    reshoot = bool(under_corrected) or bool(corners) or coverage["coverage_ratio"] < 0.9
    notes = []
    if under_corrected:
        notes.append(f"焦面 {under_corrected} 不均匀度降幅不足 15%，建议补拍或加大平场拟合阶数。")
    if corners:
        notes.append(f"检出 {len(corners)} 个角落校正不达标区域，建议检查偏心光源并重拍边角。")
    if coverage["coverage_ratio"] < 0.9:
        notes.append("注入残余未被可疑清单充分覆盖，检测阈值需要复核。")
    if sharpness_retention < 0.85:
        notes.append("边缘清晰度保持率偏低，融合软权重可能过度平滑，建议缩小温度参数。")
    if defocus_check["truth_recall"] < 0.65:
        notes.append("构造离焦召回偏低，建议复核 40% 离焦阈值。")
    if not notes:
        notes.append("各项指标达标，可交客户确认，无需重拍。")
    return {"reshoot_suggested": reshoot, "notes": notes}


def _write_text_report(report: dict, path: str) -> None:
    lines = ["珠宝多焦面融合质量报告", "=" * 32, ""]
    lines.append(f"种子 {report['sample']['seed']}，焦面数 {report['sample']['n_focus']}，"
                 f"暗角真值峰值 {report['sample']['true_peak']:.4f}")
    lines.append("")
    lines.append("逐焦面平场指标：")
    for row in report["per_focus"]:
        lines.append(
            f"  焦面{row['focus_index']}: 标准差降幅 {row['std_drop_pct']}%，"
            f"极差降幅 {row['range_drop_pct']}%，"
            f"增益RMSE {row['gain_field_error']['rmse']:.4f}，"
            f"{'【校正不足】' if row['under_corrected'] else '达标'}"
        )
    overall = report["overall"]
    lines.append("")
    lines.append("融合整体指标：")
    lines.append(f"  融合图亮度标准差 {overall['fused_nonuniformity']['std']:.3f}，"
                 f"极差 {overall['fused_nonuniformity']['range']:.3f}")
    lines.append(f"  离焦区占比 {overall['detected_defocus_ratio']:.4f}")
    lines.append(f"  边缘清晰度保持率 {overall['sharpness_retention']}")
    dc = report["defocus_check"]
    lines.append(f"  离焦标注 IoU {dc['mask_iou']}，召回 {dc['truth_recall']}")
    sus = report["suspicious"]
    lines.append("")
    lines.append("可疑像素：")
    lines.append(f"  越界 {sus['out_of_range_pixels']} 个，暗角残余 {sus['vignette_residual_pixels']} 个，"
                 f"角落不达标 {len(sus['substandard_corners'])} 处")
    lines.append(f"  注入残余覆盖率 {sus['injection_coverage']['coverage_ratio']}")
    lines.append("")
    lines.append("复核建议：")
    for note in report["recommendation"]["notes"]:
        lines.append(f"  - {note}")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
