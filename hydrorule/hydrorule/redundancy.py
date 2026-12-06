"""规则两两触发时段重叠度与冗余规则组归并。"""

from typing import Any, Dict, List, Sequence, Tuple

from .segments import jaccard, merge


class _UnionFind:
    def __init__(self, items: Sequence[str]):
        self.parent = {item: item for item in items}

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: str, right: str) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left != root_right:
            self.parent[root_right] = root_left


def analyze_redundancy(
    rule_ids: Sequence[str],
    rule_segments: Dict[str, List[Tuple[int, int]]],
    coverage_total: Dict[str, Dict[str, Any]],
    overlap_threshold: float,
) -> Dict[str, Any]:
    """在整个分析时域上计算两两 Jaccard 重叠度并归并连通规则。"""
    ordered_ids = sorted(rule_ids)
    merged_segments = {
        rule_id: merge(rule_segments.get(rule_id, [])) for rule_id in ordered_ids
    }
    matrix: Dict[str, Dict[str, float]] = {}
    pairs: List[Dict[str, Any]] = []
    union_find = _UnionFind(ordered_ids)

    for index, left_id in enumerate(ordered_ids):
        matrix[left_id] = {}
        for right_id in ordered_ids:
            if left_id == right_id:
                overlap = 1.0 if merged_segments[left_id] else 0.0
            else:
                overlap = jaccard(
                    merged_segments[left_id], merged_segments[right_id]
                )
            matrix[left_id][right_id] = round(overlap, 6)

        for right_id in ordered_ids[index + 1:]:
            overlap = matrix[left_id][right_id]
            if overlap > overlap_threshold:
                union_find.union(left_id, right_id)
                pairs.append({
                    "rules": [left_id, right_id],
                    "overlap": overlap,
                    "threshold": overlap_threshold,
                })

    groups_map: Dict[str, List[str]] = {}
    for rule_id in ordered_ids:
        groups_map.setdefault(union_find.find(rule_id), []).append(rule_id)
    groups: List[Dict[str, Any]] = []
    for member_ids in groups_map.values():
        if len(member_ids) < 2:
            continue
        min_coverage = min(
            coverage_total[rule_id]["coverage"] for rule_id in member_ids
        )
        low_coverage_members = [
            rule_id for rule_id in member_ids
            if coverage_total[rule_id]["coverage"] == min_coverage
        ]
        groups.append({
            "member_ids": sorted(member_ids),
            "low_coverage_members": sorted(low_coverage_members),
            "min_coverage": min_coverage,
            "threshold": overlap_threshold,
        })
    groups.sort(key=lambda group: group["member_ids"])
    return {
        "overlap_threshold": overlap_threshold,
        "matrix": matrix,
        "redundant_pairs": pairs,
        "redundant_groups": groups,
    }

