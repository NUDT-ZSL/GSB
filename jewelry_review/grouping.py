"""按框位交并比/空间邻近对候选做并查集分组，并标记组内类别矛盾。

分组以“同一物理缺陷位置”为目标：IoU 达到阈值、中心足够近、框间隙足够小
或小框被大框高度包含即链接。类别不作为拆分组的条件——恰恰相反，同一位置
上的不同类别候选（崩边 vs 划痕、表面瑕疵 vs 线性裂隙）必须进入同一组，
才能产生类别矛盾标记与后续冲突裁决。
"""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np

from .geometry import boxes_link, center_distance_px, iou_xyxy, intersection_over_min_area


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != x:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


def _cluster_span_px(members: List[Dict[str, Any]], locs: List[int]) -> float:
    x1 = min(members[i]["bbox_xyxy"][0] for i in locs)
    y1 = min(members[i]["bbox_xyxy"][1] for i in locs)
    x2 = max(members[i]["bbox_xyxy"][2] for i in locs)
    y2 = max(members[i]["bbox_xyxy"][3] for i in locs)
    return float(np.hypot(x2 - x1, y2 - y1))


def _strict_link(candidate_a: Dict[str, Any], candidate_b: Dict[str, Any], group_cfg: Dict[str, Any]) -> bool:
    """大簇二次切分时使用的严格局部链接：要求实质重叠、中心很近或近尺度包含。"""
    box_a = candidate_a["bbox_xyxy"]
    box_b = candidate_b["bbox_xyxy"]
    if iou_xyxy(box_a, box_b) >= float(group_cfg.get("split_iou_link", 0.30)):
        return True
    if center_distance_px(box_a, box_b) <= float(group_cfg.get("split_center_px", 30)):
        return True
    area_a = max(0, box_a[2] - box_a[0]) * max(0, box_a[3] - box_a[1])
    area_b = max(0, box_b[2] - box_b[0]) * max(0, box_b[3] - box_b[1])
    area_ratio = min(area_a, area_b) / max(area_a, area_b) if max(area_a, area_b) > 0 else 0.0
    if intersection_over_min_area(box_a, box_b) >= 0.85 and area_ratio >= 0.60:
        return True
    return False


def _split_oversized_clusters(
    members: List[Dict[str, Any]],
    clusters: List[List[int]],
    group_cfg: Dict[str, Any],
) -> List[List[int]]:
    """对空间跨度过大的并查集簇按严格局部链接二次切分，避免结构候选链把
    不同物理缺陷串成一个组；刻意重叠的相邻缺陷跨度通常小于上限，仍保持同组。"""
    max_span = float(group_cfg.get("max_group_span_px", 170))
    expanded: List[List[int]] = []
    for locs in clusters:
        if len(locs) <= 1 or _cluster_span_px(members, locs) <= max_span:
            expanded.append(locs)
            continue
        sub_uf = _UnionFind(len(locs))
        for a in range(len(locs)):
            for b in range(a + 1, len(locs)):
                if _strict_link(members[locs[a]], members[locs[b]], group_cfg):
                    sub_uf.union(a, b)
        sub_clusters: Dict[int, List[int]] = {}
        for local_index, member_index in enumerate(locs):
            sub_clusters.setdefault(sub_uf.find(local_index), []).append(member_index)
        expanded.extend(sub_clusters.values())
    return expanded


def group_candidates(candidates: List[Dict[str, Any]], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    group_cfg = cfg["grouping"]
    image_size = int(cfg["sample"]["image_size"])
    by_image: Dict[str, List[int]] = {}
    for idx, cand in enumerate(candidates):
        by_image.setdefault(cand["image_id"], []).append(idx)

    groups: List[Dict[str, Any]] = []
    for image_id, indices in sorted(by_image.items()):
        members = [candidates[i] for i in indices]
        uf = _UnionFind(len(members))
        pair_marks: List[Dict[str, Any]] = []
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                ca, cb = members[a], members[b]
                iou = iou_xyxy(ca["bbox_xyxy"], cb["bbox_xyxy"])
                linked = boxes_link(ca["bbox_xyxy"], cb["bbox_xyxy"], group_cfg, image_size)
                category_conflict = ca["category"] != cb["category"]
                if linked:
                    uf.union(a, b)
                pair_marks.append({
                    "candidate_a": ca["candidate_id"],
                    "candidate_b": cb["candidate_id"],
                    "iou": round(iou, 4),
                    "linked": bool(linked),
                    "same_category": not category_conflict,
                    "category_conflict": bool(category_conflict),
                    "categories": [ca["category"], cb["category"]],
                })
        clusters: Dict[int, List[int]] = {}
        for local_idx in range(len(members)):
            clusters.setdefault(uf.find(local_idx), []).append(local_idx)

        cluster_list = _split_oversized_clusters(members, list(clusters.values()), group_cfg)
        cluster_list = sorted(cluster_list, key=lambda locs: (
            min(members[i]["bbox_xyxy"][1] for i in locs),
            min(members[i]["bbox_xyxy"][0] for i in locs),
            min(members[i]["candidate_id"] for i in locs),
        ))
        for group_seq, locs in enumerate(cluster_list, start=1):
            group_id = f"{image_id}-G{group_seq:02d}"
            member_ids: List[str] = []
            categories = []
            for local_idx in sorted(locs, key=lambda i: members[i]["candidate_id"]):
                cand = members[local_idx]
                cand["group_id"] = group_id
                member_ids.append(cand["candidate_id"])
                categories.append(cand["category"])
            member_set = set(member_ids)
            within_pairs = [p for p in pair_marks if p["candidate_a"] in member_set and p["candidate_b"] in member_set]
            max_iou = max((p["iou"] for p in within_pairs), default=0.0)
            category_set = sorted(set(categories))
            group = {
                "group_id": group_id,
                "image_id": image_id,
                "group_index_in_image": group_seq,
                "member_count": len(member_ids),
                "member_candidate_ids": member_ids,
                "member_categories": categories,
            "members": [
                {
                    "candidate_id": members[i]["candidate_id"],
                    "category": members[i]["category"],
                    "bbox_xyxy": members[i]["bbox_xyxy"],
                    "confidence": members[i]["confidence"],
                    "source_profile": members[i]["source_profile"],
                }
                for i in sorted(locs, key=lambda i: members[i]["candidate_id"])
            ],
                "category_set": category_set,
                "has_category_contradiction": len(category_set) > 1,
                "max_pair_iou": round(max_iou, 4),
                "pair_marks": sorted(within_pairs, key=lambda p: (-p["iou"], p["candidate_a"], p["candidate_b"])),
                "review_pair_iou_threshold": float(group_cfg["review_pair_iou"]),
                "has_overlap_flag": bool(max_iou >= float(group_cfg["review_pair_iou"])),
            }
            groups.append(group)
    groups.sort(key=lambda g: g["group_id"])
    return groups


def groups_by_id(groups: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {g["group_id"]: g for g in groups}
