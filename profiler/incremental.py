"""增量重算与全量/增量一致性报告。"""

from __future__ import annotations

from .alignment import align_node
from .common import RESOURCE_TYPES, AlignParams, byte_key


def recompute_incremental(
    previous_report: dict,
    samples,
    stages,
    params: AlignParams,
    affected_nodes: list[str],
    time_ranges: dict | None = None,
) -> dict:
    """只重算受影响节点（可选时间区间），其余节点直接沿用上次结果。"""
    previous_accounts = previous_report.get("alignment", {}).get("node_accounts", {})
    merged: dict = {}
    reused_nodes = []
    rebuilt_nodes = []
    target_params = {
        "window_width": params.window_width,
        "downsample_step": params.downsample_step,
    }

    for node_id, payload in previous_accounts.items():
        params_changed = payload.get("params") != target_params
        if node_id in affected_nodes or params_changed:
            rebuilt_nodes.append(node_id)
            merged[node_id] = align_node(node_id, samples, stages, params, (time_ranges or {}).get(node_id))
        else:
            reused_nodes.append(node_id)
            merged[node_id] = payload

    for node_id in affected_nodes:
        if node_id not in merged:
            rebuilt_nodes.append(node_id)
            merged[node_id] = align_node(node_id, samples, stages, params, (time_ranges or {}).get(node_id))

    return {
        "node_accounts": merged,
        "reused_nodes": sorted(reused_nodes, key=byte_key),
        "rebuilt_nodes": sorted(rebuilt_nodes, key=byte_key),
    }


def compare_reports(full_accounts: dict, incremental_accounts: dict) -> dict:
    """逐节点、逐阶段、逐资源比对，不一致以结构化条目列出，不做静默覆盖。"""
    mismatches: list[dict] = []
    checked_nodes = 0
    checked_stage_resources = 0

    all_nodes = sorted(set(full_accounts) | set(incremental_accounts), key=byte_key)
    for node_id in all_nodes:
        full_payload = full_accounts.get(node_id)
        incr_payload = incremental_accounts.get(node_id)
        if full_payload is None or incr_payload is None:
            mismatches.append(
                {
                    "level": "node",
                    "node_id": node_id,
                    "message": "节点仅存在于其中一份结果",
                    "full_present": full_payload is not None,
                    "incremental_present": incr_payload is not None,
                }
            )
            continue
        checked_nodes += 1
        full_sums = full_payload["stage_sums"]
        incr_sums = incr_payload["stage_sums"]
        for stage_key in sorted(set(full_sums) | set(incr_sums), key=byte_key):
            if stage_key not in full_sums or stage_key not in incr_sums:
                mismatches.append(
                    {
                        "level": "stage",
                        "node_id": node_id,
                        "stage_key": stage_key,
                        "message": "阶段账目仅存在于其中一份结果",
                    }
                )
                continue
            for resource in RESOURCE_TYPES:
                checked_stage_resources += 1
                full_value = full_sums[stage_key].get(resource, 0)
                incr_value = incr_sums[stage_key].get(resource, 0)
                if full_value != incr_value:
                    mismatches.append(
                        {
                            "level": "resource",
                            "node_id": node_id,
                            "stage_key": stage_key,
                            "resource": resource,
                            "full_value": full_value,
                            "incremental_value": incr_value,
                            "message": "全量与增量账目不一致",
                        }
                    )
        for resource in RESOURCE_TYPES:
            full_missing = full_payload["missing_values"].get(resource, 0)
            incr_missing = incr_payload["missing_values"].get(resource, 0)
            if full_missing != incr_missing:
                mismatches.append(
                    {
                        "level": "missing",
                        "node_id": node_id,
                        "resource": resource,
                        "full_value": full_missing,
                        "incremental_value": incr_missing,
                        "message": "缺失窗累计不一致",
                    }
                )

    return {
        "consistent": not mismatches,
        "checked_nodes": checked_nodes,
        "checked_stage_resource_cells": checked_stage_resources,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }
