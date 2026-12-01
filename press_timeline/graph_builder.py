"""Build the versioned event relation graph and human-readable graph views."""

from __future__ import annotations

from typing import Any

from . import GRAPH_FORMAT, GRAPH_SCHEMA_VERSION
from .dates import interval_overlaps


class GraphDSU:
    def __init__(self, items: list[str]) -> None:
        self.parent = {item: item for item in items}

    def find(self, item: str) -> str:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != item:
            nxt = self.parent[item]
            self.parent[item] = root
            item = nxt
        return root

    def union(self, left: str, right: str) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def build_relation_graph(
    events: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    clusters: list[dict[str, Any]],
    ambiguous_pairs: list[dict[str, Any]],
    source_fingerprint: dict[str, str],
) -> dict[str, Any]:
    before_edges: list[dict[str, Any]] = []
    sync_edges: list[dict[str, Any]] = []
    dsu = GraphDSU([event["event_id"] for event in events])
    edge_number = 0

    timed_events = [event for event in events if event.get("time_interval")]
    for index, earlier_event in enumerate(events):
        interval_a = earlier_event.get("time_interval")
        if not interval_a:
            continue
        for later_event in events[index + 1:]:
            interval_b = later_event.get("time_interval")
            if not interval_b:
                continue
            edge_number += 1
            edge_id = f"EDGE-{edge_number:04d}"
            if interval_overlaps(
                interval_a["date_start"], interval_a["date_end"],
                interval_b["date_start"], interval_b["date_end"],
            ):
                sync_edges.append(
                    {
                        "edge_id": f"SYNC-{len(sync_edges) + 1:04d}",
                        "edge_kind": "co_temporal",
                        "directed": False,
                        "source": earlier_event["event_id"],
                        "target": later_event["event_id"],
                        "relation": "interval_overlap_or_same_day",
                        "basis": {
                            "source_interval": interval_a,
                            "target_interval": interval_b,
                            "rule": "闭区间相交（含同日）即建立无向共时边",
                        },
                    }
                )
                dsu.union(earlier_event["event_id"], later_event["event_id"])
            elif interval_a["date_end"] < interval_b["date_start"]:
                before_edges.append(
                    {
                        "edge_id": f"BEFORE-{len(before_edges) + 1:04d}",
                        "edge_kind": "temporal_before",
                        "directed": True,
                        "source": earlier_event["event_id"],
                        "target": later_event["event_id"],
                        "relation": "before",
                        "basis": {
                            "earlier_event_id": earlier_event["event_id"],
                            "later_event_id": later_event["event_id"],
                            "earlier_interval": interval_a,
                            "later_interval": interval_b,
                            "rule": "较早区间上界严格小于较晚区间下界",
                        },
                    }
                )
            elif interval_b["date_end"] < interval_a["date_start"]:
                before_edges.append(
                    {
                        "edge_id": f"BEFORE-{len(before_edges) + 1:04d}",
                        "edge_kind": "temporal_before",
                        "directed": True,
                        "source": later_event["event_id"],
                        "target": earlier_event["event_id"],
                        "relation": "before",
                        "basis": {
                            "earlier_event_id": later_event["event_id"],
                            "later_event_id": earlier_event["event_id"],
                            "earlier_interval": interval_b,
                            "later_interval": interval_a,
                            "rule": "较早区间上界严格小于较晚区间下界",
                        },
                    }
                )

    components: dict[str, list[str]] = {}
    for event in timed_events:
        root = dsu.find(event["event_id"])
        components.setdefault(root, []).append(event["event_id"])

    event_by_id = {event["event_id"]: event for event in events}
    co_temporal_groups: list[dict[str, Any]] = []
    for group_number, members in enumerate(
        sorted(components.values(), key=lambda items: min(event_by_id[e]["time_interval"]["date_start"] for e in items)),
        start=1,
    ):
        if len(members) < 2:
            continue
        starts = [event_by_id[e]["time_interval"]["date_start"] for e in members]
        ends = [event_by_id[e]["time_interval"]["date_end"] for e in members]
        co_temporal_groups.append(
            {
                "group_id": f"SYNC-G{group_number:03d}",
                "group_type": "co_temporal_interval_overlap",
                "direction": "undirected",
                "member_event_ids": sorted(
                    members,
                    key=lambda event_id: (
                        event_by_id[event_id]["time_interval"]["date_start"],
                        event_id,
                    ),
                ),
                "interval_union": {
                    "date_start": min(starts),
                    "date_end": max(ends),
                },
                "reason": "成员事件的归一闭区间存在交集或同日；粗粒度年纪区间会形成较宽共时组",
            }
        )

    unresolved_groups: list[dict[str, Any]] = []
    for event in events:
        if not event.get("time_interval"):
            reason = (
                "事件绑定了时间说法但全部未归一"
                if event.get("time_status") == "unresolved"
                else "事件句及其邻近上下文没有可用时间锚点"
            )
            unresolved_groups.append(
                {
                    "group_id": f"UNK-G{len(unresolved_groups) + 1:03d}",
                    "group_type": "time_unknown_singleton",
                    "direction": "unordered",
                    "member_event_ids": [event["event_id"]],
                    "report_block_id": event["block_id"],
                    "time_status": event.get("time_status"),
                    "reason": reason,
                    "source_coordinates": event.get("source_coordinates"),
                }
            )

    timeline = [
        {
            "event_id": event["event_id"],
            "block_id": event["block_id"],
            "event_type": event["event_type"],
            "text": event["text"],
            "date_start": event["time_interval"]["date_start"] if event.get("time_interval") else None,
            "date_end": event["time_interval"]["date_end"] if event.get("time_interval") else None,
            "time_status": event.get("time_status"),
        }
        for event in sorted(
            events,
            key=lambda item: (
                (item.get("time_interval") or {}).get("date_start") or "9999-12-31",
                item["event_id"],
            ),
        )
    ]

    return {
        "format": GRAPH_FORMAT,
        "schema_version": GRAPH_SCHEMA_VERSION,
        "generated_by": "press_timeline",
        "anchor_policy": "issue_publication_date_is_unique_conversion_anchor",
        "source_fingerprint": source_fingerprint,
        "counts": {
            "events": len(events),
            "temporal_before_edges": len(before_edges),
            "co_temporal_edges": len(sync_edges),
            "co_temporal_groups": len(co_temporal_groups),
            "unresolved_groups": len(unresolved_groups),
            "merge_clusters": len(clusters),
            "ambiguous_report_pairs": len(ambiguous_pairs),
            "pair_decisions": len(decisions),
        },
        "nodes": events,
        "temporal_before_edges": before_edges,
        "co_temporal_edges": sync_edges,
        "co_temporal_groups": co_temporal_groups,
        "unresolved_groups": unresolved_groups,
        "report_merge_clusters": clusters,
        "ambiguous_report_pairs": ambiguous_pairs,
        "timeline": timeline,
    }


def render_dot(graph: dict[str, Any]) -> str:
    lines = ["digraph PressTimeline {", "  rankdir=LR;", "  node [shape=box, style=rounded, fontname=\"Noto Sans CJK SC\"];", "  edge [fontname=\"Noto Sans CJK SC\"];"]
    for event in graph["nodes"]:
        interval = event.get("time_interval") or {}
        date_label = interval.get("date_start") or event.get("time_status", "unknown")
        label = f"{event['event_id']}\\n{event.get('event_type', '')}\\n{date_label}"
        color = "#d9ead3" if event.get("time_status") == "converted" else "#f4cccc"
        lines.append(f'  "{event["event_id"]}" [label="{label}", fillcolor="{color}", style="filled,rounded"];')
    for edge in graph["temporal_before_edges"]:
        lines.append(
            f'  "{edge["source"]}" -> "{edge["target"]}" [label="before", color="#cc0000", penwidth=1.2];'
        )
    for edge in graph["co_temporal_edges"]:
        lines.append(
            f'  "{edge["source"]}" -- "{edge["target"]}" [label="sync", color="#2b7cd3", style=dashed, penwidth=1.0];'
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def render_graph_markdown(graph: dict[str, Any]) -> str:
    lines = [
        "# 事件关系图",
        "",
        f"- 图谱版本：`{graph['format']}` / `{graph['schema_version']}`",
        f"- 事件节点：{graph['counts']['events']}",
        f"- 有向先后边：{graph['counts']['temporal_before_edges']}",
        f"- 无向共时边：{graph['counts']['co_temporal_edges']}",
        f"- 共时分组：{graph['counts']['co_temporal_groups']}",
        f"- 无法排序分组：{graph['counts']['unresolved_groups']}",
        f"- 跨期合并簇：{graph['counts']['merge_clusters']}",
        f"- 歧义报道对：{graph['counts']['ambiguous_report_pairs']}",
        "",
        "## 时间主线",
        "",
        "| 事件 | 报道块 | 类型 | 归一区间 | 状态 |",
        "|---|---|---|---|---|",
    ]
    for item in graph["timeline"]:
        interval = (
            f"{item['date_start']} ~ {item['date_end']}"
            if item["date_start"]
            else "未归一/无锚点"
        )
        lines.append(
            f"| `{item['event_id']}` | `{item['block_id']}` | {item['event_type']} | {interval} | {item['time_status']} |"
        )
    lines.extend(["", "## 共时分组", ""])
    for group in graph["co_temporal_groups"]:
        lines.append(
            f"- `{group['group_id']}`：{', '.join('`' + member + '`' for member in group['member_event_ids'])}"
            f"；并集 {group['interval_union']['date_start']} ~ {group['interval_union']['date_end']}"
        )
    lines.extend(["", "## 无法排序分组", ""])
    for group in graph["unresolved_groups"]:
        lines.append(
            f"- `{group['group_id']}`：`{group['member_event_ids'][0]}`（`{group['report_block_id']}`）；{group['reason']}"
        )
    lines.extend(["", "## 跨期合并簇", ""])
    for cluster in graph["report_merge_clusters"]:
        lines.append(
            f"- `{cluster['cluster_id']}`：报道 {', '.join('`' + block_id + '`' for block_id in cluster['report_block_ids'])}"
        )
    lines.extend(["", "## 歧义报道对", ""])
    for pair in graph["ambiguous_report_pairs"]:
        lines.append(
            f"- `{pair['a_block_id']}` ↔ `{pair['b_block_id']}`：{pair['decision']}；"
            + "；".join(pair["conflict_points"] or pair["similarity_evidence"][-2:])
        )
    return "\n".join(lines) + "\n"
