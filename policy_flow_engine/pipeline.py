"""End-to-end deterministic build pipeline."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .compiler import compile_policies
from .conflicts import detect_and_resolve
from .inputs import load_address_groups, load_config, load_policies
from .reachability import (
    build_conflict_and_partition_report,
    build_reachability_report,
    build_uncovered_report,
)
from .snapshots import (
    build_effective_snapshot,
    build_resolution_snapshot,
    compare_flow_snapshots,
    load_baseline_snapshot,
    write_snapshot,
)
from .topology import load_topology


def _write_json(path: Path, payload: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _safe_version(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "snapshot"


def _same_policy_expansion_disjoint(flows: list) -> bool:
    by_policy: dict[str, list] = {}
    for flow in flows:
        by_policy.setdefault(flow.policy_id, []).append(flow)
    for policy_flows in by_policy.values():
        for index, left in enumerate(policy_flows):
            for right in policy_flows[index + 1 :]:
                if left.match.intersect(right.match) is not None:
                    return False
    return True


def _build_summary_text(run_summary: dict) -> str:
    counts = run_summary["counts"]
    checks = run_summary["invariants"]
    error_counts = run_summary["error_code_counts"]
    error_text = (
        "、".join(f"{code}×{count}" for code, count in sorted(error_counts.items()))
        if error_counts
        else "无"
    )
    return "\n".join(
        [
            "保险理赔单证流转策略编译与验证摘要",
            "=" * 44,
            f"输入策略: {counts['input_policy_count']}",
            f"成功编译策略: {counts['valid_policy_count']}",
            f"编译流表项: {counts['compiled_flow_count']}",
            f"生效流表项: {counts['effective_flow_count']}",
            f"冲突记录: {counts['conflict_count']}（完全遮蔽 {counts['full_shadow_count']}，"
            f"部分交叠 {counts['partial_overlap_count']}）",
            f"裁决记录: {counts['resolution_count']}",
            f"待审冲突: {counts['pending_conflict_count']}",
            f"可达性一致: {counts['reachability_consistent_count']}/"
            f"{counts['reachability_policy_count']}",
            f"未覆盖策略: {counts['uncovered_policy_count']}",
            f"输入错误: {counts['error_count']}（{error_text}）",
            f"快照差异: 新增 {counts['snapshot_added_count']}，"
            f"删除 {counts['snapshot_removed_count']}，"
            f"动作变化 {counts['snapshot_action_changed_count']}",
            "",
            "关键核对:",
            f"- 同策略展开项互不重叠: {checks['same_policy_expansion_disjoint']}",
            f"- 生效表无完全遮蔽: {checks['effective_no_full_shadow']}",
            f"- 生效表无同优先级交叠: {checks['effective_no_same_priority_overlap']}",
            f"- 策略清单无遗漏/重复: {checks['policy_partition_complete']}",
            f"- 快照差异可重建当前表: {checks['snapshot_diff_consistent']}",
        ]
    )


def run_pipeline(
    input_dir: str | Path = "inputs",
    output_dir: str | Path = "output",
    version_label: str | None = None,
) -> dict:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    snapshots_path = output_path / "snapshots"
    snapshots_path.mkdir(parents=True, exist_ok=True)

    config = load_config(input_path / "config.json")
    groups = load_address_groups(input_path / "address_groups.json")
    policies, policy_errors, all_policy_ids = load_policies(
        input_path / "policies.json"
    )
    topology, topology_errors = load_topology(input_path / "topology.json")
    compile_result = compile_policies(
        policies, groups, topology, [*policy_errors, *topology_errors]
    )
    conflict_result = detect_and_resolve(
        compile_result.flows, action_order=config.action_order
    )
    reachability = build_reachability_report(
        compile_result,
        conflict_result.effective_flows,
        topology,
        config,
    )
    uncovered = build_uncovered_report(
        compile_result, conflict_result, conflict_result.effective_flows
    )
    conflict_report = build_conflict_and_partition_report(
        all_policy_ids,
        compile_result,
        conflict_result,
        reachability,
        uncovered,
        compile_result.errors,
    )

    label = version_label or config.snapshot_version
    effective_snapshot = build_effective_snapshot(
        conflict_result.effective_flows, label
    )
    resolution_snapshot = build_resolution_snapshot(
        conflict_result.resolutions, label
    )
    baseline = load_baseline_snapshot(input_path / "flow_snapshot.json")
    snapshot_diff = compare_flow_snapshots(baseline, effective_snapshot)

    snapshot_suffix = _safe_version(effective_snapshot["version"])
    write_snapshot(
        snapshots_path / f"effective_flows.{snapshot_suffix}.json",
        effective_snapshot,
    )
    write_snapshot(
        snapshots_path / f"conflict_resolutions.{snapshot_suffix}.json",
        resolution_snapshot,
    )

    compiled_payload = {
        "summary": {
            "policy_count": len(compile_result.policies),
            "flow_count": len(compile_result.flows),
        },
        "flows": [flow.to_dict() for flow in compile_result.flows],
    }
    effective_payload = {
        "summary": {
            "flow_count": len(conflict_result.effective_flows),
            "removed_flow_count": len(conflict_result.removed_flow_ids),
        },
        "flows": [flow.to_dict() for flow in conflict_result.effective_flows],
    }
    conflicts_payload = {
        "summary": conflict_result.audit,
        "conflicts": [conflict.to_dict() for conflict in conflict_result.conflicts],
    }
    resolutions_payload = {
        "summary": {
            "resolution_count": len(conflict_result.resolutions),
            "snapshot_version": resolution_snapshot["version"],
        },
        "resolutions": [
            resolution.to_dict() for resolution in conflict_result.resolutions
        ],
    }
    errors_payload = {
        "summary": {
            "error_count": len(compile_result.errors),
            "code_counts": {
                str(code): sum(
                    1 for error in compile_result.errors if error["code"] == code
                )
                for code in sorted(
                    {error["code"] for error in compile_result.errors}
                )
            },
        },
        "errors": compile_result.errors,
    }

    _write_json(output_path / "compiled_flows.json", compiled_payload)
    _write_json(output_path / "effective_flows.json", effective_payload)
    _write_json(output_path / "conflicts.json", conflicts_payload)
    _write_json(output_path / "conflict_resolutions.json", resolutions_payload)
    _write_json(output_path / "reachability.json", reachability)
    _write_json(output_path / "uncovered_policies.json", uncovered)
    _write_json(output_path / "pending_conflicts.json", conflict_report)
    _write_json(output_path / "errors.json", errors_payload)
    _write_json(output_path / "snapshot_diff.json", snapshot_diff)

    partition_ok = bool(
        conflict_report["partition_check"]["union_matches_all_original"]
        and conflict_report["partition_check"]["uncovered_and_triage_are_disjoint"]
    )
    invariants = {
        "same_policy_expansion_disjoint": _same_policy_expansion_disjoint(
            compile_result.flows
        ),
        "effective_no_full_shadow": not conflict_result.audit[
            "effective_table_has_full_shadow_conflict"
        ],
        "effective_no_same_priority_overlap": not conflict_result.audit[
            "effective_table_has_same_priority_conflict"
        ],
        "policy_partition_complete": partition_ok,
        "snapshot_diff_consistent": snapshot_diff["verification"]["consistent"],
    }
    run_summary = {
        "version": effective_snapshot["version"],
        "snapshot_version": resolution_snapshot["version"],
        "counts": {
            "input_policy_count": len(all_policy_ids),
            "valid_policy_count": len(compile_result.policies),
            "error_count": len(compile_result.errors),
            "compiled_flow_count": len(compile_result.flows),
            "effective_flow_count": len(conflict_result.effective_flows),
            "conflict_count": len(conflict_result.conflicts),
            "full_shadow_count": conflict_result.audit[
                "full_shadow_conflict_count"
            ],
            "partial_overlap_count": conflict_result.audit[
                "partial_overlap_conflict_count"
            ],
            "resolution_count": len(conflict_result.resolutions),
            "pending_conflict_count": conflict_report["summary"][
                "pending_conflict_count"
            ],
            "reachability_policy_count": reachability["summary"]["policy_count"],
            "reachability_consistent_count": reachability["summary"][
                "consistent_count"
            ],
            "uncovered_policy_count": uncovered["summary"][
                "uncovered_policy_count"
            ],
            "snapshot_added_count": snapshot_diff["summary"]["added_count"],
            "snapshot_removed_count": snapshot_diff["summary"]["removed_count"],
            "snapshot_action_changed_count": snapshot_diff["summary"][
                "action_changed_count"
            ],
        },
        "error_code_counts": {
            error["code"]: sum(
                1 for item in compile_result.errors if item["code"] == error["code"]
            )
            for error in compile_result.errors
        },
        "invariants": invariants,
        "partition_check": conflict_report["partition_check"],
    }
    _write_json(output_path / "run_summary.json", run_summary)
    summary_text = _build_summary_text(run_summary)
    (output_path / "summary.txt").write_text(summary_text + "\n", encoding="utf-8")
    run_summary["summary_text"] = summary_text
    return run_summary

