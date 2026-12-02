"""Adjacent-snapshot merge planning with reference-count / liveness analysis."""

from __future__ import annotations

from typing import Any

MERGE_RULE_TEXT = (
    "仅当两个快照之间不存在被已删除快照独占引用的数据块时才可合并；"
    "被任一存活快照或最新读数引用的块必须保留。"
    "执行顺序：先按引用计数回收 refcount=0 的墓碑与数据块，"
    "再按确定性左折叠逐对合并相邻层；存活引用块全部保留并建立版本重定向。"
)


def _ref_summary(analysis: dict[str, Any], bid: str) -> dict[str, Any]:
    return analysis["refcounts"][bid]


def build_merge_plan(analysis: dict[str, Any]) -> dict[str, Any]:
    """Produce boundary analyses, eligibility decisions and op schedule."""
    nodes_by_version = {node["version"]: node for node in analysis["initial_nodes"]}
    versions = analysis["create_versions"]
    refcounts = analysis["refcounts"]

    boundary_analyses: list[dict[str, Any]] = []
    for index in range(len(versions) - 1):
        older_version = versions[index]
        newer_version = versions[index + 1]
        older_node = nodes_by_version[older_version]
        newer_node = nodes_by_version[newer_version]

        older_entries = older_node["entries"]
        newer_entries = newer_node["entries"]
        shared_keys = sorted(set(older_entries) & set(newer_entries))

        # Blocks that the consolidation would shadow at this boundary: the
        # older layer's tail block for a key also written in the newer segment.
        shadowed_blocks: list[dict[str, Any]] = []
        for key in shared_keys:
            entry = older_entries[key]
            rc = refcounts[entry["block_id"]]
            shadowed_blocks.append(
                {
                    "key": key,
                    "block_id": entry["block_id"],
                    "seq": entry["seq"],
                    "value": entry["value"],
                    "classification": rc["classification"],
                    "live_refs": rc["live_refs"],
                    "deleted_refs": rc["deleted_refs"],
                    "live_versions": rc["live_versions"],
                    "deleted_versions": rc["deleted_versions"],
                }
            )

        # Broad scope check required by the policy wording: every entry block
        # physically carried by the two adjacent layers is inspected.
        scope_block_ids = sorted(
            {entry["block_id"] for entry in older_entries.values()}
            | {entry["block_id"] for entry in newer_entries.values()}
        )
        deleted_exclusive_blocks = [
            {
                "block_id": bid,
                "key": refcounts[bid]["key"],
                "seq": refcounts[bid]["seq"],
                "value": refcounts[bid]["value"],
                "deleted_versions": refcounts[bid]["deleted_versions"],
            }
            for bid in scope_block_ids
            if refcounts[bid]["classification"] == "deleted_exclusive"
        ]
        live_pinned_blocks = [
            bid for bid in scope_block_ids if refcounts[bid]["refcount"] > 0
        ]

        eligible = len(deleted_exclusive_blocks) == 0
        if eligible:
            decision = "merge_allowed"
            reason = (
                "两个相邻快照作用域内无被已删除快照独占引用的活动块；"
                f"{len(live_pinned_blocks)} 个存活/最新引用块将强制保留并重定向。"
            )
        else:
            ids = ", ".join(item["block_id"] for item in deleted_exclusive_blocks[:6])
            decision = "defer_pending_reclamation"
            reason = (
                f"作用域内存在 {len(deleted_exclusive_blocks)} 个被已删除快照独占引用的块"
                f"（如 {ids}）；须先执行墓碑/零引用回收，门禁通过后才可合并。"
            )

        boundary_analyses.append(
            {
                "boundary_id": f"B-{index + 1:04d}",
                "older_version": older_version,
                "newer_version": newer_version,
                "older_node_id": older_node["node_id"],
                "newer_node_id": newer_node["node_id"],
                "older_segment": [older_node["lo"], older_node["hi"]],
                "newer_segment": [newer_node["lo"], newer_node["hi"]],
                "shared_keys": shared_keys,
                "shadowed_blocks": shadowed_blocks,
                "scope_block_count": len(scope_block_ids),
                "live_pinned_block_count": len(live_pinned_blocks),
                "deleted_exclusive_blocks": deleted_exclusive_blocks,
                "eligible_before_reclaim": eligible,
                "decision": decision,
                "rule_basis": MERGE_RULE_TEXT,
                "reason": reason,
            }
        )

    reclaim_items = analysis["reclaim_items"]
    merge_schedule = [
        {
            "op_id": "OP-RECLAIM",
            "seq_order": 0,
            "kind": "reclaim",
            "description": "回收全部 refcount=0 的墓碑引用与数据块",
            "reclaim_block_count": len(reclaim_items),
        }
    ]
    for merge_index in range(1, len(versions)):
        merge_schedule.append(
            {
                "op_id": f"MERGE-{merge_index:04d}",
                "seq_order": merge_index,
                "kind": "merge_pair",
                "description": (
                    f"左折叠第 {merge_index} 步：合并累计层与原始层 "
                    f"L{versions[merge_index]}（边界 B-{merge_index:04d}）"
                ),
                "boundary_id": f"B-{merge_index:04d}",
            }
        )

    eligible_boundaries = sum(1 for item in boundary_analyses if item["eligible_before_reclaim"])
    return {
        "rule": MERGE_RULE_TEXT,
        "version_count": len(versions),
        "boundary_count": len(boundary_analyses),
        "eligible_boundary_count_before_reclaim": eligible_boundaries,
        "deferred_boundary_count_before_reclaim": len(boundary_analyses) - eligible_boundaries,
        "reclamation_plan": {
            "reason_code": "REFCOUNT_ZERO_NO_LIVE_SNAPSHOT",
            "reason_text": "引用计数为零且无存活快照引用",
            "count": len(reclaim_items),
            "items": reclaim_items,
        },
        "boundary_analyses": boundary_analyses,
        "merge_schedule": merge_schedule,
        "execution_policy": (
            "先执行 OP-RECLAIM 完成墓碑回收；随后引擎在每次合并前执行资格门禁，"
            "若作用域仍存在 status=active 的 deleted_exclusive 块则以 E_MERGE_BLOCKED 拒绝；"
            "所有 refcount>0 的原块保留，目标版本经 version_redirects 重定向到保留块。"
        ),
    }


def check_merge_gate(
    scope_block_ids: list[str],
    refcounts: dict[str, dict[str, Any]],
    block_status: dict[str, str],
) -> list[dict[str, Any]]:
    """Return active deleted-exclusive blocks that block a merge."""
    violations: list[dict[str, Any]] = []
    for bid in scope_block_ids:
        rc = refcounts.get(bid)
        if rc is None:
            continue
        if rc["classification"] == "deleted_exclusive" and block_status.get(bid, "active") == "active":
            violations.append(
                {
                    "block_id": bid,
                    "key": rc["key"],
                    "seq": rc["seq"],
                    "deleted_versions": rc["deleted_versions"],
                }
            )
    return violations
