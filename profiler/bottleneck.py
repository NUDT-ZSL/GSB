"""瓶颈节点排序与课题组调度配额调整建议。"""

from __future__ import annotations

from .common import byte_key


def _node_group_shares(declaration: dict, node_id: str) -> dict:
    """读取节点上各课题组份额（千分比）；缺省按可分配份额均分。"""
    node_payload = next(node for node in declaration["nodes"] if node["node_id"] == node_id)
    allocatable = node_payload.get("allocatable_share_permille", 1000)
    raw = node_payload.get("group_shares_permille")
    if raw:
        return {"allocatable": allocatable, "shares": dict(raw)}
    group_ids = sorted({group["group_id"] for group in declaration["groups"]}, key=byte_key)
    base = allocatable // len(group_ids)
    shares = {group_id: base for group_id in group_ids}
    head = group_ids[0]
    shares[head] += allocatable - base * len(group_ids)
    return {"allocatable": allocatable, "shares": shares}


def build_bottlenecks(
    declaration: dict,
    contention_result: dict,
    node_hotspots: list[dict],
    stage_hotspots: list[dict],
    contention_threshold: int,
) -> list[dict]:
    hotspot_rows = {row["node_id"]: row for row in node_hotspots}
    stages_by_node: dict[str, set] = {}
    for row in stage_hotspots:
        stages_by_node.setdefault(row["node_id"], set()).add(row["stage_key"])

    rows = []
    all_nodes = [node["node_id"] for node in declaration["nodes"]]
    union_duration = contention_result["contention_union_duration"]
    frequency = contention_result["contention_frequency"]

    for node_id in sorted(all_nodes, key=byte_key):
        share_payload = _node_group_shares(declaration, node_id)
        shares = share_payload["shares"]
        allocatable = share_payload["allocatable"]
        node_frequency = frequency.get(node_id, {})
        quota_step = declaration.get("quota_step_permille", 10)

        proposals = []
        for group_id in sorted(shares, key=byte_key):
            count = node_frequency.get(group_id, 0)
            current = shares[group_id]
            if count > contention_threshold:
                # 超过阈值即按下调步长给出整数下调幅度，且不得超过当前份额
                cut = min(current, quota_step)
            else:
                cut = 0
            proposals.append(
                {
                    "group_id": group_id,
                    "contention_count": count,
                    "current_share_permille": current,
                    "recommended_cut_permille": cut,
                    "recommended_share_permille": current - cut,
                    "over_threshold": count > contention_threshold,
                }
            )

        remaining_total = sum(item["recommended_share_permille"] for item in proposals)
        resolvable = remaining_total >= allocatable
        rows.append(
            {
                "node_id": node_id,
                "contention_total_duration": union_duration.get(node_id, 0),
                "hotspot_stage_count": len(stages_by_node.get(node_id, set())),
                "hotspot_node_score": hotspot_rows.get(node_id, {}).get("hotspot_score", 0),
                "contention_frequency": node_frequency,
                "allocatable_share_permille": allocatable,
                "quota_proposals": proposals,
                "remaining_share_sum_permille": remaining_total,
                "quota_resolvable": resolvable,
                "status": "OK" if resolvable else "QUOTA_INSUFFICIENT",
            }
        )

    # 字典序：争用总时长降序、热点阶段数降序、节点标识字节序
    rows.sort(
        key=lambda row: (
            -row["contention_total_duration"],
            -row["hotspot_stage_count"],
            byte_key(row["node_id"]),
        )
    )
    for index, row in enumerate(rows):
        row["rank"] = index + 1
    return rows
