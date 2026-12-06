"""同水层近时高相似重复视野的判定与合并。

判定条件（同时满足）：
1. 同一采水深度且拍摄时间差 <= dedup_time_window_s；
2. 降采样灰度图内容相似度 >= dedup_content_sim_min（NCC+MAD）；
3. 检测框按 IoU 贪心匹配的重叠比例 >= dedup_det_overlap_min。
并用并查集把传递性重复关系归为一组，组内保留质量最高的一张计数。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .cvops import greedy_box_matches, image_similarity, sobel_energy
from .detector import FieldDetection


@dataclass
class DuplicatePair:
    field_a: str
    field_b: str
    depth_m: float
    time_delta_s: float
    content_sim: float
    ncc: float
    mad: float
    detection_overlap_ratio: float
    matched_boxes: int
    max_boxes: int
    mean_iou: float
    is_duplicate: bool
    reasons: list[str] = field(default_factory=list)

    def to_row(self) -> dict:
        return {
            "field_a": self.field_a,
            "field_b": self.field_b,
            "depth_m": self.depth_m,
            "time_delta_s": round(self.time_delta_s, 1),
            "content_sim": round(self.content_sim, 4),
            "ncc": round(self.ncc, 4),
            "mad": round(self.mad, 2),
            "detection_overlap_ratio": round(self.detection_overlap_ratio, 4),
            "matched_boxes": self.matched_boxes,
            "max_boxes": self.max_boxes,
            "mean_iou": round(self.mean_iou, 4),
            "is_duplicate": self.is_duplicate,
            "trigger": ";".join(self.reasons),
        }


@dataclass
class DuplicateGroup:
    group_id: str
    depth_m: float
    keeper: str
    members: list[str]
    merged: list[str]
    pairs: list[DuplicatePair]

    def to_row(self) -> dict:
        return {
            "group_id": self.group_id,
            "depth_m": self.depth_m,
            "kept_field_id": self.keeper,
            "merged_field_ids": ";".join(self.merged),
            "members": ";".join(self.members),
            "member_count": len(self.members),
            "min_content_sim": round(min(p.content_sim for p in self.pairs), 4),
            "min_det_overlap": round(min(p.detection_overlap_ratio for p in self.pairs), 4),
            "max_time_delta_s": round(max(p.time_delta_s for p in self.pairs), 1),
            "pair_detail": " | ".join(
                f"{p.field_a}-{p.field_b}:sim={p.content_sim:.3f},"
                f"overlap={p.detection_overlap_ratio:.3f},dt={p.time_delta_s:.0f}s"
                for p in self.pairs
            ),
        }


def choose_keeper(
    member_ids: list[str],
    result_by_id: dict[str, FieldDetection],
    config: Config,
) -> str:
    """组内保留综合质量最高的视野：检测均值置信度与索贝尔清晰度各占一半，
    平局时取拍摄时间更早、编号更小者（重复调焦图通常更模糊）。"""
    def quality(field_id: str) -> tuple[float, float, object, str]:
        result = result_by_id[field_id]
        sharpness = float(sobel_energy(result.denoised_u8))
        sharpness_norm = min(1.0, sharpness / max(1.0, config.keeper_sharpness_ref))
        score = 0.5 * result.mean_confidence() + 0.5 * sharpness_norm
        return (-score, -result.mean_confidence(), result.record.timestamp, field_id)

    return sorted(
        member_ids,
        key=quality,
    )[0]


def evaluate_pairs(results: list[FieldDetection], config: Config) -> list[DuplicatePair]:
    pairs: list[DuplicatePair] = []
    for i, left in enumerate(results):
        for right in results[i + 1:]:
            if abs(left.record.depth_m - right.record.depth_m) > 1e-9:
                continue
            time_delta = abs(
                (left.record.timestamp - right.record.timestamp).total_seconds()
            )
            similarity = image_similarity(
                left.corrected_u8, right.corrected_u8, config.sim_downscale_width
            )
            matches = greedy_box_matches(
                left.detection_boxes(), right.detection_boxes(), config.dedup_iou_match_min
            )
            max_boxes = max(len(left.detections), len(right.detections), 1)
            overlap_ratio = len(matches) / max_boxes
            mean_iou = (
                sum(match[2] for match in matches) / len(matches) if matches else 0.0
            )

            reasons = []
            if time_delta <= config.dedup_time_window_s:
                reasons.append("time_close")
            if similarity["content_sim"] >= config.dedup_content_sim_min:
                reasons.append("content_similar")
            if overlap_ratio >= config.dedup_det_overlap_min:
                reasons.append("box_overlap")
            is_duplicate = (
                time_delta <= config.dedup_time_window_s
                and similarity["content_sim"] >= config.dedup_content_sim_min
                and overlap_ratio >= config.dedup_det_overlap_min
            )
            pairs.append(
                DuplicatePair(
                    field_a=left.field_id,
                    field_b=right.field_id,
                    depth_m=left.record.depth_m,
                    time_delta_s=time_delta,
                    content_sim=similarity["content_sim"],
                    ncc=similarity["ncc"],
                    mad=similarity["mad"],
                    detection_overlap_ratio=overlap_ratio,
                    matched_boxes=len(matches),
                    max_boxes=max_boxes,
                    mean_iou=mean_iou,
                    is_duplicate=is_duplicate,
                    reasons=reasons,
                )
            )
    return pairs


def find_duplicate_groups(
    results: list[FieldDetection],
    config: Config,
) -> tuple[list[DuplicateGroup], list[DuplicatePair]]:
    pairs = evaluate_pairs(results, config)
    duplicate_edges = [pair for pair in pairs if pair.is_duplicate]

    parent: dict[str, str] = {result.field_id: result.field_id for result in results}

    def find(node: str) -> str:
        root = node
        while parent[root] != root:
            root = parent[root]
        while parent[node] != node:
            nxt = parent[node]
            parent[node] = root
            node = nxt
        return root

    def union(a: str, b: str) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    for pair in duplicate_edges:
        union(pair.field_a, pair.field_b)

    by_root: dict[str, list[str]] = {}
    for result in results:
        by_root.setdefault(find(result.field_id), []).append(result.field_id)

    result_by_id = {result.field_id: result for result in results}
    groups: list[DuplicateGroup] = []
    group_index = 0
    for members in by_root.values():
        if len(members) < 2:
            continue
        group_index += 1
        member_set = set(members)
        group_pairs = [
            pair for pair in duplicate_edges
            if pair.field_a in member_set and pair.field_b in member_set
        ]
        keeper = choose_keeper(members, result_by_id, config)
        merged = sorted(field_id for field_id in members if field_id != keeper)
        depth = result_by_id[keeper].record.depth_m
        groups.append(
            DuplicateGroup(
                group_id=f"DUP-{group_index:02d}",
                depth_m=depth,
                keeper=keeper,
                members=sorted(members),
                merged=merged,
                pairs=group_pairs,
            )
        )
    groups.sort(key=lambda group: group.group_id)
    return groups, pairs


def kept_field_ids(results: list[FieldDetection], groups: list[DuplicateGroup]) -> set[str]:
    merged = {field_id for group in groups for field_id in group.merged}
    return {result.field_id for result in results if result.field_id not in merged}
