from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import KernelConfig
from .diagnostics import ISSUE_LABELS_ZH, build_diagnostics
from .generator import GeneratedSample, generate_all_samples
from .geometry import build_geometry, save_geometry_arrays
from .incremental import verify_event_consistency
from .mapping import build_analytic_baseline, map_panel_with_protection
from .saliency import compute_saliency, heatmap_image
from .seams import compute_panel_seams
from .visualization import (
    annotate_panel_map,
    render_mapping_sheet,
    render_phase_profile_image,
    render_unfolded_overlay,
)


@dataclass
class PipelineResult:
    spec: dict[str, Any]
    config: KernelConfig
    geometry: Any
    saliency: Any
    seams: dict[str, Any]
    panel_maps: dict[str, dict[str, Any]]
    diagnostics: dict[str, Any]
    ground_truth_verification: dict[str, Any] = field(default_factory=dict)


def json_dump(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2,
                  default=lambda obj: obj.tolist() if isinstance(obj, np.ndarray) else str(obj))


def serializable_spec(spec: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in spec.items() if not key.startswith("_")}


def verify_ground_truth(spec: dict[str, Any], result: PipelineResult) -> dict[str, Any]:
    ground_truth = spec.get("ground_truth", {})
    centroid_checks = []
    geometry_centroids = {
        zone["id"]: zone["centroid_unfolded"] for zone in result.geometry.report["protection_zones"]
    }
    for zone_id, truth_center in ground_truth.get("protection_centroid_truth", {}).items():
        actual = geometry_centroids.get(zone_id)
        error = None if actual is None else float(np.linalg.norm(
            np.asarray(actual) - np.asarray(truth_center)
        ))
        centroid_checks.append({
            "zone_id": zone_id,
            "truth": truth_center,
            "parsed": actual,
            "error_px": round(error, 6) if error is not None else None,
            "passed": bool(error is not None and error <= 1e-6),
        })

    baseline_checks = []
    map_index = {
        (center["zone_id"], center["panel_id"]): center
        for panel_map in result.panel_maps.values()
        for center in panel_map["protection_centers"]
    }
    for baseline in ground_truth.get("fold_mapping_baseline", []):
        key = (baseline["zone_id"], baseline["panel_id"])
        actual = map_index.get(key)
        if actual is None:
            baseline_checks.append({**baseline, "passed": False, "reason": "missing mapped center"})
            continue
        expected_error = float(np.linalg.norm(
            np.asarray(actual["analytic_target_center"])
            - np.asarray(baseline["analytic_target_center"])
        ))
        measured_error = float(actual["center_displacement_norm_px"])
        baseline_checks.append({
            "zone_id": baseline["zone_id"],
            "panel_id": baseline["panel_id"],
            "fold_id": baseline["fold_id"],
            "embedded_analytic_target": baseline["analytic_target_center"],
            "kernel_analytic_target": actual["analytic_target_center"],
            "resampled_center": actual["resampled_protection_center"],
            "analytic_recompute_error_px": round(expected_error, 9),
            "measured_vs_analytic_error_px": round(measured_error, 6),
            "tolerance_px": result.config.center_tolerance_px,
            "passed": bool(expected_error <= 1e-6 and measured_error <= result.config.center_tolerance_px),
        })

    phase_checks = []
    phase_by_fold = {item["fold_id"]: item for item in result.diagnostics["phase_results"]}
    for truth in ground_truth.get("phase_truth", []):
        actual = phase_by_fold.get(str(truth["fold_id"]))
        detected = None if actual is None else actual["global_shift_px"]
        error = None if detected is None else abs(float(detected) - float(truth["shift_px"]))
        phase_checks.append({
            "fold_id": truth["fold_id"],
            "expected_shift_px": truth["shift_px"],
            "detected_global_shift_px": detected,
            "error_px": round(error, 6) if error is not None else None,
            "within_detection_tolerance_px": result.config.phase_alignment_px,
            "passed": bool(error is not None and error <= result.config.phase_alignment_px),
        })

    key_checks = []
    for check in result.diagnostics["key_checks"]:
        truth = next((item for item in ground_truth.get("key_anchor_truth", [])
                      if item["id"] == check["anchor_id"]), None)
        mapping_error = None
        if truth is not None:
            mapping_error = float(np.linalg.norm(
                np.asarray(check["detected_source_center"]) - np.asarray(truth["source_center"])
            ))
        key_checks.append({
            "anchor_id": check["anchor_id"],
            "source_detection_error_px": round(mapping_error, 6) if mapping_error is not None else None,
            "placement_offset_norm_px": check["key_to_protection_offset_norm_px"],
            "retention": check["key_pattern_retention"],
            "displacement_flagged": check["key_to_protection_offset_norm_px"]
            > result.config.key_offset_tolerance_px,
        })

    return {
        "protection_centroid_checks": centroid_checks,
        "fold_mapping_baseline_checks": baseline_checks,
        "phase_truth_checks": phase_checks,
        "key_anchor_checks": key_checks,
        "all_passed": bool(
            all(item["passed"] for item in centroid_checks)
            and all(item["passed"] for item in baseline_checks)
            and all(item["passed"] for item in phase_checks)
        ),
    }


def run_pipeline(spec: dict[str, Any], config: KernelConfig) -> PipelineResult:
    if "_pattern" not in spec:
        raise ValueError("run_pipeline requires spec['_pattern'] as an RGB NumPy array")
    geometry = build_geometry(spec)
    saliency = compute_saliency(spec["_pattern"], geometry, config)
    seams = compute_panel_seams(spec, geometry, saliency, config)
    panel_maps = {
        str(panel["id"]): map_panel_with_protection(spec, geometry, spec["_pattern"], panel, config)
        for panel in spec["panels"]
    }
    diagnostics = build_diagnostics(spec, geometry, saliency, seams, panel_maps, config)
    result = PipelineResult(spec=spec, config=config, geometry=geometry,
                            saliency=saliency, seams=seams, panel_maps=panel_maps,
                            diagnostics=diagnostics)
    result.ground_truth_verification = verify_ground_truth(spec, result)
    return result


def write_sample_bundle(sample: GeneratedSample, output_root: Path) -> Path:
    directory = output_root / "samples" / sample.spec["case_id"]
    directory.mkdir(parents=True, exist_ok=True)
    json_dump(directory / "sample.json", serializable_spec(sample.spec))
    Image.fromarray(sample.pattern, mode="RGB").save(directory / "pattern.png")
    save_geometry_arrays(directory / "geometry_arrays.npz",
                         build_geometry(sample.spec))
    return directory


def write_case_outputs(result: PipelineResult, case_directory: Path,
                       event_verifications: list[dict[str, Any]] | None = None) -> None:
    case_directory.mkdir(parents=True, exist_ok=True)
    spec = result.spec
    json_dump(case_directory / "sample.json", serializable_spec(spec))
    Image.fromarray(np.asarray(spec["_pattern"]), mode="RGB").save(case_directory / "pattern.png")
    save_geometry_arrays(case_directory / "geometry_arrays.npz", result.geometry)
    json_dump(case_directory / "geometry.json", result.geometry.report)

    saliency_directory = case_directory / "saliency"
    saliency_directory.mkdir(exist_ok=True)
    heatmap_image(result.saliency.saliency).save(saliency_directory / "saliency_heatmap.png")
    Image.fromarray(np.clip(result.saliency.saliency / 1.4 * 255, 0, 255).astype(np.uint8),
                    mode="L").save(saliency_directory / "saliency_gray.png")
    np.savez_compressed(
        saliency_directory / "saliency_arrays.npz",
        saliency=result.saliency.saliency,
        gradient=result.saliency.gradient,
        gradient_normalized=result.saliency.gradient_normalized,
        boundary_weight=result.saliency.boundary_weight,
        seam_cost=result.saliency.seam_cost,
    )
    json_dump(saliency_directory / "saliency_stats.json", result.saliency.stats)

    json_dump(case_directory / "seams.json", result.seams)
    mapping_metadata = {
        "case_id": spec["case_id"],
        "tolerance_px": result.config.center_tolerance_px,
        "panels": [
            {key: value for key, value in panel_map.items()
             if key not in {"pattern", "source_crop"}}
            for panel_map in result.panel_maps.values()
        ],
    }
    json_dump(case_directory / "mapping.json", mapping_metadata)

    maps_directory = case_directory / "face_drafts"
    maps_directory.mkdir(exist_ok=True)
    for pid, panel_map in result.panel_maps.items():
        Image.fromarray(np.asarray(panel_map["pattern"]), mode="RGB").save(
            maps_directory / f"{pid}_pattern.png"
        )
        Image.fromarray(np.asarray(panel_map["source_crop"]), mode="RGB").save(
            maps_directory / f"{pid}_source_crop.png"
        )
        annotate_panel_map(panel_map, result.diagnostics).save(
            maps_directory / f"{pid}_annotated.png"
        )

    json_dump(case_directory / "diagnostics.json", result.diagnostics)
    phase_directory = case_directory / "phase"
    phase_directory.mkdir(exist_ok=True)
    for phase_result in result.diagnostics["phase_results"]:
        fid = phase_result["fold_id"]
        json_dump(phase_directory / f"{fid}_phase.json", phase_result)
        render_phase_profile_image(phase_result).save(phase_directory / f"{fid}_profile.png")
        profiles = phase_result["profiles"]
        np.savez_compressed(
            phase_directory / f"{fid}_phase.npz",
            u=np.asarray(profiles["u"]),
            profile_a=np.asarray(profiles["profile_a"]),
            profile_b=np.asarray(profiles["profile_b"]),
            aligned_profile_b=np.asarray(profiles["aligned_profile_b"]),
            residual=np.asarray(profiles["residual"]),
        )

    render_unfolded_overlay(result).save(case_directory / "unfolded_overlay.png")
    render_mapping_sheet(result).save(case_directory / "mapping_sheet.png")
    json_dump(case_directory / "ground_truth_verification.json",
              result.ground_truth_verification)
    if event_verifications is not None:
        json_dump(case_directory / "incremental_verification.json", event_verifications)
    write_case_markdown(result, case_directory / "report.md", event_verifications or [])


def write_case_markdown(result: PipelineResult, path: Path,
                        event_verifications: list[dict[str, Any]]) -> None:
    spec = result.spec
    lines = [
        f"# {spec.get('title_zh', spec['case_id'])} 诊断报告",
        "",
        f"- 固定种子：`{spec.get('seed')}`",
        f"- 画布：`{spec['width']}x{spec['height']}`",
        f"- 折线端点全部在展开图内：`{result.geometry.report['all_fold_endpoints_inside']}`",
        f"- DP 接缝全部成功且不穿越保护区：`{result.diagnostics['seam_safety']['all_searches_successful']}`",
        f"- 保护区中心映射容差：`{result.config.center_tolerance_px} px`",
        f"- 嵌入真值核验通过：`{result.ground_truth_verification['all_passed']}`",
        "",
        "## 折面与边界",
    ]
    for panel in result.geometry.report["panels"]:
        panel_id = panel["id"]
        assigned_zones = []
        for zone in result.geometry.report["protection_zones"]:
            for assignment in zone["assigned_panels"]:
                if assignment["panel_id"] == panel_id:
                    assigned_zones.append(
                        f"{zone['id']}({assignment['overlap_pixels']}px)"
                    )
        lines.append(
            f"- `{panel['id']}`：目标 `{panel['target_width']}x{panel['target_height']}`，"
            f"像素面积 {panel['pixel_area']}，边界像素 {panel['boundary_pixel_count']} 个，"
            f"保护区归属 {', '.join(assigned_zones) or '无'}"
        )
    lines.extend(["", "## 问题清单"])
    if not result.diagnostics["issues"]:
        lines.append("- 未发现超差问题。")
    for issue in result.diagnostics["issues"]:
        label = ISSUE_LABELS_ZH.get(issue["category"], issue["category"])
        xy = issue.get("source_xy")
        lines.append(
            f"- `{issue['id']}` **{label}** [{issue['severity']}] "
            f"{issue['message']} 坐标={xy}；建议：{issue.get('recommended_action')}"
        )
    lines.extend(["", "## 调整建议"])
    for menu in result.diagnostics["adjustment_menu"]:
        lines.append(f"- **{menu['title_zh']}**（`{menu['type']}`）：{menu['action']}")
    lines.extend(["", "## 增量重算核验"])
    if not event_verifications:
        lines.append("- 无事件。")
    for verification in event_verifications:
        comparison = verification["comparison"]
        lines.append(
            f"- 事件 `{verification['event']['id']}`：`{comparison['acceptance']}`，"
            f"逐像素/结构完全一致=`{comparison['overall_pixel_and_structure_exact']}`，"
            f"受影响折面={comparison['scope']['panels']}，"
            f"差异像素总数={comparison['panel_comparison']['total_pixel_diff_count']}。"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_all(config: KernelConfig | None = None) -> dict[str, Any]:
    config = config or KernelConfig.load()
    config.output_dir.mkdir(parents=True, exist_ok=True)
    samples = generate_all_samples(config.seed)
    cases: dict[str, dict[str, Any]] = {}
    summary_cases = []

    for case_id, sample in samples.items():
        run_spec = dict(sample.spec)
        run_spec["_pattern"] = sample.pattern
        result = run_pipeline(run_spec, config)
        event_verifications = [
            verify_event_consistency(result, run_spec, event, config)
            for event in sample.spec["deformation_events"]
        ]
        case_directory = config.output_dir / "cases" / case_id
        write_case_outputs(result, case_directory, event_verifications)
        cases[case_id] = {
            "sample": sample,
            "result": result,
            "event_verifications": event_verifications,
            "directory": case_directory,
        }
        summary_cases.append({
            "case_id": case_id,
            "title_zh": sample.spec["title_zh"],
            "directory": str(case_directory.relative_to(config.output_dir.parent)) if False else str(case_directory),
            "all_fold_endpoints_inside": result.geometry.report["all_fold_endpoints_inside"],
            "seam_all_successful": result.diagnostics["seam_safety"]["all_searches_successful"],
            "seam_safety": result.diagnostics["seam_safety"],
            "mapping_all_within_tolerance": all(
                center["within_tolerance"]
                for panel_map in result.panel_maps.values()
                for center in panel_map["protection_centers"]
            ),
            "ground_truth_all_passed": result.ground_truth_verification["all_passed"],
            "issue_counts": result.diagnostics["category_counts"],
            "incremental_all_pass": all(
                item["comparison"]["acceptance"] == "PASS" for item in event_verifications
            ),
            "incremental_events": [
                {"event_id": item["event"]["id"],
                 "acceptance": item["comparison"]["acceptance"],
                 "exact": item["comparison"]["overall_pixel_and_structure_exact"]}
                for item in event_verifications
            ],
        })

    aggregate = {
        "seed": config.seed,
        "output_dir": str(config.output_dir),
        "cases": summary_cases,
        "overall_acceptance": bool(
            all(item["ground_truth_all_passed"]
                and item["mapping_all_within_tolerance"]
                and item["seam_all_successful"]
                and item["incremental_all_pass"]
                and item["all_fold_endpoints_inside"]
                for item in summary_cases)
        ),
    }
    json_dump(config.output_dir / "verification_report.json", aggregate)
    write_summary_markdown(aggregate, config.output_dir / "summary.md")
    json_dump(config.output_dir / "gui_state.json", {
        "seed": config.seed,
        "cases": [
            {"case_id": item["case_id"], "title_zh": item["title_zh"],
             "directory": item["directory"], "issue_counts": item["issue_counts"]}
            for item in summary_cases
        ],
    })
    return {"aggregate": aggregate, "cases": cases, "config": config}


def write_summary_markdown(aggregate: dict[str, Any], path: Path) -> None:
    lines = [
        "# 包装刀模接缝与折叠对位内核 — 验收汇总",
        "",
        f"固定种子：`{aggregate['seed']}`",
        f"总体验收：**{'PASS' if aggregate['overall_acceptance'] else 'FAIL'}**",
        "",
        "| 样本 | 折线边界 | 接缝避让 | 映射容差 | 真值核验 | 增量一致 | 问题计数 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in aggregate["cases"]:
        counts = case["issue_counts"]
        count_text = ", ".join(f"{key}:{value}" for key, value in counts.items() if value) or "无"
        lines.append(
            f"| `{case['case_id']}` | {case['all_fold_endpoints_inside']} | "
            f"{case['seam_all_successful']} | {case['mapping_all_within_tolerance']} | "
            f"{case['ground_truth_all_passed']} | {case['incremental_all_pass']} | {count_text} |"
        )
    lines.extend([
        "",
        "## 复核入口",
        "- 展开叠加图：`outputs/cases/<case_id>/unfolded_overlay.png`",
        "- 逐折面图案稿：`outputs/cases/<case_id>/face_drafts/`",
        "- 显著度图与统计：`outputs/cases/<case_id>/saliency/`",
        "- 接缝路径代价：`outputs/cases/<case_id>/seams.json`",
        "- 对位诊断：`outputs/cases/<case_id>/diagnostics.json`",
        "- 增量比对：`outputs/cases/<case_id>/incremental_verification.json`",
        "- 桌面视图：`python main.py gui`",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_samples_only(config: KernelConfig | None = None) -> list[Path]:
    config = config or KernelConfig.load()
    samples = generate_all_samples(config.seed)
    return [write_sample_bundle(sample, config.output_dir) for sample in samples.values()]
