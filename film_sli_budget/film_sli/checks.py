"""Boundary samples and generator ground-truth acceptance checks."""

from __future__ import annotations

from typing import Any

from .analysis import analyze_dataset
from .budget import build_budget_ledger
from .generator import build_boundary_samples, build_main_dataset
from .model import WindowConfig
from .reconcile import reconcile_dataset


def _check(sample_id: str, title: str, passed: bool, conclusion: str, details: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_id": sample_id,
        "title": title,
        "passed": bool(passed),
        "conclusion": conclusion,
        "details": details,
    }


def run_boundary_checks() -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for sample in build_boundary_samples():
        sample_id = sample["sample_id"]
        title = sample["title"]
        expected = sample["expected"]
        result = analyze_dataset(sample["dataset"], run_id=sample_id)
        details: dict[str, Any] = {
            "windows": [
                {
                    "window_id": row["window_id"],
                    "start": row["start_time"],
                    "end": row["end_time"],
                    "frames": row["observed_frames"],
                    "failed": row["failed_frames"],
                    "failure_rate": row["failure_rate"],
                    "sli": row["sli_value"],
                    "empty": row["is_empty"],
                }
                for row in result["windows"]
            ],
            "ledger_final": result["ledger"][-1],
            "decisions": [
                {
                    "phase_id": item["phase_id"],
                    "verdict": item["verdict"],
                    "rule_code": item["rule_code"],
                    "trigger_window_id": item["trigger_window_id"],
                    "remaining": item["remaining_budget_at_decision"],
                    "rollback_event_id": item["rollback_event_id"],
                }
                for item in result["phase_decisions"]
            ],
            "coverage": result["coverage"],
            "allocation": result["allocation"],
        }

        if sample_id == "S1_EXACT_BUDGET":
            final_ledger = result["ledger"][-1]
            decision = next(item for item in result["phase_decisions"] if item["phase_id"] == "P_EXACT")
            window_failed = [row["failed_frames"] for row in result["windows"]]
            passed = (
                result["budget_summary"]["remaining_budget"] == expected["final_remaining"]
                and decision["verdict"] == expected["final_verdict"]
                and decision["verdict"] != "ROLLBACK"
                and final_ledger["projected_exhaustion_time"] == expected["exhaustion_time"]
                and window_failed == expected["window_failed"]
                and result["budget_summary"]["invariant_ok"]
            )
            conclusion = (
                "边界校验通过：预算恰好耗尽时裁决为暂停观察，未误判回滚；耗尽时刻稳定落在最后窗口边界"
                if passed
                else "边界校验失败：恰好耗尽样本的预算、耗尽时刻或裁决分支不符合预期"
            )
            details["assertions"] = {
                "final_remaining": result["budget_summary"]["remaining_budget"],
                "decision_verdict": decision["verdict"],
                "exhaustion_time": final_ledger["projected_exhaustion_time"],
                "window_failed": window_failed,
            }

        elif sample_id == "S2_PHASE_SPIKE_ROLLBACK":
            decision = next(
                item for item in result["phase_decisions"] if item["phase_id"] == expected["trigger_phase_id"]
            )
            trigger_window = next(row for row in result["windows"] if row["window_id"] == expected["trigger_window_id"])
            passed = (
                decision["verdict"] == expected["verdict"]
                and decision["rollback_event_id"] == expected["rollback_event_id"]
                and decision["trigger_window_id"] == expected["trigger_window_id"]
                and abs(trigger_window["failure_rate"] - expected["trigger_rate"]) < 1e-12
                and decision["remaining_budget_at_decision"] == expected["remaining_at_rollback"]
                and decision["rule_code"] == "EXPLICIT_ROLLBACK_PRIORITY"
                and decision["segment_end"] == 120
            )
            conclusion = (
                "边界校验通过：阶段边界骤升触发回滚，回滚裁决绑定在 P_SPIKE 触发阶段且优先于推进判定"
                if passed
                else "边界校验失败：骤升样本的回滚阶段、触发窗口或剩余预算不稳定"
            )
            details["assertions"] = {
                "decision": {
                    "phase_id": decision["phase_id"],
                    "verdict": decision["verdict"],
                    "rule_code": decision["rule_code"],
                    "trigger_window": decision["trigger_window_id"],
                    "remaining": decision["remaining_budget_at_decision"],
                    "rollback_event": decision["rollback_event_id"],
                },
                "trigger_rate": trigger_window["failure_rate"],
            }

        else:
            batch_rows = [
                item for item in result["contributions"] if item["batch_id"] == "B-CROSS-001"
            ]
            segment_frames = [item["attributed_frames"] for item in batch_rows]
            segment_failed = [item["attributed_failed_frames"] for item in batch_rows]
            window_ids = [item["window_id"] for item in batch_rows]
            decision = next(item for item in result["phase_decisions"] if item["phase_id"] == "P_CROSS")
            passed = (
                segment_frames == expected["segment_frames"]
                and segment_failed == expected["segment_failed"]
                and window_ids == expected["window_ids"]
                and result["coverage"]["all_adjacent_ok"] == expected["adjacent_ok"]
                and decision["verdict"] == expected["verdict"]
                and sum(segment_frames) == 120
                and sum(segment_failed) == 24
            )
            conclusion = (
                "边界校验通过：单批次在 t=60 与 t=120 两处边界被精确切分为 20/60/40 帧、4/12/8 失败帧"
                if passed
                else "边界校验失败：跨双窗口边界样本的帧时间切分或相邻守恒不成立"
            )
            details["assertions"] = {
                "segment_frames": segment_frames,
                "segment_failed": segment_failed,
                "window_ids": window_ids,
                "adjacent_checks": result["coverage"]["adjacent_checks"],
                "decision_verdict": decision["verdict"],
            }

        checks.append(_check(sample_id, title, passed, conclusion, details))

    zero_config = WindowConfig.from_dict(
        {
            "seed": 404,
            "window_size_frames": 10,
            "slide_frames": 10,
            "start_time": 0,
            "horizon_time": 10,
            "quota_failed_frames": 10,
            "rollback_fail_rate": 0.2,
            "pause_fail_rate": 0.1,
            "budget_pause_remaining_ratio": 0.2,
        }
    )
    zero_rows = [
        {
            "window_id": "W00", "window_index": 0, "start_time": 0, "end_time": 10,
            "window_size_frames": 10, "slide_frames": 10, "is_partial": False,
            "observed_frames": 10, "failed_frames": 0, "success_frames": 10,
            "failure_rate": 0.0, "sli_value": 1.0, "is_empty": False, "status": "OBSERVED",
        }
    ]
    _, zero_summary = build_budget_ledger(zero_rows, zero_config)
    zero_passed = (
        zero_summary["exhaustion_time"] is None
        and zero_summary["projection_status"] == "ZERO_FAILURE_RATE_NO_EXHAUSTION"
        and zero_summary["remaining_budget"] == 10
    )
    checks.append(
        _check(
            "S4_ZERO_RATE_PROJECTION",
            "零失败率不外推耗尽时刻",
            zero_passed,
            "边界校验通过：最近窗口失败帧比为零时不给出耗尽时刻并标记状态",
            {"summary": zero_summary},
        )
    )
    return checks


def verify_ground_truth(dataset: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    expected_windows = dataset["ground_truth"]["main_window_expected"]
    actual_by_id = {row["window_id"]: row for row in result["windows"]}
    mismatches: list[dict[str, Any]] = []
    for expected in expected_windows:
        actual = actual_by_id[expected["window_id"]]
        if actual["observed_frames"] != expected["observed_frames"]:
            mismatches.append(
                {"window_id": expected["window_id"], "metric": "observed_frames",
                 "expected": expected["observed_frames"], "actual": actual["observed_frames"]}
            )
        if actual["failed_frames"] != expected["failed_frames"]:
            mismatches.append(
                {"window_id": expected["window_id"], "metric": "failed_frames",
                 "expected": expected["failed_frames"], "actual": actual["failed_frames"]}
            )

    truth_window_map = {
        item["window_id"]: item
        for item in dataset["ground_truth"]["frame_truth"]["window_truth"]
    }
    for window_id, truth in truth_window_map.items():
        actual = actual_by_id[window_id]
        if actual["failed_frames"] != truth["failed_frames"]:
            mismatches.append(
                {"window_id": window_id, "metric": "frame_truth_failed_frames",
                 "expected": truth["failed_frames"], "actual": actual["failed_frames"]}
            )

    expected_cumulative = 0
    budget_mismatches: list[dict[str, Any]] = []
    for expected_window in expected_windows:
        expected_cumulative += expected_window["failed_frames"]
        ledger_row = next(
            entry for entry in result["ledger"] if entry["window_id"] == expected_window["window_id"]
        )
        if ledger_row["cumulative_consumed"] != expected_cumulative:
            budget_mismatches.append(
                {"window_id": expected_window["window_id"], "metric": "cumulative_consumed",
                 "expected": expected_cumulative,
                 "actual": ledger_row["cumulative_consumed"]}
            )
        if ledger_row["remaining_budget"] != result["config"]["quota_failed_frames"] - expected_cumulative:
            budget_mismatches.append(
                {"window_id": expected_window["window_id"], "metric": "remaining_budget",
                 "expected": result["config"]["quota_failed_frames"] - expected_cumulative,
                 "actual": ledger_row["remaining_budget"]}
            )

    allocation = result["allocation"]
    conservation_ok = allocation["conservation_ok"]
    invariant_ok = result["budget_summary"]["invariant_ok"]
    passed = not mismatches and not budget_mismatches and conservation_ok and invariant_ok
    return {
        "passed": passed,
        "truth_window_count": len(expected_windows),
        "frame_truth_batch_count": len(dataset["ground_truth"]["frame_truth"]["frame_failure_offsets"]),
        "window_mismatches": mismatches,
        "budget_mismatches": budget_mismatches,
        "conservation_ok": conservation_ok,
        "budget_invariant_ok": invariant_ok,
        "conclusion": (
            "真值复算通过：生成器内嵌失败帧真值与窗口 SLI、逐窗口消耗和剩余预算完全一致"
            if passed
            else "真值复算失败：存在窗口或预算账目差异"
        ),
    }


def run_acceptance_suite(
    dataset: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    reconciliation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if dataset is None:
        dataset = build_main_dataset()
    if result is None:
        result = analyze_dataset(dataset, run_id="MAIN-ACCEPTANCE")
    if reconciliation is None:
        reconciliation = reconcile_dataset(dataset)

    boundary_checks = run_boundary_checks()
    truth_check = verify_ground_truth(dataset, result)
    boundary_passed = all(check["passed"] for check in boundary_checks)
    passed = boundary_passed and truth_check["passed"] and reconciliation["passed"]
    return {
        "passed": passed,
        "boundary_checks": boundary_checks,
        "truth_check": truth_check,
        "reconciliation": reconciliation,
        "conclusion": "全部验收检查通过" if passed else "存在未通过的验收检查",
    }
