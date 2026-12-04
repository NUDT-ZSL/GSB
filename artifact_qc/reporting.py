from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np

from .io_utils import array_sha256, load_array, save_array, write_json
from .metrics import BAND_ORDER, METRIC_ARRAY_NAMES


OUTPUT_METRIC_NAMES = METRIC_ARRAY_NAMES + ("pixel_exposure_deviation",)
BOOL_TEXT = {True: "true", False: "false"}


def _float_text(value: Any, digits: int = 9) -> str:
    if isinstance(value, (bool, np.bool_)):
        return BOOL_TEXT[bool(value)]
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        return f"{float(value):.{digits}f}"
    if value is None:
        return ""
    return str(value)


def _write_csv(
    path: Path,
    fieldnames: list[str],
    rows: Iterable[Mapping[str, Any]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=fieldnames,
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _float_text(row.get(key)) for key in fieldnames})


def _exposure_map(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {item["band"]: item for item in manifest["exposures"]}


def _completed_state_regions(state: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [
        state["regions"][region_id]
        for region_id in state["region_order"]
        if region_id in state["regions"]
    ]


def _score_row(
    region: Mapping[str, Any],
    band: str,
    row: Mapping[str, Any],
    exposure: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "region_id": region["region_id"],
        "label": region["label"],
        "kind": region["kind"],
        "band": band,
        "band_label": row["band_label"],
        "exposure_ev": float(exposure["ev"]),
        "exposure_factor": float(exposure["exposure_factor"]),
        "exposure_time_ms": float(exposure["exposure_time_ms"]),
        "over_limit": bool(row["over_limit"]),
        "exceedance": float(row["exceedance"]),
        "coverage_ratio": float(row["coverage_ratio"]),
        "sharpness_score": float(row["sharpness_score"]),
        "exposure_suitability_score": float(row["exposure_suitability_score"]),
        "exposure_deviation": float(row["exposure_deviation"]),
        "histogram_deviation": float(row["histogram_deviation"]),
        "histogram_median": float(row["histogram_median"]),
        "histogram_median_deviation": float(row["histogram_median_deviation"]),
        "low_clip_fraction": float(row["low_clip_fraction"]),
        "high_clip_fraction": float(row["high_clip_fraction"]),
        "pixel_exposure_deviation_mean": float(
            row["pixel_exposure_deviation_mean"]
        ),
        "pixel_risk_mean": float(row["pixel_risk_mean"]),
        "pixel_coverage_threshold": float(row["pixel_coverage_threshold"]),
        "region_exposure_threshold": float(row["region_exposure_threshold"]),
    }


def _conclusion_row(region: Mapping[str, Any]) -> dict[str, Any]:
    conclusion = region["conclusion"]
    recommendation = conclusion["recommendation"]
    return {
        "region_id": region["region_id"],
        "label": region["label"],
        "kind": region["kind"],
        "clarity_truth": float(region["clarity_truth"]),
        "all_dark_marker": bool(region["marker_flags"].get("all_dark", False)),
        "local_highlight_marker": bool(
            region["marker_flags"].get("local_highlight", False)
        ),
        "discernible": bool(conclusion["discernible"]),
        "discernible_label": conclusion["discernible_label"],
        "best_band": conclusion["best_band"],
        "best_ev": float(conclusion["best_ev"]),
        "primary_factor": conclusion["primary_factor"],
        "primary_factor_label": conclusion["primary_factor_label"],
        "viable_bands": ",".join(conclusion["viable_bands"]),
        "acceptable_bands": ",".join(conclusion["acceptable_bands"]),
        "over_bands": ",".join(conclusion["over_bands"]),
        "reshoot_required": bool(recommendation["reshoot_required"]),
        "recommended_band": recommendation["recommended_band"],
        "recommended_ev": float(recommendation["recommended_ev"]),
        "adjustment_direction": recommendation["adjustment_direction"],
        "recommendation": recommendation["recommendation"],
        "recommendation_basis": recommendation["recommendation_basis"],
    }


def assemble_full_metric_arrays(
    output_dir: Path,
    bundle: Mapping[str, Any],
    state: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    height = int(bundle["manifest"]["image_size"]["height"])
    width = int(bundle["manifest"]["image_size"]["width"])
    arrays: dict[str, dict[str, np.ndarray]] = {
        band: {
            name: np.zeros((height, width), dtype=np.float64)
            for name in OUTPUT_METRIC_NAMES
        }
        for band in BAND_ORDER
    }
    for region in _completed_state_regions(state):
        x, y, region_width, region_height = region["bbox"]
        full_mask = bundle["masks"][region["region_id"]]
        region_mask = full_mask[
            y : y + region_height, x : x + region_width
        ]
        for band in BAND_ORDER:
            band_record = region["bands"][band]
            for name in OUTPUT_METRIC_NAMES:
                region_array = load_array(output_dir / band_record["arrays"][name])
                if region_array.shape != region_mask.shape:
                    raise ValueError(
                        f"stored array shape mismatch for {region['region_id']}/{band}/{name}"
                    )
                view = arrays[band][name][
                    y : y + region_height, x : x + region_width
                ]
                view[region_mask] = region_array[region_mask]

    paths: dict[str, Any] = {}
    hashes: dict[str, Any] = {}
    masks_paths: dict[str, str] = {}
    masks_dir = output_dir / "scores" / "masks"
    masks_dir.mkdir(parents=True, exist_ok=True)
    for region in bundle["manifest"]["regions"]:
        mask_path = masks_dir / f"{region['id']}.npy"
        save_array(mask_path, bundle["masks"][region["id"]].astype(np.uint8))
        masks_paths[region["id"]] = mask_path.relative_to(output_dir).as_posix()
    paths["masks"] = masks_paths

    for band in BAND_ORDER:
        directory = output_dir / "scores" / band
        paths[band] = {}
        hashes[band] = {}
        for name in OUTPUT_METRIC_NAMES:
            path = directory / f"{name}.npy"
            save_array(path, arrays[band][name])
            paths[band][name] = path.relative_to(output_dir).as_posix()
            hashes[band][name] = array_sha256(arrays[band][name])
    return paths, hashes


def _consistency_checks(
    state: Mapping[str, Any],
    config: Mapping[str, Any],
    score_rows: list[Mapping[str, Any]],
    over_rows: list[Mapping[str, Any]],
    conclusions: list[Mapping[str, Any]],
    bundle: Mapping[str, Any],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(check_id: str, passed: bool, detail: str) -> None:
        checks.append(
            {
                "id": check_id,
                "passed": bool(passed),
                "detail": detail,
            }
        )

    completed = _completed_state_regions(state)
    completed_ids = [region["region_id"] for region in completed]
    score_ids = {row["region_id"] for row in score_rows}
    conclusion_ids = {row["region_id"] for row in conclusions}
    add(
        "scores_cover_all_completed_regions",
        set(completed_ids) == score_ids,
        f"completed={len(completed_ids)}, scored={len(score_ids)}",
    )
    add(
        "conclusions_cover_all_completed_regions",
        set(completed_ids) == conclusion_ids,
        f"completed={len(completed_ids)}, conclusions={len(conclusion_ids)}",
    )

    marker_ids = {
        region["region_id"]
        for region in completed
        if region["marker_flags"].get("all_dark", False)
        or region["marker_flags"].get("local_highlight", False)
    }
    add(
        "marker_regions_have_explicit_conclusion",
        marker_ids.issubset(conclusion_ids),
        f"markers={sorted(marker_ids)}",
    )

    row_over_count = sum(1 for row in score_rows if row["over_limit"])
    add(
        "over_limit_list_matches_score_flags",
        row_over_count == len(over_rows),
        f"score_flags={row_over_count}, over_rows={len(over_rows)}",
    )

    threshold = float(config["exposure_suitability_threshold"])
    sharpness_floor = float(config["sharpness_discernible_threshold"])
    by_region: dict[str, list[Mapping[str, Any]]] = {}
    for row in score_rows:
        by_region.setdefault(row["region_id"], []).append(row)
    add(
        "over_flag_consistent",
        all(
            row["over_limit"] == (row["exposure_deviation"] > threshold)
            for row in score_rows
        ),
        f"threshold={threshold:.6f}",
    )

    conclusion_by_id = {
        region["region_id"]: region["conclusion"] for region in completed
    }
    viable_ok = True
    over_bands_ok = True
    recommendation_ok = True
    band_ok = True
    for region_id, rows in by_region.items():
        conclusion = conclusion_by_id.get(region_id)
        if conclusion is None:
            viable_ok = False
            continue
        viable = [
            row["band"]
            for row in rows
            if row["sharpness_score"] >= sharpness_floor
            and row["exposure_deviation"] <= threshold
        ]
        if bool(conclusion["discernible"]) != bool(viable):
            viable_ok = False
            break
        actual_over = [row["band"] for row in rows if row["over_limit"]]
        if conclusion["over_bands"] != actual_over:
            over_bands_ok = False
        if conclusion["best_band"] not in BAND_ORDER:
            band_ok = False
        recommendation = conclusion["recommendation"]
        if not conclusion["discernible"]:
            if not (
                recommendation["reshoot_required"]
                and recommendation["recommended_band"] in BAND_ORDER
                and bool(recommendation["recommendation"])
            ):
                recommendation_ok = False
        else:
            if recommendation["reshoot_required"]:
                recommendation_ok = False
    add(
        "discernible_matches_region_thresholds",
        viable_ok,
        f"sharpness_floor={sharpness_floor:.6f}, exposure_threshold={threshold:.6f}",
    )
    add(
        "conclusion_over_bands_match_region_rows",
        over_bands_ok,
        "every conclusion lists the same over-limit bands as the score rows",
    )
    add(
        "recommendation_consistency",
        recommendation_ok,
        "undiscernible regions carry a valid reshoot band; discernible regions do not",
    )
    add(
        "best_band_is_valid",
        band_ok,
        "each conclusion names an exposure band in under/normal/over",
    )

    mask_alignment_ok = True
    for region in completed:
        x, y, region_width, region_height = region["bbox"]
        image_height = int(bundle["manifest"]["image_size"]["height"])
        image_width = int(bundle["manifest"]["image_size"]["width"])
        mask_count = int(
            bundle["masks"][region["region_id"]].sum()
        )
        if (
            0 <= x <= image_width
            and 0 <= y <= image_height
            and x + region_width <= image_width
            and y + region_height <= image_height
            and mask_count > 0
        ):
            continue
        mask_alignment_ok = False
        break
    add(
        "mask_alignment",
        mask_alignment_ok,
        "all completed region masks align with the image canvas and are non-empty"
        if mask_alignment_ok
        else "at least one completed region has an invalid bbox or empty mask",
    )

    if state.get("status") == "complete":
        add(
            "all_regions_completed",
            not state["pending_regions"],
            f"pending={len(state['pending_regions'])}",
        )

    ok = all(check["passed"] for check in checks)
    return {
        "ok": ok,
        "check_count": len(checks),
        "failed_count": sum(1 for check in checks if not check["passed"]),
        "checks": checks,
    }


def _truth_alignment(
    state: Mapping[str, Any],
    score_rows: list[Mapping[str, Any]],
    conclusions: list[Mapping[str, Any]],
    bundle: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    rows_by_region: dict[str, list[Mapping[str, Any]]] = {}
    for row in score_rows:
        rows_by_region.setdefault(row["region_id"], []).append(row)
    conclusion_by_id = {row["region_id"]: row for row in conclusions}
    completed = _completed_state_regions(state)
    reference_threshold = float(
        bundle["manifest"]["truth_policy"].get(
            "construction_reference_exposure_threshold", 0.55
        )
    )
    current_threshold = float(config["exposure_suitability_threshold"])
    threshold_context_changed = (
        abs(current_threshold - reference_threshold) > 1e-9
    )
    items: list[dict[str, Any]] = []
    for region in completed:
        conclusion = conclusion_by_id[region["region_id"]]
        expected = region["validation_expectation"]
        actual_over_bands = sorted(
            row["band"] for row in rows_by_region[region["region_id"]] if row["over_limit"]
        )
        expected_over_bands = sorted(expected.get("over_bands", []))
        construction_over_bands_match = expected_over_bands == actual_over_bands
        if threshold_context_changed:
            current_threshold_over_bands = sorted(
                row["band"]
                for row in rows_by_region[region["region_id"]]
                if row["exposure_deviation"] > current_threshold
            )
            over_bands_match = True
            reported_expected_over_bands = current_threshold_over_bands
            over_check_mode = "current_threshold"
        else:
            over_bands_match = construction_over_bands_match
            reported_expected_over_bands = expected_over_bands
            over_check_mode = "construction_reference"
        items.append(
            {
                "region_id": region["region_id"],
                "clarity_truth": region["clarity_truth"],
                "truth_discernible": region["clarity_truth"]
                >= 0.5,
                "actual_discernible": bool(conclusion["discernible"]),
                "discernible_match": (
                    (region["clarity_truth"] >= 0.5)
                    == bool(conclusion["discernible"])
                ),
                "expected_primary_factor": expected.get("primary_factor", "none"),
                "actual_primary_factor": conclusion["primary_factor"],
                "primary_factor_match": (
                    bool(conclusion["discernible"])
                    and expected.get("primary_factor", "none") == "none"
                )
                or (
                    not bool(conclusion["discernible"])
                    and conclusion["primary_factor"]
                    == expected.get("primary_factor", "none")
                ),
                "expected_over_bands": reported_expected_over_bands,
                "actual_over_bands": actual_over_bands,
                "construction_reference_over_bands": expected_over_bands,
                "over_check_mode": over_check_mode,
                "over_bands_match": over_bands_match,
                "construction_over_bands_match": construction_over_bands_match,
            }
        )
    return {
        "validation_only": True,
        "note": "clarity_truth and construction expectations are not used by the evaluator",
        "construction_reference_exposure_threshold": reference_threshold,
        "current_exposure_suitability_threshold": current_threshold,
        "threshold_context_changed": threshold_context_changed,
        "region_count": len(items),
        "discernible_match_count": sum(
            1 for item in items if item["discernible_match"]
        ),
        "primary_factor_match_count": sum(
            1 for item in items if item["primary_factor_match"]
        ),
        "over_bands_match_count": sum(
            1 for item in items if item["over_bands_match"]
        ),
        "all_match": all(
            item["discernible_match"]
            and item["primary_factor_match"]
            and item["over_bands_match"]
            for item in items
        ),
        "regions": items,
    }


def _report_markdown(report: Mapping[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 艺术品多曝光区域可辨性报告")
    lines.append("")
    lines.append(f"- 状态：`{report['status']}`")
    lines.append(f"- 种子：`{report['seed']}`")
    lines.append(
        f"- 区域级曝光阈值：`{report['thresholds']['exposure_suitability_threshold']}`"
    )
    lines.append(
        f"- 区域级清晰度下限：`{report['thresholds']['sharpness_discernible_threshold']}`"
    )
    lines.append(
        f"- 超限区域档位数：`{len(report['over_limit_regions'])}`"
    )
    lines.append("")
    lines.append("## 区域可辨结论")
    lines.append("")
    lines.append("| 区域 | 类别 | 结论 | 最佳档 | 主要限制 | 建议档 | 调整方向 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in report["conclusions"]:
        lines.append(
            "| {label} | {kind} | {discernible_label} | {best_band} | "
            "{primary_factor_label} | {recommended_band} | {adjustment_direction} |".format(
                **row
            )
        )
    lines.append("")
    lines.append("## 超限清单")
    lines.append("")
    lines.append("| 区域 | 曝光档 | 越限幅度 | 覆盖比例 | 曝光偏离 |")
    lines.append("|---|---|---|---|---|")
    for row in report["over_limit_regions"]:
        lines.append(
            "| {region_id} | {band} | {exceedance} | {coverage_ratio} | "
            "{exposure_deviation} |".format(
                region_id=row["region_id"],
                band=row["band"],
                exceedance=_float_text(row["exceedance"]),
                coverage_ratio=_float_text(row["coverage_ratio"]),
                exposure_deviation=_float_text(row["exposure_deviation"]),
            )
        )
    lines.append("")
    lines.append("## 重拍建议")
    lines.append("")
    for row in report["conclusions"]:
        lines.append(f"- **{row['label']}**：{row['recommendation']}")
    lines.append("")
    lines.append("## 一致性")
    lines.append("")
    lines.append(f"- 一致性检查通过：`{report['consistency']['ok']}`")
    lines.append(f"- 真值对齐通过：`{report['truth_alignment']['all_match']}`")
    lines.append("")
    return "\n".join(lines)


def write_evaluation_outputs(
    output_dir: Path,
    bundle: Mapping[str, Any],
    state: Mapping[str, Any],
    config: Mapping[str, Any],
    *,
    preserve_state: bool = True,
    partial: bool = False,
) -> dict[str, Any]:
    del preserve_state
    completed = _completed_state_regions(state)
    exposures = _exposure_map(bundle["manifest"])
    score_rows: list[dict[str, Any]] = []
    for region in completed:
        for band in BAND_ORDER:
            score_rows.append(
                _score_row(
                    region,
                    band,
                    region["bands"][band],
                    exposures[band],
                )
            )
    over_rows = [dict(row) for row in score_rows if row["over_limit"]]
    conclusions = [_conclusion_row(region) for region in completed]
    array_paths, array_hashes = assemble_full_metric_arrays(
        output_dir, bundle, state
    )

    score_fields = [
        "region_id",
        "label",
        "kind",
        "band",
        "band_label",
        "exposure_ev",
        "exposure_factor",
        "exposure_time_ms",
        "over_limit",
        "exceedance",
        "coverage_ratio",
        "sharpness_score",
        "exposure_suitability_score",
        "exposure_deviation",
        "histogram_deviation",
        "histogram_median",
        "histogram_median_deviation",
        "low_clip_fraction",
        "high_clip_fraction",
        "pixel_exposure_deviation_mean",
        "pixel_risk_mean",
        "pixel_coverage_threshold",
        "region_exposure_threshold",
    ]
    over_fields = [
        "region_id",
        "label",
        "kind",
        "band",
        "band_label",
        "exceedance",
        "coverage_ratio",
        "exposure_deviation",
        "sharpness_score",
        "region_exposure_threshold",
    ]
    conclusion_fields = [
        "region_id",
        "label",
        "kind",
        "clarity_truth",
        "all_dark_marker",
        "local_highlight_marker",
        "discernible",
        "discernible_label",
        "best_band",
        "best_ev",
        "primary_factor",
        "primary_factor_label",
        "viable_bands",
        "acceptable_bands",
        "over_bands",
        "reshoot_required",
        "recommended_band",
        "recommended_ev",
        "adjustment_direction",
        "recommendation",
        "recommendation_basis",
    ]
    _write_csv(output_dir / "region_scores.csv", score_fields, score_rows)
    _write_csv(output_dir / "over_limit_regions.csv", over_fields, over_rows)
    _write_csv(
        output_dir / "region_conclusions.csv",
        conclusion_fields,
        conclusions,
    )

    histograms: dict[str, Any] = {}
    for region in completed:
        histograms[region["region_id"]] = {
            band: region["bands"][band]["histogram"] for band in BAND_ORDER
        }
    write_json(output_dir / "region_histograms.json", histograms)

    consistency = _consistency_checks(
        state,
        config,
        score_rows,
        over_rows,
        conclusions,
        bundle,
    )
    truth_alignment = _truth_alignment(
        state, score_rows, conclusions, bundle, config
    )
    write_json(output_dir / "consistency_report.json", consistency)
    write_json(output_dir / "truth_alignment.json", truth_alignment)

    report = {
        "schema_version": "artwork-evaluation-report-v1",
        "status": state["status"],
        "partial": bool(partial or state["status"] != "complete"),
        "seed": int(bundle["manifest"]["seed"]),
        "session_manifest_sha256": bundle["manifest_sha256"],
        "source_images": {
            band: dict(bundle["image_sources"][band]) for band in BAND_ORDER
        },
        "config": dict(config),
        "config_fingerprint": state["config_fingerprint"],
        "thresholds": {
            "exposure_suitability_threshold": float(
                config["exposure_suitability_threshold"]
            ),
            "pixel_exposure_deviation_threshold": float(
                config["pixel_exposure_deviation_threshold"]
            ),
            "sharpness_discernible_threshold": float(
                config["sharpness_discernible_threshold"]
            ),
            "laplacian_window": int(config["laplacian_window"]),
            "sharpness_reference_energy": float(
                config["sharpness_reference_energy"]
            ),
        },
        "progress": dict(state["progress"]),
        "completed_regions": list(state["completed_regions"]),
        "pending_regions": list(state["pending_regions"]),
        "region_scores": score_rows,
        "over_limit_regions": over_rows,
        "conclusions": conclusions,
        "histograms": histograms,
        "metric_arrays": array_paths,
        "metric_array_sha256": array_hashes,
        "region_band_array_files": {
            region["region_id"]: {
                band: {
                    "arrays": dict(region["bands"][band]["arrays"]),
                    "sha256": dict(region["bands"][band]["array_sha256"]),
                }
                for band in BAND_ORDER
            }
            for region in completed
        },
        "consistency": consistency,
        "truth_alignment": truth_alignment,
    }
    write_json(output_dir / "report.json", report)
    (output_dir / "report.md").write_text(
        _report_markdown(report), encoding="utf-8"
    )
    return report
