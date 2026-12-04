"""单样本全链路编排：谱分析 → 陷波 → 去条纹残留核查 → 块匹配修补 → 参考比对 → 诊断图。"""

from __future__ import annotations

import csv
import os
from typing import Dict, Optional

import numpy as np

from .config import PipelineConfig
from .destripe import apply_notch, measure_residuals, to_uint8_range
from .fourier import analyze_spectrum
from .imaging import (ensure_dir, dilate_mask, heatmap, load_gray_u8,
                       load_json, load_mask, save_json, save_gray_u8)
from .inpaint import (inpaint_block_match, repair_to_uint8,
                      seam_continuity_metrics, verify_outside_preserved)
from .metrics import build_metrics_report
from .notch import (build_notch_mask, centers_from_detection,
                    mask_spectrum_comparison, shifted_mask)
from . import visualize as viz


def _analysis_json(analysis: Dict) -> Dict:
    return {k: v for k, v in analysis.items() if k != "mag_shifted"}


def _write_peak_csv(analysis: Dict, path: str) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["rank", "role", "shifted_yx", "unshifted_yx",
                         "signed_bin_yx", "fy_cycles_per_px", "fx_cycles_per_px",
                         "period_px", "angle_deg", "amplitude_gray", "magnitude"])
        for peak in analysis["peaks"]:
            writer.writerow([
                peak["rank"], peak["role"],
                f"{peak['shifted_coord_yx'][0]};{peak['shifted_coord_yx'][1]}",
                f"{peak['unshifted_index_yx'][0]};{peak['unshifted_index_yx'][1]}",
                f"{peak['signed_bin_offset_yx'][0]};{peak['signed_bin_offset_yx'][1]}",
                f"{peak['freq_cycles_per_px_yx'][0]:.8f}",
                f"{peak['freq_cycles_per_px_yx'][1]:.8f}",
                f"{peak['period_px']:.4f}", f"{peak['angle_deg']:.4f}",
                f"{peak['amplitude_gray']:.3f}", f"{peak['spectrum_magnitude']:.1f}",
            ])


def _seam_checks(seam: Dict, config: PipelineConfig) -> Dict:
    jump = seam["across_seam_jump_gray"]
    ref_jump = seam.get("reference_natural_seam_jump_gray", {})
    ratio = seam.get("seam_jump_ratio_vs_reference")
    checks = [
        {"name": "seam_mean_jump", "passed": jump["mean"] <= config.seam_jump_mean_tol,
         "detail": f"修补侧跨缝平均跳变 {jump['mean']} <= {config.seam_jump_mean_tol} gray"},
        {"name": "seam_p95_jump", "passed": jump["p95"] <= config.seam_jump_p95_tol,
         "detail": f"跨缝跳变 p95={jump['p95']} <= {config.seam_jump_p95_tol} gray"},
    ]
    if ratio is not None:
        checks.append({
            "name": "seam_jump_ratio_vs_reference",
            "passed": ratio <= config.seam_jump_ratio_tol,
            "detail": f"修补/参考自然接缝跳变均值比 {ratio} <= {config.seam_jump_ratio_tol}"
                      f"（参考均值 {ref_jump.get('mean')}）",
        })
    return {"checks": checks, "all_passed": all(c["passed"] for c in checks)}


def run_detection_chain(
    sample_dir: str,
    out_dir: str,
    config: PipelineConfig,
    sample_id: Optional[str] = None,
) -> Dict:
    """要求 1-3、6 的检测部分：谱分析 + 陷波 + 去条纹 + 残留核查。"""
    ensure_dir(out_dir)
    fabric = load_gray_u8(os.path.join(sample_dir, "fabric.png"))
    h, w = fabric.shape
    truth_path = os.path.join(sample_dir, "stripe_params.json")
    truth = load_json(truth_path) if os.path.exists(truth_path) else None
    sample_id = sample_id or (truth or {}).get("sample_id") or os.path.basename(sample_dir)

    analysis = analyze_spectrum(
        fabric, top_k=config.peak_top_k, dc_exclude_bins=config.dc_exclude_bins,
        nms_radius=config.peak_nms_radius, harmonic_orders=config.harmonic_orders)
    mag = analysis["mag_shifted"]
    save_json(_analysis_json(analysis), os.path.join(out_dir, "spectrum_data.json"))
    _write_peak_csv(analysis, os.path.join(out_dir, "peak_ranking.csv"))

    centers = centers_from_detection(analysis, config.harmonic_orders)
    mask, coverages = build_notch_mask(
        (h, w), centers, radius_bins=config.notch_bandwidth_bins)
    comparison = mask_spectrum_comparison(mag, mask, coverages, h, w)
    mask_shifted = comparison.pop("_mask_shifted")

    mask_report = {
        "sample_id": sample_id,
        "config": {"notch_bandwidth_bins": config.notch_bandwidth_bins,
                   "harmonic_orders": list(config.harmonic_orders)},
        "mask_symmetry_max_abs_error": comparison["symmetry_max_abs_error"],
        "notch_bin_count": comparison["notch_bin_count"],
        "passband_min_value": comparison["passband_min_value"],
        "centers": [c.__dict__ for c in centers],
        "coverages": coverages,
        "spectrum_comparison": comparison["coverages"],
        "symmetric_about_zero_frequency": comparison["symmetry_max_abs_error"] < 1e-12,
    }
    save_json(mask_report, os.path.join(out_dir, "mask_report.json"))
    viz.render_mask(mask_shifted, os.path.join(out_dir, "notch_mask.png"), coverages=coverages)

    analysis_viz = dict(analysis)
    analysis_viz["_notch_coverages"] = coverages
    spectrum_img = viz.render_spectrum(
        mag, analysis_viz, mask_shifted=mask_shifted,
        radius_bins=config.notch_bandwidth_bins,
        path=os.path.join(out_dir, "spectrum.png"))
    viz.render_mask_spectrum_compare(
        mag, mask_shifted, analysis_viz, coverages,
        os.path.join(out_dir, "mask_spectrum_compare.png"))

    destriped_float, _fft, filtered_fft = apply_notch(fabric, mask)
    destriped_u8 = to_uint8_range(destriped_float)
    save_gray_u8(destriped_u8, os.path.join(out_dir, "destriped.png"))

    mask_path = os.path.join(sample_dir, "defect_mask.png")
    defect_mask = load_mask(mask_path) if os.path.exists(mask_path) else np.zeros((h, w), bool)
    eval_valid = ~dilate_mask(defect_mask, config.residual_fit_exclude_dilate)
    residual = measure_residuals(
        fabric, destriped_float, analysis, config.harmonic_orders,
        eval_valid_mask=eval_valid,
        residual_tol_gray=config.residual_tol_gray,
        residual_relative_tol=config.residual_relative_tol)

    destripe_report = {
        "sample_id": sample_id,
        "input_file": "fabric.png",
        "output_file": "destriped.png",
        "shape_yx": [h, w],
        "same_size_as_input": bool(destriped_u8.shape == fabric.shape),
        "output_dtype": "uint8",
        "bit_depth": 8,
        "value_range": [int(destriped_u8.min()), int(destriped_u8.max())],
        "input_value_range": [int(fabric.min()), int(fabric.max())],
        "main_peak": analysis["main_peak"],
        "residual": residual,
        "suppression_ok": residual["all_suppressed"],
    }
    save_json(destripe_report, os.path.join(out_dir, "destripe_report.json"))

    result = {
        "sample_id": sample_id,
        "fabric": fabric, "reference": (load_gray_u8(os.path.join(sample_dir, "reference.png"))
                                        if os.path.exists(os.path.join(sample_dir, "reference.png"))
                                        else None),
        "mask": defect_mask, "truth": truth,
        "analysis": analysis, "analysis_json": _analysis_json(analysis),
        "mask_unshifted": mask, "mask_shifted": mask_shifted,
        "coverages": coverages, "mask_report": mask_report,
        "destriped_float": destriped_float, "destriped_u8": destriped_u8,
        "residual": residual, "destripe_report": destripe_report,
        "spectrum_image": spectrum_img,
        "out_dir": out_dir,
    }
    return result


def process_sample(
    sample_dir: str,
    out_dir: str,
    config: Optional[PipelineConfig] = None,
    run_inpaint: bool = True,
) -> Dict:
    """完整链路（含修补、参考比对与诊断总览），返回全部报告与判定。"""
    config = config or PipelineConfig()
    ensure_dir(out_dir)
    chain = run_detection_chain(sample_dir, out_dir, config)
    fabric = chain["fabric"]
    reference = chain["reference"]
    mask = chain["mask"]
    destriped_u8 = chain["destriped_u8"]
    analysis = chain["analysis"]

    repaired_u8 = destriped_u8
    inpaint_report: Dict = {"run": False}
    seam_report: Dict = {}
    preservation: Dict = {}
    metrics_report: Dict = {}
    seam_checks: Dict = {"checks": [], "all_passed": True}

    if run_inpaint:
        repaired_float, inpaint_info = inpaint_block_match(
            destriped_u8, mask, patch=config.inpaint_patch,
            stride=config.inpaint_stride, search_radius=config.inpaint_search_radius,
            chunk=config.inpaint_chunk)
        repaired_u8 = repair_to_uint8(repaired_float)
        save_gray_u8(repaired_u8, os.path.join(out_dir, "repaired.png"))
        preservation = verify_outside_preserved(repaired_u8, destriped_u8, mask)
        seam_report = seam_continuity_metrics(
            repaired_u8, destriped_u8, mask, reference,
            worst_topn=config.seam_worst_topn)
        seam_checks = _seam_checks(seam_report, config)
        inpaint_report = {
            "run": True, "info": inpaint_info,
            "outside_preservation": preservation,
            "seam_metrics": seam_report,
            "seam_checks": seam_checks,
            "mask_edge_outside_pixels_touched": not preservation["exact_pointwise_unchanged"],
        }
        save_json(inpaint_report, os.path.join(out_dir, "inpaint_report.json"))

        if reference is not None:
            metrics_report = build_metrics_report(
                destriped_u8, repaired_u8, reference, mask, config)
            save_json(metrics_report, os.path.join(out_dir, "metrics_report.json"))
            difference_image = viz.render_difference_panel(
                repaired_u8, reference, mask,
                path=os.path.join(out_dir, "repair_difference.png"))

        viz.render_fabric_overlay(
            fabric, mask, analysis=analysis, seam_metrics=seam_report,
            path=os.path.join(out_dir, "diagnostic_overlay.png"))

    # 去条纹误差热力图（对照参考，排除疵点膨胀区用于主指标；全图渲染）
    if reference is not None:
        from PIL import Image
        destripe_err = np.abs(destriped_u8.astype(np.int16)
                              - reference.astype(np.int16)).astype(np.float64)
        Image.fromarray(heatmap(destripe_err, vmax=12.0)).save(
            os.path.join(out_dir, "destripe_error_map.png"))

    # 仪表盘
    panel_specs = [
        (fabric, "1 输入：布面灰度（斜条纹+疵点）"),
        (chain["spectrum_image"], "2 幅值谱：主峰/对称峰/陷波范围"),
        (chain["mask_shifted"].astype(np.uint8) * 255, "3 对称陷波掩码"),
        (destriped_u8, "4 频域陷波去条纹结果"),
    ]
    if run_inpaint:
        panel_specs.append((repaired_u8, "5 块匹配纹理修补结果"))
        if reference is not None:
            panel_specs.append((
                difference_image,
                "6 修补区 vs 参考差异热力"))
    viz.compose_dashboard(panel_specs, os.path.join(out_dir, "diagnostic_dashboard.png"),
                          main_title=f"织物条纹检测链路诊断总览 - {chain['sample_id']}")

    overall_checks = []
    overall_checks.append({
        "name": "residual_suppression",
        "passed": chain["residual"]["all_suppressed"],
        "detail": chain["residual"]["warnings"] or "各谐波频点残留均低于阈值",
    })
    if run_inpaint:
        overall_checks.append({
            "name": "outside_mask_preserved",
            "passed": preservation.get("exact_pointwise_unchanged", False),
            "detail": f"掩码外改动像素数={preservation.get('changed_pixels_outside')}",
        })
        overall_checks.append({"name": "seam_continuity",
                               "passed": seam_checks["all_passed"],
                               "detail": "; ".join(c["detail"] for c in seam_checks["checks"])})
        if metrics_report:
            overall_checks.extend(metrics_report["checks"])

    report = {
        "sample_id": chain["sample_id"],
        "sample_dir": sample_dir,
        "out_dir": out_dir,
        "config": config.to_dict(),
        "main_peak": chain["analysis_json"]["main_peak"],
        "residual": chain["residual"],
        "mask_report": {k: v for k, v in chain["mask_report"].items()
                        if k not in ("centers",)},
        "inpaint": inpaint_report,
        "metrics": metrics_report,
        "overall_checks": overall_checks,
        "overall_passed": all(c["passed"] for c in overall_checks),
        "artifact_files": sorted(
            f for f in os.listdir(out_dir)
            if os.path.isfile(os.path.join(out_dir, f))),
    }
    save_json(report, os.path.join(out_dir, "pipeline_report.json"))
    _write_markdown(report, os.path.join(out_dir, "report.md"))
    chain["report"] = report
    chain["repaired_u8"] = repaired_u8
    return chain


def _write_markdown(report: Dict, path: str) -> None:
    main = report["main_peak"] or {}
    lines = [
        f"# 样本 {report['sample_id']} 处理报告",
        "",
        f"**总体判定：{'✅ 全部通过' if report['overall_passed'] else '❌ 存在超差/未抑制项'}**",
        "",
        "## 1. 主峰诊断（DFT 幅值谱）",
        "",
        f"- 主峰坐标(fftshift y,x)：`{main.get('shifted_coord_yx')}`；"
        f"对称峰坐标：`{main.get('symmetric_shifted_coord_yx')}`",
        f"- 检出周期：`{main.get('period_px'):.4f}` px；方向角：`{main.get('angle_deg'):.4f}°`",
        f"- 主峰折算幅值：`{main.get('amplitude_gray'):.2f}` gray；谱幅值：`{main.get('spectrum_magnitude'):.0f}`",
        f"- 角度约定：{report['config'].get('size')}px 图像，α 为条纹线相对 x 轴顺时针夹角 [0,180)",
        "",
        "## 2. 陷波掩码",
        "",
        f"- 带宽：{report['config']['notch_bandwidth_bins']} bins；"
        f"谐波阶数：{report['config']['harmonic_orders']}",
        f"- 掩码零频对称误差：{report['mask_report']['mask_symmetry_max_abs_error']:.2e}；"
        f"陷波 bin 数：{report['mask_report']['notch_bin_count']}",
        "",
        "## 3. 去条纹残留",
        "",
    ]
    for check in report["residual"]["checks"]:
        lines.append(
            f"- order={check['order']}：前 {check['residual_amplitude_before_gray']} → "
            f"后 {check['residual_amplitude_after_gray']} gray（阈值 {check['threshold_gray']}，"
            f"抑制 {check['reduction_db']} dB）→ `{check['status']}`")
    lines += ["", "## 4. 修补与接缝", ""]
    inpaint = report.get("inpaint", {})
    if inpaint.get("run"):
        pres = inpaint["outside_preservation"]
        seam = inpaint["seam_metrics"]
        jump = seam["across_seam_jump_gray"]
        ref_jump = seam.get("reference_natural_seam_jump_gray", {})
        lines += [
            f"- 块匹配：{inpaint['info']['blocks_processed']} 块，"
            f"写入 {inpaint['info']['pixels_written']} px，耗时 {inpaint['info']['elapsed_seconds']}s",
            f"- 掩码外逐点不变：`{pres['exact_pointwise_unchanged']}`"
            f"（最大差 {pres['max_abs_diff_outside']}，改动像素 {pres['changed_pixels_outside']}）",
            f"- 跨缝跳变：均值 {jump['mean']} / p95 {jump['p95']} / 最大 {jump['max']} gray；"
            f"参考自然接缝均值 {ref_jump.get('mean')}，比值 {seam.get('seam_jump_ratio_vs_reference')}",
            f"- Sobel 梯度差均值：{seam['sobel_gradient_gap_mean']}",
            "",
            "## 5. 与无条纹参考比对",
            "",
        ]
        metrics = report.get("metrics", {})
        dcr = metrics.get("destriped_vs_reference", {})
        lines += [
            f"- 去条纹 MSE（排除疵点膨胀区）：`{dcr.get('mse')}`，RMSE `{dcr.get('rmse')}`，"
            f"MAE `{dcr.get('mae')}`，PSNR `{10 * np.log10(255.0 ** 2 / max(dcr.get('mse', 1e-12), 1e-12)):.2f} dB`",
            f"- 像素容差 {dcr.get('tolerance_gray')} gray：超差像素 "
            f"{dcr.get('exceed_count')} 个；最大误差 {dcr.get('max_abs_error')}",
        ]
        for item in metrics.get("repair_region_texture", {}).get("items", []):
            mark = "✅" if item["passed"] else "❌"
            lines.append(
                f"- {mark} 修复区统计 `{item['stat']}`：修补 {item['repaired']} vs "
                f"参考 {item['reference']}（{item['criterion']}，差 {item['abs_diff']}）")
        lines += ["", "## 6. 检查项", ""]
        for check in report["overall_checks"]:
            mark = "✅" if check["passed"] else "❌"
            lines.append(f"- {mark} **{check['name']}**：{check['detail']}")
        if any(not c["passed"] for c in report["overall_checks"]):
            lines += ["", "### 超差位置", ""]
            for check in report["overall_checks"]:
                if not check["passed"]:
                    for ex in check.get("exceedances", [])[:10]:
                        lines.append(f"- [{check['name']}] {ex}")
    lines += ["", "## 7. 产物文件", ""]
    for name in report["artifact_files"]:
        lines.append(f"- `{name}`")
    write_text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(write_text)
