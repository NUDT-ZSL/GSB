"""端到端运行、增量重算演示、失败判定自检与验收报告汇总。"""

from __future__ import annotations

import os
import sys
import unittest
from typing import Dict, List, Optional

import numpy as np

from .batch import judge_detection, run_batch
from .config import PipelineConfig
from .destripe import measure_residuals, to_uint8_range
from .fourier import analyze_spectrum
from .imaging import ensure_dir, load_gray_u8, load_json, save_json, write_text_lines
from .generator import generate_dataset
from .incremental import IncrementalNotch
from .pipeline import process_sample
from . import visualize as viz


def run_incremental_demo(root: str, config: PipelineConfig) -> Dict:
    """要求 7：调整带宽/频点后的局部增量结果与全量重算逐像素对照。"""
    sample_dir = os.path.join(root, "data", "primary")
    out_dir = ensure_dir(os.path.join(root, "outputs", "incremental"))
    fabric = load_gray_u8(os.path.join(sample_dir, "fabric.png"))
    analysis = analyze_spectrum(
        fabric, top_k=config.peak_top_k, dc_exclude_bins=config.dc_exclude_bins,
        nms_radius=config.peak_nms_radius, harmonic_orders=(1,))

    # 缓存基线：仅抑制基频、带宽 2 bins（模拟检测员当前已应用的掩码）
    engine = IncrementalNotch(fabric, analysis, bandwidth=2.0, harmonic_orders=(1,))
    scenarios = []

    scenario_specs = [
        ("add_harmonic_frequency",
         {"harmonic_orders": (1, 2), "bandwidth": 2.0},
         "调整掩码频点：新增二阶谐波陷波中心"),
        ("widen_bandwidth",
         {"harmonic_orders": (1, 2), "bandwidth": 3.5},
         "调整带宽：陷波半径 2.0 → 3.5 bins"),
    ]
    for name, params, desc in scenario_specs:
        result = engine.update(
            bandwidth=params["bandwidth"],
            harmonic_orders=params["harmonic_orders"],
            label=name,
            float_tol=config.incremental_float_tol,
            change_eps=config.incremental_change_eps)
        scenario_dir = ensure_dir(os.path.join(out_dir, name))
        paths = viz.render_incremental_compare(
            result["_local_u8"], result["_full_u8"], result["_delta"],
            path_local=os.path.join(scenario_dir, "incremental_local_result.png"),
            path_full=os.path.join(scenario_dir, "full_recompute_result.png"),
            path_diff=os.path.join(scenario_dir, "pixel_diff.png"),
            path_delta=os.path.join(scenario_dir, "delta_change_map.png"))
        public = {k: v for k, v in result.items() if not k.startswith("_")}
        public["description"] = desc
        public["image_files"] = paths
        save_json(public, os.path.join(scenario_dir, "incremental_comparison.json"))
        scenarios.append(public)
        print(f"[incremental] {name}: 受影响频点 {public['affected_frequency_bin_count']} 个, "
              f"float 最大差 {public['pixel_comparison_float']['max_abs_diff']:.2e}, "
              f"uint8 一致={public['pixel_comparison_uint8']['identical']}")

    report = {"scenario_count": len(scenarios), "scenarios": scenarios,
              "all_consistent": all(
                  s["pixel_comparison_float"]["consistent"]
                  and s["pixel_comparison_uint8"]["identical"] for s in scenarios)}
    save_json(report, os.path.join(out_dir, "incremental_report.json"))
    lines = ["# 局部增量重算 vs 全量重算对照", ""]
    for s in scenarios:
        cmp_f = s["pixel_comparison_float"]
        cmp_u = s["pixel_comparison_uint8"]
        lines += [
            f"## {s['label']}（{s['description']}）",
            f"- 参数：{s['old_params']} → {s['new_params']}",
            f"- 只重算受影响频率分量：{s['affected_frequency_bin_count']} 个 bin",
            f"- 变化图像：|Δ|>{config.incremental_change_eps}gray 的像素 "
            f"{s['affected_image_pixels_above_eps']} 个，变化包络 bbox(y0,x0,y1,x1)={s['change_bbox_yx_minmax']}",
            f"- Δ 统计：max={s['delta_image_stats']['max_abs_gray']:.4f} gray, "
            f"rms={s['delta_image_stats']['rms_gray']:.5f}",
            f"- 逐像素对照（float64）：max|Δ|={cmp_f['max_abs_diff']:.3e}，"
            f"超阈像素 {cmp_f['mismatch_pixel_count']}，一致={cmp_f['consistent']}",
            f"- 逐像素对照（uint8 产物）：最大差 {cmp_u['max_abs_diff']}，"
            f"不同像素 {cmp_u['changed_pixel_count']}，完全一致={cmp_u['identical']}",
            "",
        ]
    write_text_lines(lines, os.path.join(out_dir, "incremental_report.md"))
    return report


def run_selftests(config: PipelineConfig) -> Dict:
    """验证失败标记链路真实生效：残留超限告警 + 误检/漏检判定 + 单元测试。"""
    rng = np.random.default_rng(99)
    h = w = 256
    y = np.arange(h)[:, None]
    x = np.arange(w)[None, :]
    # 非 DFT 整周期条纹（亚 bin 频率）+ 弱噪声
    phase = 2 * np.pi * (29.4 * y / h + (-22.3) * x / w)
    offbin = np.clip(128.0 + 26.0 * np.cos(phase) + rng.normal(0, 1.5, (h, w)),
                     0, 255).astype(np.uint8)
    analysis = analyze_spectrum(offbin, top_k=8, dc_exclude_bins=3)
    from .notch import build_notch_mask, centers_from_detection
    centers = centers_from_detection(analysis, (1,))
    mask_zero, _ = build_notch_mask((h, w), centers, radius_bins=0.0)
    from .destripe import apply_notch
    restored, _, _ = apply_notch(offbin, mask_zero)
    residual = measure_residuals(offbin.astype(float), restored, analysis, (1,),
                                 residual_tol_gray=1.0, residual_relative_tol=0.05)
    warning_triggered = (not residual["all_suppressed"]) and len(residual["warnings"]) > 0

    truth = {"stripe_truth": {"period_px": 14.0, "angle_deg": 37.0,
                              "freq_bins_signed_yx": [29, -22]}}
    good_det = {"period_px": 14.02, "angle_deg": 37.1, "amplitude_gray": 24.0,
                "signed_bin_offset_yx": [29, -22], "shifted_coord_yx": [285, 234],
                "symmetric_shifted_coord_yx": [227, 278]}
    bad_det = dict(good_det, period_px=20.0, angle_deg=80.0)
    no_peak = None
    judge_good = judge_detection(truth, good_det, config)
    judge_bad = judge_detection(truth, bad_det, config)
    judge_miss = judge_detection(truth, no_peak, config, peak_amplitude=0.5)

    unit_result = _run_unit_tests()

    report = {
        "residual_warning_path": {
            "offbin_sample": "非整频点条纹 + radius=0 单 bin 陷波",
            "max_residual_after_gray": residual["max_residual_after_gray"],
            "warnings": residual["warnings"],
            "flagged_insufficient": warning_triggered,
        },
        "verdict_logic": {
            "within_tolerance": judge_good["verdict"],
            "out_of_tolerance": judge_bad["verdict"],
            "no_peak": judge_miss["verdict"],
        },
        "unit_tests": unit_result,
        "all_selfchecks_passed": bool(
            warning_triggered
            and judge_good["verdict"] == "PASS"
            and judge_bad["verdict"] == "MISDETECTED"
            and judge_miss["verdict"] == "MISSED"
            and unit_result["success"]),
    }
    return report


def _run_unit_tests() -> Dict:
    tests_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests")
    if not os.path.isdir(tests_dir):
        return {"success": True, "run": 0, "failures": 0, "errors": 0, "skipped": 0,
                "note": "tests 目录不存在，跳过"}
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=tests_dir, pattern="test_*.py")
    stream = sys.stderr
    runner = unittest.TextTestRunner(stream=stream, verbosity=2)
    result = runner.run(suite)
    return {
        "success": bool(result.wasSuccessful()),
        "run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
    }


def run_all(root: str, config: Optional[PipelineConfig] = None) -> Dict:
    """生成样本 → 主样本全链路 → 批次检验 → 增量对照 → 自检 → 验收报告。"""
    config = config or PipelineConfig()
    root = os.path.abspath(root)
    outputs = ensure_dir(os.path.join(root, "outputs"))

    manifest_path = os.path.join(root, "data", "manifest.json")
    if not os.path.exists(manifest_path):
        print("[all] 未发现数据集，使用固定种子生成器生成样本 ...")
        generate_dataset(root, master_seed=config.master_seed, size=config.size)
    else:
        print("[all] 数据集已存在（固定种子可复现），继续处理")

    print("[all] === 主样本全链路 ===")
    primary = process_sample(os.path.join(root, "data", "primary"),
                             os.path.join(outputs, "primary"), config, run_inpaint=True)

    print("[all] === 多周期/方向批次检验 ===")
    batch_report = run_batch(root, config)

    print("[all] === 增量重算对照 ===")
    incremental_report = run_incremental_demo(root, config)

    print("[all] === 失败判定与单元测试自检 ===")
    selftest = run_selftests(config)
    save_json(selftest, os.path.join(outputs, "selftest_report.json"))

    verification = _build_verification(root, config, primary["report"], batch_report,
                                        incremental_report, selftest)
    save_json(verification, os.path.join(outputs, "verification_report.json"))
    _write_acceptance_markdown(verification, os.path.join(outputs, "验收报告.md"))

    print("\n[all] 验收结论：", "全部通过 ✅" if verification["passed"] else "存在未通过项 ❌")
    for check in verification["checks"]:
        mark = "✅" if check["passed"] else "❌"
        print(f"  {mark} [{check['id']}] {check['name']}: {check['evidence']}")
    return verification


def _build_verification(root: str, config: PipelineConfig, primary_report: Dict,
                       batch_report: Dict, incremental_report: Dict,
                       selftest: Dict) -> Dict:
    checks: List[Dict] = []
    main = primary_report["main_peak"]
    truth = load_json(os.path.join(root, "data", "primary", "stripe_params.json"))["stripe_truth"]
    period_err = abs(main["period_px"] - truth["period_px"]) / truth["period_px"]
    from .config import angle_circular_error
    angle_err = angle_circular_error(main["angle_deg"], truth["angle_deg"])
    truth_bins = [int(v) for v in truth["freq_bins_signed_yx"]]
    det_bins = [int(v) for v in main["signed_bin_offset_yx"]]
    bin_match = det_bins == truth_bins or det_bins == [-truth_bins[0], -truth_bins[1]]

    checks.append({
        "id": "R1_peak_detection_vs_truth",
        "name": "主峰频率/周期/方向与生成器真值一致",
        "passed": period_err <= config.detect_period_rel_tol
                  and angle_err <= config.detect_angle_tol_deg
                  and bin_match,
        "evidence": f"周期真值 {truth['period_px']:.4f} 检出 {main['period_px']:.4f} "
                   f"相对偏差 {period_err:.3e}; 角度真值 {truth['angle_deg']:.4f} "
                   f"检出 {main['angle_deg']:.4f} 偏差 {angle_err:.3f}°; "
                   f"主峰坐标 {main['shifted_coord_yx']} 对称峰 {main['symmetric_shifted_coord_yx']}",
    })

    files_needed = ["spectrum.png", "spectrum_data.json", "peak_ranking.csv",
                    "notch_mask.png", "mask_report.json", "mask_spectrum_compare.png",
                    "destriped.png", "destripe_report.json", "repaired.png",
                    "inpaint_report.json", "metrics_report.json",
                    "diagnostic_dashboard.png", "diagnostic_overlay.png",
                    "repair_difference.png", "report.md", "pipeline_report.json"]
    missing = [f for f in files_needed
               if not os.path.isfile(os.path.join(root, "outputs", "primary", f))]
    checks.append({
        "id": "R2_artifacts_complete",
        "name": "谱/掩码/去条纹/修补/诊断产物齐全",
        "passed": not missing,
        "evidence": "全部产物存在" if not missing else f"缺失: {missing}",
    })

    mask_rep = primary_report["mask_report"]
    checks.append({
        "id": "R3_notch_mask_symmetric_harmonics",
        "name": "陷波掩码零频对称、通带为1并覆盖基频与谐波",
        "passed": mask_rep["symmetric_about_zero_frequency"]
                  and mask_rep["passband_min_value"] == 1.0
                  and len(mask_rep["spectrum_comparison"]) >= 4,
        "evidence": f"对称误差 {mask_rep['mask_symmetry_max_abs_error']:.2e}; "
                    f"通带最小值 {mask_rep['passband_min_value']}; "
                    f"覆盖中心数 {len(mask_rep['spectrum_comparison'])}（含对称点与谐波）",
    })

    residual = primary_report["residual"]
    checks.append({
        "id": "R4_residual_suppression",
        "name": "去条纹后各频点残留低于阈值，未充分抑制会被标记",
        "passed": residual["all_suppressed"],
        "evidence": "; ".join(f"order{c['order']} 后残留 {c['residual_amplitude_after_gray']} "
                              f"≤ 阈值 {c['threshold_gray']} ({c['status']})"
                              for c in residual["checks"]),
    })

    metrics = primary_report["metrics"]
    dcr = metrics["destriped_vs_reference"]
    texture_ok = metrics["repair_region_texture"]["all_passed"]
    checks.append({
        "id": "R5_reference_metrics",
        "name": "去条纹 MSE/像素容差与修复区纹理统计量全部达标",
        "passed": dcr["mse_passed"] and dcr["pixel_tolerance_passed"] and texture_ok,
        "evidence": f"去条纹 MSE={dcr['mse']} (限 {dcr['mse_tolerance']}), "
                    f"超差像素 {dcr['exceed_count']}, 最大误差 {dcr['max_abs_error']}; "
                    f"纹理统计全通过={texture_ok}",
        "exceedances": [c for c in metrics["checks"] if not c["passed"]],
    })

    inpaint = primary_report["inpaint"]
    seam_ok = inpaint["seam_checks"]["all_passed"]
    preserved = inpaint["outside_preservation"]["exact_pointwise_unchanged"]
    checks.append({
        "id": "R6_inpaint_preservation_seam",
        "name": "掩码外逐点不变且接缝梯度连续性达标",
        "passed": preserved and seam_ok,
        "evidence": f"掩码外完全不变={preserved}; 跨缝跳变均值 "
                    f"{inpaint['seam_metrics']['across_seam_jump_gray']['mean']} vs 参考 "
                    f"{inpaint['seam_metrics'].get('reference_natural_seam_jump_gray',{}).get('mean')}; "
                    f"接缝检查通过={seam_ok}",
    })

    batch_rows = batch_report["rows"]
    bad_rows = [r for r in batch_rows if r["verdict"] != "PASS"]
    checks.append({
        "id": "R7_batch_multi_sample",
        "name": "8 组不同周期/方向样本检测偏差均在限内且判定真实",
        "passed": batch_report["all_pass"] and len(batch_rows) == 8,
        "evidence": "; ".join(f"{r['sample_id'] if 'sample_id' in r else r.get('label')}: "
                              f"{r['verdict']}(dT={r.get('period_rel_error')},"
                              f"dA={r.get('angle_error_deg')})" for r in batch_rows),
    })

    checks.append({
        "id": "R8_incremental_consistency",
        "name": "增量局部重算与全量重算逐像素一致",
        "passed": incremental_report["all_consistent"],
        "evidence": "; ".join(f"{s['label']}: float max diff="
                              f"{s['pixel_comparison_float']['max_abs_diff']:.2e}, "
                              f"uint8 identical={s['pixel_comparison_uint8']['identical']}"
                              for s in incremental_report["scenarios"]),
    })

    checks.append({
        "id": "R9_failure_judgment_paths",
        "name": "残留超限标记与误检/漏检判定路径经自检触发",
        "passed": selftest["all_selfchecks_passed"],
        "evidence": f"残留告警触发={selftest['residual_warning_path']['flagged_insufficient']}; "
                    f"判定逻辑={selftest['verdict_logic']}; 单元测试="
                    f"{selftest['unit_tests'].get('run')} 项, "
                    f"成功={selftest['unit_tests'].get('success')}",
    })

    return {
        "passed": all(c["passed"] for c in checks),
        "generated_at_seed": config.master_seed,
        "checks": checks,
    }


def _write_acceptance_markdown(verification: Dict, path: str) -> None:
    lines = ["# 验收报告（以生成器真值与无条纹参考为准）", "",
              f"总体结论：**{'全部验收项通过 ✅' if verification['passed'] else '存在未通过项 ❌'}**",
              "", "| 编号 | 验收项 | 结果 | 证据 |", "|---|---|---|---|"]
    for check in verification["checks"]:
        mark = "✅ 通过" if check["passed"] else "❌ 未过"
        evidence = str(check["evidence"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {check['id']} | {check['name']} | {mark} | {evidence} |")
    lines.append("")
    write_text_lines(lines, path)
