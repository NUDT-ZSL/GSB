"""把超差关键点按部件与空间邻近性聚合成候选损伤区域并排序。"""
from __future__ import annotations

import numpy as np

CLUSTER_RADIUS_M = 0.60


def _priority_label(max_ratio: float) -> str:
    if max_ratio >= 3.0:
        return "P1-紧急复核"
    if max_ratio >= 1.5:
        return "P2-优先复核"
    return "P3-常规复核"


def _cluster_ids(kp_records: list[dict], radius: float) -> list[list[dict]]:
    """同一部件内按欧氏距离做并查集聚类（链式邻近）。"""
    n = len(kp_records)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    xyz = [np.asarray(r["measured_xyz"], dtype=np.float64) for r in kp_records]
    for i in range(n):
        for j in range(i + 1, n):
            if np.linalg.norm(xyz[i] - xyz[j]) <= radius:
                union(i, j)
    groups: dict[int, list[dict]] = {}
    for i, rec in enumerate(kp_records):
        groups.setdefault(find(i), []).append(rec)
    return list(groups.values())


def build_regions(kp_records: list[dict], model, cluster_radius: float = CLUSTER_RADIUS_M) -> list[dict]:
    """仅对超差且有测量坐标的关键点聚类，输出按优先级排序的区域列表。"""
    exceeded = [r for r in kp_records if r.get("exceed") and r.get("measured_xyz") is not None]
    regions: list[dict] = []
    seq_by_part: dict[str, int] = {}

    by_part: dict[str, list[dict]] = {}
    for rec in exceeded:
        by_part.setdefault(rec["part_id"], []).append(rec)

    for part_id in sorted(by_part):
        part = model.part(part_id)
        zone = model.zones[part.zone_id]
        for cluster in _cluster_ids(by_part[part_id], cluster_radius):
            seq_by_part[part_id] = seq_by_part.get(part_id, 0) + 1
            region_id = f"R-{part_id}-{seq_by_part[part_id]:02d}"
            deltas = np.array([r["delta_m"] for r in cluster], dtype=np.float64)
            ratios = np.array([r["exceed_ratio"] for r in cluster], dtype=np.float64)
            centroid = np.mean([np.asarray(r["measured_xyz"]) for r in cluster], axis=0)
            max_ratio = float(ratios.max())
            mean_ratio = float(ratios.mean())
            priority_score = round(max_ratio + 0.5 * mean_ratio + 0.15 * len(cluster), 4)
            regions.append(
                {
                    "region_id": region_id,
                    "part_id": part_id,
                    "part_name": part.name,
                    "zone_id": zone.zone_id,
                    "zone_name": zone.name,
                    "material": zone.material,
                    "tolerance_m": zone.tolerance_m,
                    "keypoint_ids": [r["kp_id"] for r in sorted(cluster, key=lambda r: r["kp_id"])],
                    "keypoint_count": len(cluster),
                    "centroid_xyz": [round(float(v), 4) for v in centroid],
                    "delta_stats": {
                        "min_m": round(float(deltas.min()), 6),
                        "max_m": round(float(deltas.max()), 6),
                        "mean_m": round(float(deltas.mean()), 6),
                        "rms_m": round(float(np.sqrt(np.mean(deltas ** 2))), 6),
                    },
                    "max_exceed_ratio": round(max_ratio, 3),
                    "mean_exceed_ratio": round(mean_ratio, 3),
                    "priority_label": _priority_label(max_ratio),
                    "priority_score": priority_score,
                }
            )

    regions.sort(key=lambda r: (-r["max_exceed_ratio"], -r["delta_stats"]["max_m"], -r["keypoint_count"], r["region_id"]))
    for rank, region in enumerate(regions, start=1):
        region["priority_rank"] = rank
    return regions
