"""Acceptance checks against embedded generator truth and revision semantics."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Any

from .generator import generate_dataset, write_dataset
from .pipeline import analyze_dataset
from .revision import run_bias_revision


def _check(
    checks: list[dict[str, Any]],
    name: str,
    passed: bool,
    detail: str,
    metrics: dict[str, Any] | None = None,
) -> bool:
    check = {
        "name": name,
        "passed": bool(passed),
        "detail": detail,
    }
    if metrics is not None:
        check["metrics"] = metrics
    checks.append(check)
    return bool(passed)


def _file_hashes(data_dir: str | Path) -> dict[str, str]:
    directory = Path(data_dir)
    hashes = {}
    for path in sorted(item for item in directory.rglob("*") if item.is_file()):
        hashes[path.relative_to(directory).as_posix()] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    return hashes


def check_determinism(seed: int, params: dict[str, Any]) -> dict[str, Any]:
    first = generate_dataset(seed=seed, params=params)
    second = generate_dataset(seed=seed, params=params)
    content_equal = first["files"] == second["files"]
    hash_equal = False
    hash_details: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="bridge-hm-det-") as first_dir, tempfile.TemporaryDirectory(
        prefix="bridge-hm-det-",
    ) as second_dir:
        write_dataset(first, first_dir)
        write_dataset(second, second_dir)
        first_hashes = _file_hashes(first_dir)
        second_hashes = _file_hashes(second_dir)
        hash_equal = first_hashes == second_hashes
        hash_details = {
            "file_count": len(first_hashes),
            "sha256_equal": hash_equal,
        }
    return {
        "passed": content_equal and hash_equal,
        "content_equal": content_equal,
        "hash_equal": hash_equal,
        "details": hash_details,
    }


def verify_results(
    dataset: dict[str, Any],
    analysis: dict[str, Any],
    revision: dict[str, Any] | None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    ground_truth = dataset.get("ground_truth") or {}
    estimates_by_device = {item["device_id"]: item for item in analysis["estimates"]}

    bias_failures = []
    bias_metrics = []
    for device_id, truth in ground_truth.get("clock_truth", {}).items():
        estimate = estimates_by_device[device_id]
        truth_bias = int(truth["bias_ms"])
        point_bias = int(estimate["point_bias_ms"])
        error = point_bias - truth_bias
        interval_contains = (
            int(estimate["interval_low_ms"])
            <= truth_bias
            <= int(estimate["interval_high_ms"])
        )
        confidence_matches = estimate["confidence"] == truth["expected_confidence"]
        high_accuracy = estimate["confidence"] != "high" or abs(error) <= 10
        passed = interval_contains and confidence_matches and high_accuracy
        if not passed:
            bias_failures.append(
                {
                    "device_id": device_id,
                    "error_ms": error,
                    "interval_contains_truth": interval_contains,
                    "confidence": estimate["confidence"],
                    "expected_confidence": truth["expected_confidence"],
                }
            )
        bias_metrics.append(
            {
                "device_id": device_id,
                "truth_bias_ms": truth_bias,
                "estimated_bias_ms": point_bias,
                "estimate_error_ms": error,
                "uncertainty_half_width_ms": estimate["uncertainty_half_width_ms"],
                "interval_contains_truth": interval_contains,
                "confidence": estimate["confidence"],
                "expected_confidence": truth["expected_confidence"],
            }
        )
    _check(
        checks,
        "clock_bias_against_embedded_truth",
        not bias_failures,
        "全部设备偏差区间包含真值，高置信设备点估计误差不超过 10 ms，置信度分级符合样本设计。",
        {"devices": bias_metrics, "failures": bias_failures},
    )

    truth_events_by_id = {
        event["event_id"]: event for event in ground_truth.get("event_truth", [])
    }
    assignment_mismatches = []
    for event in analysis["mapped_events"]:
        truth_event = truth_events_by_id.get(event["event_id"])
        if truth_event is None:
            continue
        if event.get("coverage_window_id") != truth_event.get("strict_window_id"):
            assignment_mismatches.append(
                {
                    "event_id": event["event_id"],
                    "pipeline_window_id": event.get("coverage_window_id"),
                    "truth_strict_window_id": truth_event.get("strict_window_id"),
                    "mapped_time_ms": event["mapped_time_ms"],
                    "true_time_ms": truth_event["true_time_ms"],
                }
            )
    _check(
        checks,
        "event_window_assignment_against_truth",
        not assignment_mismatches,
        "逐事件映射后的严格内部窗口归属与生成器真值一致。",
        {"mismatch_count": len(assignment_mismatches), "mismatches": assignment_mismatches},
    )

    window_mismatches = []
    for truth_window in ground_truth.get("window_truth", []):
        pipeline_window = next(
            row
            for row in analysis["coverage"]
            if row["window_id"] == truth_window["window_id"]
        )
        problems = {}
        if pipeline_window["covered_event_count"] != truth_window["strict_event_count"]:
            problems["covered_event_count"] = {
                "pipeline": pipeline_window["covered_event_count"],
                "truth": truth_window["strict_event_count"],
            }
        if pipeline_window["type_counts"] != truth_window["type_counts"]:
            problems["type_counts"] = {
                "pipeline": pipeline_window["type_counts"],
                "truth": truth_window["type_counts"],
            }
        if pipeline_window["device_counts"] != truth_window["device_counts"]:
            problems["device_counts"] = {
                "pipeline": pipeline_window["device_counts"],
                "truth": truth_window["device_counts"],
            }
        if set(pipeline_window["covered_event_ids"]) != set(truth_window["event_ids"]):
            problems["event_ids"] = {
                "pipeline": pipeline_window["covered_event_ids"],
                "truth": truth_window["event_ids"],
            }
        if problems:
            window_mismatches.append(
                {"window_id": truth_window["window_id"], "problems": problems}
            )
    _check(
        checks,
        "window_coverage_counts_against_truth",
        not window_mismatches,
        "逐窗口事件总数、三类设备分布、设备分布和事件集合均与内嵌真值账目一致。",
        {"mismatch_count": len(window_mismatches), "mismatches": window_mismatches},
    )

    expected_verdicts = ground_truth.get("expected_baseline_verdicts", {})
    verdicts_by_id = {item["decision_id"]: item for item in analysis["verdicts"]}
    verdict_mismatches = []
    for ruling, decision_ids in expected_verdicts.items():
        for decision_id in decision_ids:
            actual = verdicts_by_id[decision_id]["ruling"]
            if actual != ruling:
                verdict_mismatches.append(
                    {"decision_id": decision_id, "expected": ruling, "actual": actual}
                )
    actual_ruling_counts = analysis["summary"]["ruling_counts"]
    _check(
        checks,
        "adjudication_branches_boundary_drift_empty",
        not verdict_mismatches
        and actual_ruling_counts.get("retain") == 9
        and actual_ruling_counts.get("insufficient_evidence") == 4
        and actual_ruling_counts.get("rollback") == 2,
        "保留、证据不足、回滚三类分支均由边界、漂移/低置信和空窗口样本触发（W03 两条决策在基线均证据不足）。",
        {
            "mismatches": verdict_mismatches,
            "actual_ruling_counts": actual_ruling_counts,
        },
    )

    reason_counts = analysis["summary"]["uncovered_reason_counts"]
    category_missing = [
        code
        for code in ("no_window", "boundary_cross_window", "low_confidence_cross_window")
        if reason_counts.get(code, 0) <= 0
    ]
    uncovered_by_event = {item["event_id"]: item for item in analysis["uncovered"]}
    fixture_checks = []
    for truth_event in ground_truth.get("event_truth", []):
        tags = truth_event.get("scenario_tags", [])
        if "revision_sentinel" in tags:
            item = uncovered_by_event.get(truth_event["event_id"])
            fixture_checks.append(
                {
                    "event_id": truth_event["event_id"],
                    "expected_reason": "boundary_cross_window",
                    "actual_reason": item["reason_code"] if item else None,
                    "passed": bool(item and item["reason_code"] == "boundary_cross_window"),
                }
            )
        if "low_confidence_cross_boundary" in tags:
            item = uncovered_by_event.get(truth_event["event_id"])
            fixture_checks.append(
                {
                    "event_id": truth_event["event_id"],
                    "expected_reason": "low_confidence_cross_window",
                    "actual_reason": item["reason_code"] if item else None,
                    "passed": bool(
                        item and item["reason_code"] == "low_confidence_cross_window"
                    ),
                }
            )
    fixtures_passed = all(item["passed"] for item in fixture_checks)
    _check(
        checks,
        "uncovered_event_categories",
        not category_missing and fixtures_passed,
        "无窗口、边界跨窗、低置信度跨窗三类清单均存在，关键边界/漂移样本归类正确。",
        {
            "reason_counts": reason_counts,
            "missing_categories": category_missing,
            "fixture_checks": fixture_checks,
        },
    )

    revision_check_passed = False
    revision_metrics: dict[str, Any] = {}
    if revision is not None:
        local_full = revision["local_vs_full"]
        comparison = revision["baseline_vs_revised"]
        changed_decision_ids = [
            item["decision_id"]
            for item in revision["affected_decisions"]
            if item["ruling_changed_by_revision"]
        ]
        revision_check_passed = (
            local_full["consistent"]
            and not local_full["coverage_divergences"]
            and not local_full["decision_divergences"]
            and comparison["divergent_window_ids"] == ["W03"]
            and comparison["first_divergent_window"] == "W03"
            and comparison["first_covered_count_delta"] == 1
            and {"DEC-007", "DEC-008"}.issubset(set(revision["affected_decision_ids"]))
            and set(changed_decision_ids) == {"DEC-007", "DEC-008"}
        )
        revision_metrics = {
            "recomputed_window_ids": revision["recomputed_window_ids"],
            "affected_decision_ids": revision["affected_decision_ids"],
            "local_full_consistent": local_full["consistent"],
            "divergent_window_ids_vs_baseline": comparison["divergent_window_ids"],
            "first_divergent_window": comparison["first_divergent_window"],
            "first_covered_count_delta": comparison["first_covered_count_delta"],
            "ruling_changed_decisions": changed_decision_ids,
        }
    _check(
        checks,
        "revision_local_vs_full_and_unique_divergence",
        revision_check_passed,
        "局部重算与全量重算逐窗口、逐决策一致；相对基线仅 W03 覆盖计数 +1，DEC-007/DEC-008 转为保留。",
        revision_metrics,
    )

    return {
        "passed": all(check["passed"] for check in checks),
        "check_count": len(checks),
        "passed_check_count": sum(1 for check in checks if check["passed"]),
        "checks": checks,
    }


def run_standalone_verification(
    seed: int, params: dict[str, Any]
) -> dict[str, Any]:
    determinism = check_determinism(seed, params)
    dataset = generate_dataset(seed=seed, params=params)
    analysis = analyze_dataset(dataset)
    revision_config = params.get("revision", {})
    revision = None
    if revision_config.get("enabled", True):
        revision = run_bias_revision(
            dataset,
            analysis,
            revision_config["device_id"],
            int(revision_config["bias_ms"]),
            revision_config.get("label"),
        )
    result = verify_results(dataset, analysis, revision)
    result["determinism"] = determinism
    result["passed"] = result["passed"] and determinism["passed"]
    return result
