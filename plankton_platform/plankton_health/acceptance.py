"""验收：内嵌真值核对、独立参考逐时刻比对、边界工况、持久化回退与账目规则。"""

from __future__ import annotations

import os

from . import config
from .classifier import classify_node
from .models import BoundaryCase, NodeSpec
from .persistence import SnapshotRollbackError, load_snapshot, save_snapshot
from .reference import reference_hysteresis_series
from .windowing import WindowStat


def verify_ground_truth(nodes: list[NodeSpec], classifications: dict,
                        truth: dict) -> dict:
    """以生成器内嵌通断真值逐时刻核对分级，并单独核对摘除/恢复时刻与原因。"""
    mismatches = []
    transition_checks = []
    for node in nodes:
        labels = truth[node.node_id]["labels"]
        for item in classifications[node.node_id]:
            if item.state != labels[item.tick]:
                mismatches.append({
                    "node_id": node.node_id, "tick": item.tick,
                    "tested": item.state, "truth": labels[item.tick],
                    "streak": item.consecutive_failures,
                    "timeout_ratio": item.timeout_ratio,
                })
        tested_remove = [item.tick for item in classifications[node.node_id]
                         if item.state == config.REMOVED]
        truth_remove = [tick for tick, state in labels.items()
                        if state == config.REMOVED]
        transition_checks.append({
            "node_id": node.node_id,
            "tested_removed_ticks": tested_remove,
            "truth_removed_ticks": truth_remove,
            "remove_ticks_match": tested_remove == truth_remove,
        })
        if "forced_remove_tick" in truth[node.node_id]:
            forced_item = next(item for item in classifications[node.node_id]
                               if item.tick == truth[node.node_id]["forced_remove_tick"])
            transition_checks[-1]["budget_forced"] = {
                "expected_tick": truth[node.node_id]["forced_remove_tick"],
                "expected_cause": truth[node.node_id]["forced_remove_cause"],
                "actual_cause": forced_item.cause,
                "actual_forced_by_budget": forced_item.forced_by_budget,
                "pass": (forced_item.cause == config.CAUSE_BUDGET
                         and forced_item.forced_by_budget),
            }
    return {
        "per_tick_mismatch_count": len(mismatches),
        "first_mismatch": mismatches[0] if mismatches else None,
        "transition_checks": transition_checks,
        "all_transition_ticks_match": all(item["remove_ticks_match"]
                                          for item in transition_checks),
        "pass": not mismatches
                and all(item["remove_ticks_match"] for item in transition_checks),
    }


def _synthetic_windows(case: BoundaryCase) -> list[WindowStat]:
    """把边界工况的成败序列转成与生产一致的 WindowStat（周期 1、窗口 6）。"""
    windows = []
    size = config.WINDOW_PERIOD_MULTIPLE
    for index, _failed in enumerate(case.fail_sequence):
        start = max(0, index - size + 1)
        window = case.fail_sequence[start:index + 1]
        streak = 0
        for flag in reversed(window):
            if flag:
                streak += 1
            else:
                break
        timeouts = sum(1 for flag in window if flag)
        windows.append(WindowStat(
            node_id=case.node_id, tick=index + 1,
            window_start=start + 1, window_end=index + 1,
            window_size_ticks=size, samples=len(window),
            consecutive_failures=streak, timeout_count=timeouts,
            timeout_ratio=round(timeouts / len(window), 6),
            code_distribution={}, segments=[]))
    return windows


def verify_boundary_cases(cases: list[BoundaryCase]) -> dict:
    results = []
    all_pass = True
    for case in cases:
        windows = _synthetic_windows(case)
        reference_states = reference_hysteresis_series(windows)
        pass_flag = reference_states == case.expected_states
        all_pass = all_pass and pass_flag
        results.append({
            "case_id": case.case_id,
            "description": case.description,
            "expected": case.expected_states,
            "actual_reference": reference_states,
            "pass": pass_flag,
        })
    return {"all_pass": all_pass, "cases": results}


def verify_persistence_rollback(snapshot_dir: str, classifications: dict,
                                ledger: list, dispatch_summary: dict) -> dict:
    """写入两个版本后尝试装载旧版本，必须被拒绝；最新版本必须可装载。"""
    save_snapshot(snapshot_dir, 20, classifications, ledger, dispatch_summary)
    save_snapshot(snapshot_dir, 30, classifications, ledger, dispatch_summary)
    rollback_blocked = False
    rollback_message = ""
    try:
        load_snapshot(snapshot_dir, version=20)
    except SnapshotRollbackError as error:
        rollback_blocked = True
        rollback_message = str(error)
    latest = load_snapshot(snapshot_dir)  # 默认装载 latest，不应抛错
    return {
        "rollback_blocked": rollback_blocked,
        "rollback_message": rollback_message,
        "latest_version_loaded": latest[config.SNAPSHOT_VERSION_KEY],
        "pass": rollback_blocked and latest[config.SNAPSHOT_VERSION_KEY] == 30,
    }


def verify_ledger_rules(ledger: list) -> dict:
    """账目去重与恢复边界规则校验。"""
    seen_pairs = set()
    duplicate = False
    illegal_recovery = []
    for entry in ledger:
        pair = (entry.node_id, entry.tick)
        if pair in seen_pairs:
            duplicate = True
        seen_pairs.add(pair)
        if entry.to_state == config.HEALTHY and entry.from_state == config.REMOVED:
            rec = entry.triggered_threshold["remove_recover"]
            if not (rec["streak_ok"] and rec["ratio_ok"]):
                illegal_recovery.append(pair)
    return {
        "no_duplicate_entries": not duplicate,
        "illegal_recoveries": illegal_recovery,
        "transition_count": len(ledger),
        "pass": not duplicate and not illegal_recovery,
    }


def run_all_acceptance(nodes, classifications, truth, reference_report,
                       cases, ledger, dispatch_summary, snapshot_dir) -> dict:
    report = {
        "ground_truth": verify_ground_truth(nodes, classifications, truth),
        "reference_comparison": {**reference_report, "pass": reference_report["identical"]},
        "boundary_cases": verify_boundary_cases(cases),
        "ledger_rules": verify_ledger_rules(ledger),
        "persistence_rollback": verify_persistence_rollback(
            os.path.join(snapshot_dir, "acceptance"),
            classifications, ledger, dispatch_summary),
    }
    report["overall_pass"] = (
        report["ground_truth"]["pass"]
        and report["reference_comparison"]["pass"]
        and report["boundary_cases"]["all_pass"]
        and report["ledger_rules"]["pass"]
        and report["persistence_rollback"]["pass"]
    )
    return report
