from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .generator import generate_dataset
from .pipeline import run_pipeline
from .report import write_markdown_report
from .utils import REPO_ROOT, dump_json, load_json, read_csv, sha256_file


def _check(check_id: str, name: str, passed: bool, expected: Any, actual: Any, detail: str = "") -> dict[str, Any]:
    return {
        "check_id": check_id,
        "name": name,
        "passed": bool(passed),
        "expected": expected,
        "actual": actual,
        "detail": detail,
    }


def _circular_angle_error_deg(predicted: float | None, truth: float | None) -> float | None:
    if predicted is None or truth is None:
        return None
    return float(abs((float(predicted) - float(truth) + 180.0) % 360.0 - 180.0))


def _compare_checksum_maps(original_dir: Path, repro_dir: Path) -> tuple[bool, list[str]]:
    original_checks = load_json(original_dir / "checksums.json")["sha256"]
    repro_checks = load_json(repro_dir / "checksums.json")["sha256"]
    mismatches: list[str] = []
    if set(original_checks) != set(repro_checks):
        mismatches.append(f"file set differs: missing={sorted(set(original_checks) - set(repro_checks))[:5]}, extra={sorted(set(repro_checks) - set(original_checks))[:5]}")
    for relative_path in sorted(set(original_checks) & set(repro_checks)):
        original_hash = sha256_file(original_dir / relative_path)
        repro_hash = sha256_file(repro_dir / relative_path)
        if original_hash != repro_hash or original_checks[relative_path] != repro_checks[relative_path]:
            mismatches.append(relative_path)
    checksum_file_same = sha256_file(original_dir / "checksums.json") == sha256_file(repro_dir / "checksums.json")
    if not checksum_file_same:
        mismatches.append("checksums.json")
    return not mismatches, mismatches


def run_acceptance(
    config: dict[str, Any],
    data_dir: str | Path = REPO_ROOT / "data",
    output_dir: str | Path = REPO_ROOT / "outputs",
    work_dir: str | Path = REPO_ROOT / "work" / "acceptance",
    rewrite_report: bool = True,
) -> dict[str, Any]:
    data_root = Path(data_dir)
    output_root = Path(output_dir)
    work_root = Path(work_dir)
    repro_data = work_root / "repro_data"
    repro_outputs = work_root / "repro_outputs"
    shutil.rmtree(repro_data, ignore_errors=True)
    shutil.rmtree(repro_outputs, ignore_errors=True)
    work_root.mkdir(parents=True, exist_ok=True)

    checks: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}

    # 1. Fixed-seed generator byte reproducibility.
    generate_dataset(config, repro_data, seed=int(config.get("seed", 20261207)))
    generator_ok, generator_mismatches = _compare_checksum_maps(data_root, repro_data)
    checks.append(
        _check(
            "GEN_BYTE_REPRO",
            "固定种子重生成逐字节一致",
            generator_ok,
            "所有数据文件 SHA256 一致",
            f"{len(generator_mismatches)} 个不一致",
            ";".join(generator_mismatches[:10]),
        )
    )

    # 2. Pipeline timeline field-by-field reproducibility.
    repro_result = run_pipeline(data_root, repro_outputs, config=config, write_report=False)
    original_timeline = load_json(output_root / "events" / "event_timeline.json")
    repro_timeline = repro_result["timeline"]
    timeline_equal = original_timeline == repro_timeline
    first_diff = None
    if not timeline_equal:
        for left, right in zip(original_timeline, repro_timeline):
            if left != right:
                first_diff = {"original_event_id": left.get("event_id"), "repro_event_id": right.get("event_id")}
                break
        if len(original_timeline) != len(repro_timeline):
            first_diff = {"lengths": [len(original_timeline), len(repro_timeline)]}
    checks.append(
        _check(
            "TIMELINE_FIELD_REPRO",
            "固定数据重跑时间线逐字段一致",
            timeline_equal,
            "event_timeline.json 深度相等",
            "深度相等" if timeline_equal else "存在差异",
            json.dumps(first_diff, ensure_ascii=False) if first_diff else "",
        )
    )

    truth = load_json(data_root / "truth" / "ground_truth.json")
    tolerances = truth.get("acceptance_tolerances", {})

    # 3. Frame category accuracy against embedded ladder truth.
    frame_rows = read_csv(output_root / "features" / "frame_features.csv")
    truth_frame_rows = read_csv(data_root / "truth" / "frame_category_truth.csv")
    truth_frame_map = {(row["station_id"], int(row["frame_index"])): row["true_category"] for row in truth_frame_rows}
    correct = 0
    total = 0
    per_station: dict[str, list[int]] = {}
    confusion: dict[str, dict[str, int]] = {}
    for row in frame_rows:
        key = (row["station_id"], int(row["frame_index"]))
        expected = truth_frame_map.get(key)
        if expected is None:
            continue
        predicted = row["stable_category"]
        total += 1
        is_correct = predicted == expected
        correct += int(is_correct)
        stats = per_station.setdefault(row["station_id"], [0, 0])
        stats[1] += 1
        stats[0] += int(is_correct)
        confusion.setdefault(expected, {})
        confusion[expected][predicted] = confusion[expected].get(predicted, 0) + 1
    category_accuracy = correct / max(1, total)
    station_accuracy = {sid: round(value[0] / max(1, value[1]), 6) for sid, value in sorted(per_station.items())}
    metrics["category_accuracy"] = round(category_accuracy, 6)
    metrics["category_accuracy_by_station"] = station_accuracy
    metrics["category_confusion"] = confusion
    category_min = float(tolerances.get("category_accuracy_min", 0.95))
    checks.append(
        _check(
            "CATEGORY_ACCURACY",
            "主导类别阶梯帧判定准确率",
            category_accuracy >= category_min,
            f">= {category_min:.2%}",
            f"{category_accuracy:.4%} ({correct}/{total})",
            json.dumps(station_accuracy, ensure_ascii=False, sort_keys=True),
        )
    )

    # 4. Beat period.
    rhythm_result = load_json(output_root / "rhythm" / "diagnostic_periods.json")
    estimated_beat = rhythm_result.get("selected_beat_period_s")
    truth_beat = float(truth["beat_period_s"])
    beat_error = abs(float(estimated_beat) - truth_beat) if estimated_beat is not None else 999.0
    beat_tol = float(tolerances.get("beat_period_abs_error_s", 0.012))
    metrics["beat_period_estimated_s"] = estimated_beat
    metrics["beat_period_truth_s"] = truth_beat
    metrics["beat_period_abs_error_s"] = round(beat_error, 6)
    checks.append(
        _check(
            "BEAT_PERIOD",
            "节拍周期诊断与真值一致",
            beat_error <= beat_tol,
            f"|est-truth| <= {beat_tol}s; truth={truth_beat}",
            f"est={estimated_beat}, error={beat_error:.6f}s",
        )
    )

    # 5. Per-station grid translations.
    grid = load_json(output_root / "grid" / "beat_grid.json")
    shift_errors: dict[str, float] = {}
    shift_tol = float(tolerances.get("grid_shift_abs_error_s", 0.055))
    shifts_ok = True
    for station_id, expected_shift in truth["station_grid_shift_s"].items():
        actual_shift = grid.get("station_grids", {}).get(station_id, {}).get("shift_s")
        error = abs(float(actual_shift) - float(expected_shift)) if actual_shift is not None else 999.0
        shift_errors[station_id] = round(error, 6)
        shifts_ok = shifts_ok and error <= shift_tol
    metrics["grid_shift_errors_s"] = shift_errors
    metrics["grid_residual_rms_s"] = grid.get("grid_residual_rms_s")
    checks.append(
        _check(
            "GRID_SHIFT",
            "共享拍间隔下逐测点平移量核对",
            shifts_ok and abs(float(grid.get("shared_beat_period_s", 0)) - truth_beat) <= beat_tol,
            f"各测点平移误差 <= {shift_tol}s，拍间隔误差 <= {beat_tol}s",
            json.dumps(shift_errors, ensure_ascii=False, sort_keys=True),
        )
    )

    # 6. Event matching and bar attribution.
    timeline = load_json(output_root / "events" / "event_timeline.json")
    truth_events = read_csv(data_root / "truth" / "event_truth.csv")
    pairs: list[tuple[float, int, int]] = []
    for truth_index, truth_event in enumerate(truth_events):
        truth_center = 0.5 * (float(truth_event["start_s"]) + float(truth_event["end_s"]))
        for pred_index, event in enumerate(timeline):
            pred_center = 0.5 * (float(event["start_s"]) + float(event["end_s"]))
            distance = abs(truth_center - pred_center)
            if distance <= float(tolerances.get("event_match_center_tolerance_s", 0.45)):
                pairs.append((distance, truth_index, pred_index))
    pairs.sort()
    matched_truth: set[int] = set()
    matched_pred: set[int] = set()
    matched_pairs: list[dict[str, Any]] = []
    for distance, truth_index, pred_index in pairs:
        if truth_index in matched_truth or pred_index in matched_pred:
            continue
        matched_truth.add(truth_index)
        matched_pred.add(pred_index)
        matched_pairs.append({"truth_index": truth_index, "pred_index": pred_index, "center_distance_s": round(distance, 6)})

    bar_matches = 0
    bar_errors: list[dict[str, Any]] = []
    azimuth_errors: list[dict[str, Any]] = []
    flag_agreement: list[dict[str, Any]] = []
    for pair in matched_pairs:
        truth_event = truth_events[pair["truth_index"]]
        predicted_event = timeline[pair["pred_index"]]
        expected_bar = int(truth_event["primary_bar"])
        actual_bar = int(predicted_event["bar_number"])
        if expected_bar == actual_bar:
            bar_matches += 1
        else:
            bar_errors.append(
                {
                    "truth_event_id": truth_event["truth_event_id"],
                    "predicted_event_id": predicted_event["event_id"],
                    "expected_bar": expected_bar,
                    "actual_bar": actual_bar,
                }
            )
        loc = predicted_event.get("localization") or {}
        truth_azimuth = float(truth_event["azimuth_deg_reference_origin"])
        pred_azimuth = loc.get("azimuth_deg")
        azimuth_error = _circular_angle_error_deg(pred_azimuth, truth_azimuth)
        expected_reliable = str(truth_event.get("expected_localization_reliable", "True")).lower() == "true"
        actual_reliable = bool(loc.get("azimuth_reliable"))
        flag_agreement.append(
            {
                "truth_event_id": truth_event["truth_event_id"],
                "expected_reliable": expected_reliable,
                "actual_reliable": actual_reliable,
                "azimuth_error_deg": round(azimuth_error, 3) if azimuth_error is not None else None,
                "reasons": loc.get("reliability_reasons", []),
            }
        )
        if expected_reliable and actual_reliable and azimuth_error is not None:
            if azimuth_error <= float(tolerances.get("azimuth_error_deg_max", 9.0)):
                azimuth_errors.append({"truth_event_id": truth_event["truth_event_id"], "error_deg": round(azimuth_error, 3)})

    event_recall = len(matched_truth) / max(1, len(truth_events))
    event_precision = len(matched_pred) / max(1, len(timeline))
    bar_accuracy = bar_matches / max(1, len(matched_pairs))
    metrics.update(
        {
            "truth_event_count": len(truth_events),
            "predicted_event_count": len(timeline),
            "matched_event_count": len(matched_pairs),
            "event_recall": round(event_recall, 6),
            "event_precision": round(event_precision, 6),
            "bar_accuracy": round(bar_accuracy, 6),
            "bar_errors": bar_errors,
            "azimuth_ok_count": len(azimuth_errors),
            "azimuth_errors": azimuth_errors,
            "localization_flag_agreement": flag_agreement,
        }
    )
    checks.append(
        _check(
            "EVENT_MATCH",
            "真值事件匹配与时间线完整性",
            event_recall >= 0.95 and event_precision >= 0.90,
            "recall>=0.95, precision>=0.90",
            f"matched={len(matched_pairs)}, recall={event_recall:.2%}, precision={event_precision:.2%}",
            json.dumps({"bar_errors": bar_errors[:10]}, ensure_ascii=False),
        )
    )
    bar_min = float(tolerances.get("bar_accuracy_min", 0.95))
    checks.append(
        _check(
            "BAR_ASSIGNMENT",
            "事件小节编号与真值一致",
            bar_accuracy >= bar_min,
            f"bar accuracy >= {bar_min:.0%}，边界个案保留明细",
            f"{bar_matches}/{len(matched_pairs)} = {bar_accuracy:.2%}",
            json.dumps(bar_errors[:20], ensure_ascii=False),
        )
    )

    reliable_truth_flags = [item for item in flag_agreement if item["expected_reliable"]]
    azimuth_pass = all(
        item["actual_reliable"] and (item["azimuth_error_deg"] is not None and item["azimuth_error_deg"] <= float(tolerances.get("azimuth_error_deg_max", 9.0)))
        for item in reliable_truth_flags
    ) and len(azimuth_errors) >= max(1, len(reliable_truth_flags) - 2)
    checks.append(
        _check(
            "AZIMUTH_LOCALIZATION",
            "可靠事件方位误差与不可靠标记",
            azimuth_pass,
            f"可靠事件方位误差 <= {tolerances.get('azimuth_error_deg_max', 9.0)}°；低SNR/周期模糊事件标记不可靠",
            f"方位合格 {len(azimuth_errors)}/{len(reliable_truth_flags)}；标记核对见 metrics",
            json.dumps(flag_agreement, ensure_ascii=False)[:4000],
        )
    )

    # 7. Regular source decision and C1 group coverage.
    source_assessments = load_json(output_root / "summary" / "source_regularity.json")
    event_group_map: dict[str, dict[str, Any]] = {}
    for assessment in source_assessments:
        for event_id in assessment.get("event_ids", []):
            event_group_map[event_id] = assessment
    c1_truth_indices = [index for index, row in enumerate(truth_events) if row["source_id"] == "C1"]
    c1_matched_pred = [pair["pred_index"] for pair in matched_pairs if pair["truth_index"] in c1_truth_indices]
    c1_regular_count = 0
    for pred_index in c1_matched_pred:
        assessment = event_group_map.get(timeline[pred_index]["event_id"])
        if assessment and assessment.get("label") == "regular_construction":
            c1_regular_count += 1
    regular_sources = load_json(output_root / "summary" / "regular_sources.json")
    regular_score_ok = any(item.get("event_count", 0) >= 20 and item.get("regularity_score", 0) >= 0.72 for item in regular_sources)
    regularity_pass = regular_score_ok and c1_regular_count >= len(c1_truth_indices) * 0.9
    metrics["c1_total"] = len(c1_truth_indices)
    metrics["c1_regular_matched"] = c1_regular_count
    metrics["regular_sources"] = [
        {"stable_group_id": item.get("stable_group_id"), "event_count": item.get("event_count"), "score": item.get("regularity_score")}
        for item in regular_sources
    ]
    checks.append(
        _check(
            "REGULARITY_DECISION",
            "规律性施工声源判定及依据",
            regularity_pass,
            "C1 匹配事件 >=90% 归入 regular_construction，且清单含>=20事件高分源",
            f"C1 规律归类 {c1_regular_count}/{len(c1_truth_indices)}；regular sources={len(regular_sources)}",
        )
    )

    passed = all(check["passed"] for check in checks)
    acceptance = {
        "passed": passed,
        "check_count": len(checks),
        "passed_count": sum(check["passed"] for check in checks),
        "checks": checks,
        "metrics": metrics,
        "reproduction": {
            "generator_repro_dir": str(repro_data),
            "pipeline_repro_dir": str(repro_outputs),
            "generator_mismatches": generator_mismatches,
            "timeline_equal": timeline_equal,
        },
    }
    dump_json(output_root / "acceptance_report.json", acceptance, sort_keys=True)
    if rewrite_report:
        pipeline_result = load_json(output_root / "pipeline_result.json") if (output_root / "pipeline_result.json").exists() else {}
        context = {
            "issues": load_json(output_root / "loading" / "loading_errors.json")["issues"],
            "inventory": read_csv(output_root / "loading" / "recording_inventory.csv"),
            "frame_rows": read_csv(output_root / "features" / "frame_features.csv"),
            "rhythm_result": rhythm_result,
            "grid": grid,
            "timeline": timeline,
            "bar_summary": read_csv(output_root / "summary" / "bar_summary.csv"),
            "assessments": source_assessments,
            "regular_sources": regular_sources,
            "acceptance": acceptance,
            "pipeline_result": pipeline_result,
        }
        write_markdown_report(output_root, context)
    return acceptance
