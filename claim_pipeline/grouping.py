"""近重复分组：余弦阈值图连通分量 + 同源单证强制同组。

分组规则（全部确定性）：
1. 两两余弦相似度 >= 阈值则连边；
2. 同一 source_doc_id 的样本无条件连边（业务硬约束，即使相似度低于阈值）；
3. 并查集求连通分量，每个分量为一个组；
4. 组号按组内最小 sample_id 升序分配 G001、G002...；
5. 代表样本取与组中心（均值向量）L2 范数距离最小者；数值并列（1e-12 容差）时
   依次按“与中心余弦相似度更高”“sample_id 升序”裁定。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import numpy as np

from .similarity import centroid, cosine_similarity, l2_norm

TIE_ROUND_DIGITS = 12


class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.size = [1] * n

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != x:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> int:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if self.size[ra] < self.size[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.size[ra] += self.size[rb]
        return ra


def _source_distribution(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counter = Counter(m["source_doc_id"] or "__UNKNOWN_SOURCE__" for m in members)
    ordered = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    return [
        {"source_doc_id": source_id, "sample_count": count}
        for source_id, count in ordered
    ]


def _select_representative(
    members: list[dict[str, Any]],
    center: np.ndarray,
) -> tuple[str, list[dict[str, Any]]]:
    """返回代表样本 id 与带中心度量的成员明细（按 sample_id 升序）。"""
    enriched: list[dict[str, Any]] = []
    for member in members:
        vec = member["vector"]
        distance = float(np.linalg.norm(vec - center))
        cos_to_center = cosine_similarity(vec, center)
        enriched.append(
            {
                "sample_id": member["sample_id"],
                "event_type": member["event_type"],
                "source_doc_id": member["source_doc_id"],
                "vector_norm": round(l2_norm(vec), 10),
                "distance_to_center": distance,
                "cosine_to_center": cos_to_center,
            }
        )

    # 主键：到组中心的范数距离；1e-12 量化视为数值并列；
    # 并列时优先中心余弦更高，最终按 sample_id 升序（字典序）裁定。
    def sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
        return (
            round(row["distance_to_center"], TIE_ROUND_DIGITS),
            -round(row["cosine_to_center"], TIE_ROUND_DIGITS),
            row["sample_id"],
        )

    enriched.sort(key=sort_key)
    representative_id = enriched[0]["sample_id"]
    for row in enriched:
        row["is_representative"] = row["sample_id"] == representative_id
    return representative_id, enriched


def build_groups(
    valid_samples: list[dict[str, Any]],
    sim_matrix: np.ndarray,
    threshold: float,
) -> list[dict[str, Any]]:
    """构建全部组（含单样本独立组），返回按组号有序的组字典列表。"""
    n = len(valid_samples)
    uf = UnionFind(n)

    # 1) 阈值相似度连边
    similarity_edges = 0
    for i in range(n):
        for j in range(i + 1, n):
            if float(sim_matrix[i, j]) >= threshold:
                uf.union(i, j)
                similarity_edges += 1

    # 2) 同源单证强制同组（硬约束，记录强制边）
    source_first: dict[str, int] = {}
    source_edges = 0
    for idx, sample in enumerate(valid_samples):
        source_id = sample["source_doc_id"]
        if not source_id:
            continue
        if source_id not in source_first:
            source_first[source_id] = idx
        else:
            if uf.union(source_first[source_id], idx) != uf.find(source_first[source_id]):
                source_edges += 1

    # 3) 收集连通分量
    components: dict[int, list[int]] = {}
    for idx in range(n):
        root = uf.find(idx)
        components.setdefault(root, []).append(idx)

    raw_groups: list[list[int]] = []
    for indices in components.values():
        indices.sort(key=lambda i: valid_samples[i]["sample_id"])
        raw_groups.append(indices)
    # 组顺序：组内最小 sample_id 升序
    raw_groups.sort(key=lambda indices: valid_samples[indices[0]]["sample_id"])

    groups: list[dict[str, Any]] = []
    for group_number, indices in enumerate(raw_groups, start=1):
        group_id = f"G{group_number:03d}"
        members = [valid_samples[i] for i in indices]
        vectors = [m["vector"] for m in members]
        center = centroid(vectors)
        representative_id, member_rows = _select_representative(members, center)

        sim_values = [
            float(sim_matrix[indices[a], indices[b]])
            for a in range(len(indices))
            for b in range(a + 1, len(indices))
        ]
        source_dist = _source_distribution(members)
        source_ids = [item["source_doc_id"] for item in source_dist]
        event_types = [m["event_type"] for m in members]
        event_counter = Counter(event_types)
        unique_events = sorted(event_counter)
        group_event = event_counter.most_common(1)[0][0]

        rep_row = next(row for row in member_rows if row["sample_id"] == representative_id)

        # 组内是否存在“同源但相似度低于阈值”的强制合并，供复核追溯
        forced_by_source = False
        for source_id in source_ids:
            source_indices = [
                i for i, m in enumerate(members) if m["source_doc_id"] == source_id
            ]
            for a_pos in range(len(source_indices)):
                for b_pos in range(a_pos + 1, len(source_indices)):
                    ia = indices[source_indices[a_pos]]
                    ib = indices[source_indices[b_pos]]
                    if float(sim_matrix[ia, ib]) < threshold:
                        forced_by_source = True

        groups.append(
            {
                "group_id": group_id,
                "group_kind": "duplicate" if len(members) >= 2 else "independent",
                "is_duplicate_group": len(members) >= 2,
                "event_type": group_event,
                "event_types": unique_events,
                "label_conflict": len(unique_events) > 1,
                "sample_count": len(members),
                "source_doc_count": len(source_ids),
                "source_doc_ids": source_ids,
                "source_distribution": source_dist,
                "member_sample_ids": [m["sample_id"] for m in members],
                "representative_id": representative_id,
                "representative_metrics": {
                    "distance_to_center": rep_row["distance_to_center"],
                    "cosine_to_center": rep_row["cosine_to_center"],
                    "vector_norm": rep_row["vector_norm"],
                },
                "redundant_sample_ids": [
                    m["sample_id"] for m in members if m["sample_id"] != representative_id
                ],
                "pairwise_min_cosine": round(min(sim_values), 6) if sim_values else 1.0,
                "pairwise_mean_cosine": round(sum(sim_values) / len(sim_values), 6)
                if sim_values
                else 1.0,
                "similarity_edge_count": similarity_edges,
                "source_constraint_edge_count": source_edges,
                "forced_by_source": forced_by_source,
                "members": member_rows,
                "_center": center,
            }
        )
    return groups
