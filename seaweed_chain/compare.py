"""Run all read requests on baseline and pruned chains; compare and attribute."""

from __future__ import annotations
from typing import Any

from .errors import E_BLOCK_MISSING
from .reader import BlockStore, build_requests, execute_request, oracle_value


ATTRIBUTION_CLASSES = {
    "MERGE_DELETED_BLOCK": "合并误删",
    "PATH_PRUNING_ERROR": "读路径裁剪错误",
    "VERSION_MAPPING_ERROR": "快照版本映射错误",
    "UNRESOLVED": "读路径未解析",
    "UNKNOWN": "未分类差异",
}


def attribute_difference(
    request: dict[str, Any],
    baseline_run: dict[str, Any],
    pruned_run: dict[str, Any],
    analysis: dict[str, Any],
    merged_away_node_ids: set[str],
) -> dict[str, Any]:
    """Attribute a value mismatch to one of the three required classes."""
    key = request["key"]
    target = request["target"]
    evidence: dict[str, Any] = {
        "baseline_block": baseline_run.get("resolved_block_id"),
        "pruned_block": pruned_run.get("resolved_block_id"),
        "baseline_value": baseline_run.get("value"),
        "pruned_value": pruned_run.get("value"),
    }

    # Class 1: a block required by the pruned path is missing/reclaimed.
    if pruned_run.get("error_code") == E_BLOCK_MISSING:
        details = {}
        missing_bid = pruned_run.get("resolved_block_id")
        return {
            "class_code": "MERGE_DELETED_BLOCK",
            "class_label": ATTRIBUTION_CLASSES["MERGE_DELETED_BLOCK"],
            "block_id": missing_bid,
            "snapshot_version": target if isinstance(target, int) else "latest",
            "evidence": {**evidence, "error": pruned_run.get("error_message")},
            "diagnosis": "裁剪读路径访问的块在合并后不存在或已被回收，属于合并误删。",
        }

    # A pruned hop still references a layer that was merged away.
    stale_hops = [
        hop["node_id"] for hop in pruned_run.get("hops", [])
        if hop["node_id"] in merged_away_node_ids
    ]
    if stale_hops:
        return {
            "class_code": "PATH_PRUNING_ERROR",
            "class_label": ATTRIBUTION_CLASSES["PATH_PRUNING_ERROR"],
            "block_id": pruned_run.get("resolved_block_id"),
            "snapshot_version": target if isinstance(target, int) else "latest",
            "evidence": {**evidence, "stale_merged_layer_hops": stale_hops},
            "diagnosis": "裁剪路径仍包含已被合并掉的原始层节点，跳跃计划未正确裁剪。",
        }

    if target == "latest":
        expected_bid = analysis["latest_bid"][key]
        if pruned_run.get("resolved_block_id") != expected_bid:
            return {
                "class_code": "PATH_PRUNING_ERROR",
                "class_label": ATTRIBUTION_CLASSES["PATH_PRUNING_ERROR"],
                "block_id": pruned_run.get("resolved_block_id"),
                "snapshot_version": "latest",
                "evidence": {**evidence, "expected_block": expected_bid},
                "diagnosis": "最新读路径命中了非最新段/错误层，属于读路径裁剪错误。",
            }
    else:
        version = int(target)
        expected_bid = analysis["snapshot_refs"][version].get(key)
        if pruned_run.get("resolved_block_id") != expected_bid:
            if pruned_run.get("redirect_used"):
                return {
                    "class_code": "VERSION_MAPPING_ERROR",
                    "class_label": ATTRIBUTION_CLASSES["VERSION_MAPPING_ERROR"],
                    "block_id": pruned_run.get("resolved_block_id"),
                    "expected_block_id": expected_bid,
                    "snapshot_version": version,
                    "evidence": evidence,
                    "diagnosis": "版本重定向/合并归属表把目标快照映射到了错误的保留块。",
                }
            return {
                "class_code": "PATH_PRUNING_ERROR",
                "class_label": ATTRIBUTION_CLASSES["PATH_PRUNING_ERROR"],
                "block_id": pruned_run.get("resolved_block_id"),
                "expected_block_id": expected_bid,
                "snapshot_version": version,
                "evidence": evidence,
                "diagnosis": "历史版本裁剪路径未沿正确段边界命中目标断面块。",
            }

    if pruned_run.get("value") != baseline_run.get("value"):
        return {
            "class_code": "PATH_PRUNING_ERROR",
            "class_label": ATTRIBUTION_CLASSES["PATH_PRUNING_ERROR"],
            "block_id": pruned_run.get("resolved_block_id"),
            "snapshot_version": target if isinstance(target, int) else "latest",
            "evidence": evidence,
            "diagnosis": "块标识一致但读数不一致，合并块取值或路径执行存在错误。",
        }

    if pruned_run.get("status") != "resolved":
        return {
            "class_code": "UNRESOLVED",
            "class_label": ATTRIBUTION_CLASSES["UNRESOLVED"],
            "block_id": None,
            "snapshot_version": target if isinstance(target, int) else "latest",
            "evidence": evidence,
            "diagnosis": "裁剪路径未能解析出有效值。",
        }
    return {
        "class_code": "UNKNOWN",
        "class_label": ATTRIBUTION_CLASSES["UNKNOWN"],
        "block_id": pruned_run.get("resolved_block_id"),
        "snapshot_version": target if isinstance(target, int) else "latest",
        "evidence": evidence,
        "diagnosis": "未归入已知三类的差异，需人工检查。",
    }


def run_workload(
    analysis: dict[str, Any],
    pruned_view: dict[str, Any] | None = None,
    *,
    tamper_pruned_blocks: dict[str, dict[str, Any]] | None = None,
    tamper_redirects: dict[tuple[int, str], str] | None = None,
    tamper_nodes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute every request on both chains and produce the comparison report."""
    requests = build_requests(analysis)

    baseline_nodes = [analysis["head_node"]] + analysis["initial_nodes"]
    baseline_store = BlockStore(analysis["blocks"])

    if pruned_view is None:
        # Convenience: compare the unmerged chain against itself (sanity).
        pruned_nodes = baseline_nodes
        pruned_store = baseline_store
        redirect_map: dict[tuple[int, str], str] = {}
        merged_away: set[str] = set()
    else:
        pruned_nodes = tamper_nodes if tamper_nodes is not None else pruned_view["nodes"]
        blocks = dict(pruned_view["blocks"])
        if tamper_pruned_blocks:
            blocks.update(tamper_pruned_blocks)
        pruned_store = BlockStore(blocks)
        redirect_map = dict(pruned_view["redirect_map"])
        if tamper_redirects:
            redirect_map.update(tamper_redirects)
        merged_away = {
            node["node_id"]
            for node in analysis["initial_nodes"]
            if node["node_id"] not in {n["node_id"] for n in pruned_nodes}
        }

    rows: list[dict[str, Any]] = []
    diffs: list[dict[str, Any]] = []
    attribution_summary: dict[str, int] = {key: 0 for key in ATTRIBUTION_CLASSES}
    latest_values: dict[str, int | None] = {}
    version_values: dict[str, dict[str, int | None]] = {}

    def _label(target: Any) -> str:
        return "latest" if target == "latest" else f"v{target}"

    for request in requests:
        baseline_run = execute_request(
            request, baseline_nodes, baseline_store,
            cutoff_map=analysis["cutoff_by_version"], mode="baseline",
        )
        pruned_run = execute_request(
            request, pruned_nodes, pruned_store,
            cutoff_map=analysis["cutoff_by_version"],
            redirect_map=redirect_map, mode="pruned",
        )
        oracle = oracle_value(analysis, request)

        baseline_ok = baseline_run["value"] == oracle and baseline_run["status"] == "resolved"
        matched = (
            baseline_run["status"] == "resolved"
            and pruned_run["status"] == "resolved"
            and baseline_run["value"] == pruned_run["value"] == oracle
        )

        attribution = None
        if not matched:
            attribution = attribute_difference(
                request, baseline_run, pruned_run, analysis, merged_away
            )
            attribution_summary[attribution["class_code"]] = (
                attribution_summary.get(attribution["class_code"], 0) + 1
            )
            diffs.append(
                {
                    "request_id": request["request_id"],
                    "key": request["key"],
                    "target": _label(request["target"]),
                    **attribution,
                }
            )

        row = {
            "request_id": request["request_id"],
            "key": request["key"],
            "target": request["target"],
            "target_label": _label(request["target"]),
            "oracle_value": oracle,
            "baseline_value": baseline_run["value"],
            "pruned_value": pruned_run["value"],
            "matched": matched,
            "baseline": {
                "status": baseline_run["status"],
                "block_id": baseline_run["resolved_block_id"],
                "layers_visited": baseline_run["layers_visited"],
                "blocks_accessed": baseline_run["blocks_accessed"],
                "hops": baseline_run["hops"],
                "error_code": baseline_run.get("error_code"),
            },
            "pruned": {
                "status": pruned_run["status"],
                "block_id": pruned_run["resolved_block_id"],
                "layers_visited": pruned_run["layers_visited"],
                "blocks_accessed": pruned_run["blocks_accessed"],
                "redirect_used": pruned_run["redirect_used"],
                "hops": pruned_run["hops"],
                "error_code": pruned_run.get("error_code"),
                "error_message": pruned_run.get("error_message"),
            },
            "attribution": attribution,
        }
        rows.append(row)

        if request["target"] == "latest":
            latest_values[request["key"]] = pruned_run["value"]
        else:
            version_values.setdefault(str(request["target"]), {})[request["key"]] = pruned_run["value"]

    matched_count = sum(1 for row in rows if row["matched"])
    return {
        "total_requests": len(rows),
        "matched_count": matched_count,
        "mismatched_count": len(rows) - matched_count,
        "all_match": matched_count == len(rows),
        "attribution_summary": attribution_summary,
        "diffs": diffs,
        "latest_values": latest_values,
        "version_values": version_values,
        "rows": rows,
    }
