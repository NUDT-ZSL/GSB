"""单次融合全流程编排：一次计算产出全部数值结果、可视化图层与版本快照。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
from PIL import Image

from .anomalies import evaluate_anomalies
from .anisotropic import smooth_all_weights
from .config import FusionConfig
from .edges import (
    build_deviation_groups,
    deviation_positions_match_mask,
    mask_cross_check,
    measure_segment_offsets,
    segment_comparison_table,
    summarize_records,
)
from .fuse import (
    fuse_rgb_pyramid,
    fuse_scalar_pyramid,
    gated_acoustic_response,
    naive_average_base,
    to_uint8,
)
from .generator import generate_scene
from .pyramid import build_pyramid, exactness_report, reconstruct_from_top
from .report import evaluate_acceptance, write_csv, write_json, write_markdown_report
from .snapshots import SnapshotStore, compare_runs
from .visualize import (
    draw_overlay,
    export_input_assets,
    export_overview,
    save_uint8_png,
    save_weight_png,
)
from .weights import all_levels_contribution, compute_all_weights


@dataclass
class RunResult:
    run_dir: Path
    config: FusionConfig
    acceptance: Dict[str, Any]
    metrics: Dict[str, Any]
    paths: Dict[str, Path] = field(default_factory=dict)
    scene: Any = None

    @property
    def passed(self) -> bool:
        return bool(self.acceptance["passed"])


def run_pipeline(
    config: Optional[FusionConfig] = None,
    *,
    snapshots_root: Optional[str] = None,
    verbose: bool = True,
) -> RunResult:
    config = config or FusionConfig()
    if snapshots_root is not None:
        config = config.with_overrides(snapshots_root=snapshots_root)
    store = SnapshotStore(config.snapshots_root)
    run_dir = store.create_run_dir(config)
    reports_dir = run_dir / "reports"
    outputs_dir = run_dir / "outputs"
    weights_dir = run_dir / "weights"
    source_dir = run_dir / "pyramid_source"
    fused_dir = run_dir / "pyramid_fused"

    def log(message: str) -> None:
        if verbose:
            print(message, flush=True)

    log(f"[1/8] 固定种子生成场景 seed={config.seed} size={config.size} ...")
    scene = generate_scene(config.seed, config.size, config.pyramid_levels,
                          anomaly_bump_scale=config.anomaly_bump_scale)
    config.to_json(run_dir / "params.json")
    write_json(run_dir / "inputs" / "scene_meta.json", scene.meta_dict())
    input_paths = export_input_assets(scene, run_dir)

    log("[2/8] 构建可见光 / 声学伪彩 / 声学强度场拉普拉斯金字塔 ...")
    vis_approx, vis_details = build_pyramid(scene.visible, config.pyramid_levels)
    acrgb_approx, acrgb_details = build_pyramid(scene.acoustic_rgb.astype(np.float64) / 255.0,
                                                 config.pyramid_levels)
    int_approx, int_details = build_pyramid(scene.acoustic_intensity, config.pyramid_levels)
    exactness = exactness_report(vis_approx, vis_details)
    exactness_rgb = exactness_report(acrgb_approx, acrgb_details)
    exactness_int = exactness_report(int_approx, int_details)
    exactness["acoustic_rgb"] = exactness_rgb
    exactness["acoustic_intensity"] = exactness_int
    exactness["all_levels_exact"] = bool(
        exactness["all_levels_exact"]
        and exactness_rgb["all_levels_exact"]
        and exactness_int["all_levels_exact"]
    )
    exactness["full_reconstruction_max_abs_error"] = max(
        exactness["full_reconstruction_max_abs_error"],
        exactness_rgb["full_reconstruction_max_abs_error"],
        exactness_int["full_reconstruction_max_abs_error"],
    )

    for level in range(config.pyramid_levels):
        np.save(source_dir / f"visible_approx_l{level}.npy", vis_approx[level])
        np.save(source_dir / f"visible_detail_l{level}.npy", vis_details[level])
        np.save(source_dir / f"acoustic_rgb_approx_l{level}.npy", acrgb_approx[level])
        np.save(source_dir / f"acoustic_rgb_detail_l{level}.npy", acrgb_details[level])
        np.save(source_dir / f"intensity_approx_l{level}.npy", int_approx[level])
        np.save(source_dir / f"intensity_detail_l{level}.npy", int_details[level])
    top_level = config.pyramid_levels
    np.save(source_dir / f"visible_approx_top_l{top_level}.npy", vis_approx[top_level])
    np.save(source_dir / f"acoustic_rgb_approx_top_l{top_level}.npy", acrgb_approx[top_level])
    np.save(source_dir / f"intensity_approx_top_l{top_level}.npy", int_approx[top_level])

    actual_sizes = {str(level): list(vis_approx[level].shape[:2]) for level in range(top_level + 1)}
    sizes_match = all(
        tuple(vis_approx[level].shape[:2]) == scene.expected_pyramid_sizes[level]
        and tuple(acrgb_approx[level].shape[:2]) == scene.expected_pyramid_sizes[level]
        and tuple(int_approx[level].shape[:2]) == scene.expected_pyramid_sizes[level]
        for level in range(top_level + 1)
    )
    write_json(run_dir / "pyramid_meta.json", {
        "kernel": "burt5 [1,4,6,4,1]/16 with 2x expand kernel",
        "boundary": config.boundary,
        "expected_sizes": {str(k): list(v) for k, v in scene.expected_pyramid_sizes.items()},
        "actual_sizes": actual_sizes,
        "sizes_match": sizes_match,
        "exactness": exactness,
    })
    log(f"      重构最大误差 {exactness['full_reconstruction_max_abs_error']:.2e}；尺寸一致={sizes_match}")

    log("[3/8] 逐级求解局部统计联合权重并统计贡献占比 ...")
    weights_raw, _weight_diag = compute_all_weights(vis_approx, int_approx, config)
    contribution_raw = all_levels_contribution(weights_raw)

    log("[4/8] 结构张量主方向各向异性平滑权重 ...")
    weights_smooth, tensors = smooth_all_weights(weights_raw, config)
    contribution_smooth = all_levels_contribution(weights_smooth)
    contribution_rows = {"raw": contribution_raw, "smooth": contribution_smooth}
    contribution_csv = [
        {"stage": stage, **row}
        for stage, rows in contribution_rows.items() for row in rows
    ]
    write_csv(reports_dir / "contribution_stats.csv", contribution_csv)
    write_json(reports_dir / "contribution_stats.json", contribution_rows)
    contribution_max_err = max(
        max(row["share_vs_sum_err"], row["share_sum_err"], row["normalization_max_err"])
        for rows in contribution_rows.values() for row in rows
    )

    for level in range(top_level + 1):
        np.save(weights_dir / f"weight_acoustic_raw_l{level}.npy", weights_raw[level])
        np.save(weights_dir / f"weight_acoustic_smooth_l{level}.npy", weights_smooth[level])
        save_weight_png(weights_raw[level], weights_dir / f"weight_raw_l{level}.png")
        save_weight_png(weights_smooth[level], weights_dir / f"weight_smooth_l{level}.png")
    np.save(weights_dir / "structure_tensor_orientation_l0.npy", tensors[0].orientation_deg)
    np.save(weights_dir / "structure_tensor_coherence_l0.npy", tensors[0].coherence)
    save_weight_png(weights_smooth[0], outputs_dir / "weight_map_l0.png")

    log("[5/8] 用平滑权重逐级重构融合底图（含原始权重/朴素平均对照）...")
    fused_smooth_rgb, fused_details_smooth, fused_top_smooth = fuse_rgb_pyramid(
        vis_approx, vis_details, acrgb_approx, acrgb_details, weights_smooth
    )
    fused_raw_rgb, _fused_details_raw, _fused_top_raw = fuse_rgb_pyramid(
        vis_approx, vis_details, acrgb_approx, acrgb_details, weights_raw
    )
    fused_scalar, fused_scalar_details, fused_scalar_top = fuse_scalar_pyramid(
        vis_approx, vis_details, int_approx, int_details, weights_smooth
    )
    fused_acoustic_response = gated_acoustic_response(int_approx, int_details, weights_smooth)
    naive_rgb = naive_average_base(scene.visible, scene.acoustic_rgb)
    naive_scalar = np.clip(0.5 * scene.visible + 0.5 * scene.acoustic_intensity, 0.0, 1.0)

    np.save(outputs_dir / "fused_base.npy", fused_smooth_rgb)
    save_uint8_png(to_uint8(fused_smooth_rgb), outputs_dir / "fused_base.png")
    np.save(outputs_dir / "fused_raw_base.npy", fused_raw_rgb)
    save_uint8_png(to_uint8(fused_raw_rgb), outputs_dir / "fused_raw_base.png")
    save_uint8_png(to_uint8(naive_rgb), outputs_dir / "naive_average.png")
    np.save(outputs_dir / "fused_scalar_response.npy", fused_scalar)
    np.save(outputs_dir / "fused_acoustic_response.npy", fused_acoustic_response)
    for level in range(config.pyramid_levels):
        np.save(fused_dir / f"fused_rgb_detail_l{level}.npy", fused_details_smooth[level])
    np.save(fused_dir / "fused_rgb_approx_top.npy", fused_top_smooth)
    np.save(fused_dir / "fused_scalar_detail_l0.npy", fused_scalar_details[0])
    np.save(fused_dir / "fused_scalar_approx_top.npy", fused_scalar_top)

    # 快照内融合金字塔可自行重构回底图（与 outputs/fused_base.npy 同源）
    rebuilt_from_snapshot_layers = reconstruct_from_top(fused_top_smooth, fused_details_smooth)
    layer_rebuild_err = float(np.max(np.abs(np.clip(rebuilt_from_snapshot_layers, 0, 1)
                                            - fused_smooth_rgb)))

    log("[6/8] 边缘偏移对照、偏差清单与掩码一致性核对 ...")
    from .edges import edge_response_from_rgb
    responses = {
        "naive_avg": edge_response_from_rgb(naive_rgb, config.edge_response_sigma),
        "raw_weights": edge_response_from_rgb(fused_raw_rgb, config.edge_response_sigma),
        "smooth_weights": edge_response_from_rgb(fused_smooth_rgb, config.edge_response_sigma),
    }
    records_by_variant = {
        variant: measure_segment_offsets(scene.edge_segments, response, config, variant)
        for variant, response in responses.items()
    }
    all_point_rows = [record for records in records_by_variant.values() for record in records]
    write_csv(reports_dir / "edge_offsets_all_points.csv", all_point_rows)

    segment_table = segment_comparison_table(scene.edge_segments, records_by_variant, config)
    write_csv(reports_dir / "edge_offset_by_segment.csv", segment_table)

    smooth_records = records_by_variant["smooth_weights"]
    smooth_summary = summarize_records(smooth_records)
    raw_summary = summarize_records(records_by_variant["raw_weights"])
    naive_summary = summarize_records(records_by_variant["naive_avg"])

    deviation_list, deviation_groups = build_deviation_groups(smooth_records, config)
    write_csv(reports_dir / "edge_deviation_list.csv", deviation_list)
    write_json(reports_dir / "edge_deviation_groups.json", deviation_groups)

    position_check = deviation_positions_match_mask(
        deviation_list, scene.edge_mask, config.deviation_anchor_match_tol
    )
    mask_check = mask_cross_check(fused_smooth_rgb, scene.edge_mask,
                                  scene.edge_segments, config)
    write_json(reports_dir / "mask_cross_check.json", mask_check)
    write_json(reports_dir / "edge_deviation_list.json", {
        "position_check": position_check,
        "group_rows": deviation_groups["group_rows"],
        "records": deviation_list,
    })
    log(f"      平滑后边缘平均偏移 {smooth_summary.get('mean_abs_offset_px', 0):.3f} px "
        f"(朴素 {naive_summary.get('mean_abs_offset_px', 0):.3f}, "
        f"原始权重 {raw_summary.get('mean_abs_offset_px', 0):.3f})；"
        f"偏差清单 {len(deviation_list)} 点，掩码超差 {mask_check['mask_deviation_count']} 点")

    log("[7/8] 声学异常区域保留率评估 ...")
    anomaly_report = evaluate_anomalies(
        scene.anomaly_regions, scene.acoustic_intensity, fused_acoustic_response,
        naive_scalar, weights_smooth[0], config, structure_mask=scene.edge_mask,
    )
    write_csv(reports_dir / "anomaly_retention.csv", anomaly_report["regions"])
    write_json(reports_dir / "anomaly_retention.json", anomaly_report)
    log("      逐区域保留率: " + ", ".join(
        f"{row['region_id']}={row['retention_rate']:.3f}" for row in anomaly_report["regions"]
    ))

    log("[8/8] 导出同源可视化图层、验收判定与快照 ...")
    draw_overlay(
        fused_smooth_rgb, weights_smooth[0], deviation_list, scene.edge_mask,
        outputs_dir / "overlay_combined.png", scale=2, show_weight=True,
        show_deviations=True, title="Fused base + acoustic weight + edge deviations",
    )
    draw_overlay(
        fused_smooth_rgb, weights_smooth[0], deviation_list, scene.edge_mask,
        outputs_dir / "overlay_weight.png", scale=2, show_weight=True, show_deviations=False,
        title="Acoustic weight layer on fused base",
    )
    draw_overlay(
        fused_smooth_rgb, None, deviation_list, scene.edge_mask,
        outputs_dir / "overlay_deviations.png", scale=2, show_weight=False,
        show_deviations=True, title="Edge deviation positions vs annotation",
    )
    draw_overlay(
        fused_smooth_rgb, weights_smooth[0], deviation_list, scene.edge_mask,
        outputs_dir / "overlay_combined_1x.png", scale=1, show_weight=True,
        show_deviations=True,
    )
    export_overview(
        scene.visible, scene.acoustic_rgb, naive_rgb, fused_raw_rgb, fused_smooth_rgb,
        weights_smooth[0], outputs_dir / "overview_comparison.png",
    )

    # 生成器可重复性独立复核
    scene_repeat = generate_scene(config.seed, config.size, config.pyramid_levels,
                                 anomaly_bump_scale=config.anomaly_bump_scale)
    reproducible = all(np.array_equal(getattr(scene, name), getattr(scene_repeat, name))
                      for name in ("visible", "acoustic_rgb", "acoustic_intensity",
                                   "edge_mask", "anomaly_mask"))
    # 底图 PNG 与同次融合数组一致性
    reloaded_png = np.asarray(Image.open(outputs_dir / "fused_base.png").convert("RGB"))
    png_matches = bool(np.array_equal(reloaded_png, to_uint8(fused_smooth_rgb)))

    evidence = {
        "pyramid_exactness": exactness,
        "sizes_match_generator": sizes_match,
        "actual_sizes": actual_sizes,
        "contribution_rows": contribution_rows,
        "contribution_max_err": contribution_max_err,
        "edge_naive_summary": naive_summary,
        "edge_raw_summary": raw_summary,
        "edge_smooth_summary": smooth_summary,
        "segment_table": segment_table,
        "deviation_groups": deviation_groups,
        "deviation_position_check": position_check,
        "mask_cross_check": mask_check,
        "anomaly_report": anomaly_report,
        "generator_reproducible": reproducible,
        "png_matches_fusion": png_matches,
        "layer_rebuild_max_err": layer_rebuild_err,
    }
    acceptance = evaluate_acceptance(config, evidence)
    write_json(reports_dir / "acceptance_report.json", acceptance)

    metrics = {
        "run_id": run_dir.name,
        "param_version": config.param_version,
        "seed": config.seed,
        "pyramid_exactness": {
            "full_reconstruction_max_abs_error":
                exactness["full_reconstruction_max_abs_error"],
            "all_levels_exact": exactness["all_levels_exact"],
        },
        "sizes_match_generator": sizes_match,
        "contribution_max_err": contribution_max_err,
        "layer_rebuild_max_err": layer_rebuild_err,
        "generator_reproducible": reproducible,
        "png_matches_fusion": png_matches,
        "edge_naive": naive_summary,
        "edge_raw": raw_summary,
        "edge_smooth": smooth_summary,
        "segment_table": segment_table,
        "deviation_position_check": position_check,
        "mask_cross_check": {
            key: value for key, value in mask_check.items() if key != "mask_deviations"
        },
        "anomaly": anomaly_report,
        "acceptance_passed": acceptance["passed"],
        "acceptance_checks": acceptance["checks"],
    }
    write_json(reports_dir / "metrics.json", metrics)

    previous = store.previous_run(run_dir)
    comparison: Optional[Dict[str, Any]] = None
    if previous is not None:
        comparison = compare_runs(store, previous, run_dir,
                                  current_param_version=config.param_version)
        write_json(reports_dir / "previous_comparison.json", comparison)
        log(f"      已与上一轮快照 {previous.name} 比较 -> previous_comparison.json")

    write_markdown_report(run_dir / "reports" / "pipeline_report.md", config, evidence,
                          acceptance, comparison)
    manifest = store.write_manifest(
        run_dir, config, acceptance_passed=acceptance["passed"],
        extra={"metrics_summary": {
            "edge_smooth_mean_abs_px": smooth_summary.get("mean_abs_offset_px"),
            "anomaly_mean_retention": anomaly_report["mean_retention"],
            "mask_deviation_count": mask_check["mask_deviation_count"],
        }},
    )

    paths = {
        "run_dir": run_dir,
        "manifest": run_dir / "manifest.json",
        "report_md": run_dir / "reports" / "pipeline_report.md",
        "acceptance": reports_dir / "acceptance_report.json",
        "metrics": reports_dir / "metrics.json",
        "fused_base_png": outputs_dir / "fused_base.png",
        "overlay_combined": outputs_dir / "overlay_combined.png",
        "overlay_deviations": outputs_dir / "overlay_deviations.png",
        "overlay_weight": outputs_dir / "overlay_weight.png",
        "overview": outputs_dir / "overview_comparison.png",
        "weight_map_l0": outputs_dir / "weight_map_l0.png",
        "edge_offsets_csv": reports_dir / "edge_offsets_all_points.csv",
        "segment_csv": reports_dir / "edge_offset_by_segment.csv",
        "deviation_csv": reports_dir / "edge_deviation_list.csv",
        "anomaly_csv": reports_dir / "anomaly_retention.csv",
        "contribution_csv": reports_dir / "contribution_stats.csv",
    }

    log("")
    log(f"快照目录: {run_dir}")
    log(f"参数版本: {config.param_version}")
    log(f"验收: {acceptance['passed_count']}/{acceptance['total_count']} 项通过 -> "
        f"{'PASS' if acceptance['passed'] else 'FAIL'}")
    for check in acceptance["checks"]:
        log(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['name']}")
    return RunResult(run_dir=run_dir, config=config, acceptance=acceptance,
                     metrics=metrics, paths=paths, scene=scene)
