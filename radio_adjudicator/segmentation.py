"""自适应强度门限切分与短中断回并。

流程:
1. 在基线偏差矩阵上用逐通道稳健噪声底构造核心门限 k_core*sigma 与边界门限 k_edge*sigma;
2. 逐频率通道提取边界门限下的连续运行段, 合并间隔 <= merge_gap_frames 的中断,
   并保留每个被回并间隔的通道/起止帧/长度记录;
3. 仅保留与核心门限证据相交、长度达标的通道运行段;
4. 用并查集把频率相邻(通道差 <= freq_link_max_gap_channels)且时间间隔足够近的
   通道运行段聚成候选片段——相邻但频带间存在空通道的弱天体/强干扰对不会被合并。
"""
from __future__ import annotations

from typing import Any

import numpy as np


def find_runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """返回布尔一维数组中 True 连续段的 [start, end] 闭区间列表。"""
    runs: list[tuple[int, int]] = []
    n = int(mask.size)
    i = 0
    while i < n:
        if mask[i]:
            j = i
            while j + 1 < n and mask[j + 1]:
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1
    return runs


def merge_runs(runs: list[tuple[int, int]], max_gap: int) -> tuple[list[tuple[int, int]], list[dict[str, int]]]:
    """合并间隔(中间 False 帧数) <= max_gap 的运行段，返回合并段与被回并间隔记录。"""
    if not runs:
        return [], []
    ordered = sorted(runs)
    merged: list[tuple[int, int]] = [ordered[0]]
    gaps: list[dict[str, int]] = []
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        gap_frames = start - prev_end - 1
        if gap_frames <= max_gap:
            gaps.append(
                {
                    "gap_start_frame": prev_end + 1,
                    "gap_end_frame": start - 1,
                    "gap_frames": int(max(0, gap_frames)),
                    "merge_threshold_frames": int(max_gap),
                }
            )
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged, gaps


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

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
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _interval_gap_frames(s1: int, e1: int, s2: int, e2: int) -> int:
    """两个闭区间之间的空闲帧数；重叠/相邻时为 0。"""
    return int(max(0, max(s1, s2) - min(e1, e2) - 1))


def segment_spectrogram(
    deviation: np.ndarray,
    noise_sigma: np.ndarray,
    det_cfg: dict[str, Any],
    merge_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """切分候选片段，返回不含 segment_id 的片段字典列表（按起始帧/通道排序）。"""
    k_core = float(det_cfg["k_core_sigma"])
    k_edge = float(det_cfg.get("k_edge_sigma", max(2.2, k_core - float(det_cfg.get("edge_k_offset", 1.7)))))
    min_run = int(det_cfg.get("min_run_frames", 3))
    min_core_pixels = int(det_cfg.get("min_core_pixels", 8))
    freq_link_gap = int(det_cfg.get("freq_link_max_gap_channels", 1))
    merge_gap = int(merge_cfg.get("merge_gap_frames", 6))

    core_mask = deviation > k_core * noise_sigma[None, :]
    edge_mask = deviation > k_edge * noise_sigma[None, :]

    nodes: list[dict[str, Any]] = []
    for freq_idx in range(deviation.shape[1]):
        raw_runs = find_runs(edge_mask[:, freq_idx])
        merged_runs, gap_records = merge_runs(raw_runs, merge_gap)
        for run_idx, (t0, t1) in enumerate(merged_runs):
            length = t1 - t0 + 1
            core_count = int(core_mask[t0 : t1 + 1, freq_idx].sum())
            if length < min_run or core_count < 1:
                continue
            channel_gaps = [dict(g, channel=int(freq_idx), run_index=run_idx) for g in gap_records]
            nodes.append(
                {
                    "node_index": len(nodes),
                    "freq_channel": int(freq_idx),
                    "t0": int(t0),
                    "t1": int(t1),
                    "length_frames": int(length),
                    "core_pixels": core_count,
                    "merged_gaps": channel_gaps,
                }
            )

    uf = _UnionFind(len(nodes))
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            a, b = nodes[i], nodes[j]
            if abs(a["freq_channel"] - b["freq_channel"]) > freq_link_gap:
                continue
            if _interval_gap_frames(a["t0"], a["t1"], b["t0"], b["t1"]) <= merge_gap:
                uf.union(i, j)

    groups: dict[int, list[dict[str, Any]]] = {}
    for node in nodes:
        root = uf.find(node["node_index"])
        groups.setdefault(root, []).append(node)

    segments: list[dict[str, Any]] = []
    for members in groups.values():
        t0 = min(m["t0"] for m in members)
        t1 = max(m["t1"] for m in members)
        f0 = min(m["freq_channel"] for m in members)
        f1 = max(m["freq_channel"] for m in members)

        core_pixels = int(core_mask[t0 : t1 + 1, f0 : f1 + 1].sum())
        if core_pixels < min_core_pixels:
            continue

        merged_gaps: list[dict[str, Any]] = []
        for m in members:
            merged_gaps.extend(m["merged_gaps"])
        merged_gaps.sort(key=lambda g: (g["gap_start_frame"], g["channel"]))

        occupancy = np.zeros(t1 - t0 + 1, dtype=bool)
        for m in members:
            occupancy[m["t0"] - t0 : m["t1"] - t0 + 1] = True
        occupancy_fraction = float(occupancy.mean())
        union_gaps = [
            {"gap_start_frame": t0 + s, "gap_end_frame": t0 + e, "gap_frames": int(e - s + 1)}
            for s, e in find_runs(~occupancy)
        ]
        union_gaps = [g for g in union_gaps if g["gap_frames"] <= merge_gap]

        segments.append(
            {
                "t0": int(t0),
                "t1": int(t1),
                "f0": int(f0),
                "f1": int(f1),
                "n_channels": int(f1 - f0 + 1),
                "n_time_frames": int(t1 - t0 + 1),
                "core_pixels": core_pixels,
                "occupancy_fraction": round(occupancy_fraction, 4),
                "merged_gaps": merged_gaps,
                "segment_union_gaps": union_gaps,
                "detection_params": {
                    "k_core_sigma": k_core,
                    "k_edge_sigma": k_edge,
                    "noise_estimator": det_cfg.get("noise_estimator", "mad"),
                    "merge_gap_frames": merge_gap,
                    "min_run_frames": min_run,
                    "freq_link_max_gap_channels": freq_link_gap,
                },
            }
        )

    segments.sort(key=lambda s: (s["t0"], s["f0"]))
    for order, seg in enumerate(segments):
        seg["segment_order"] = order
    return segments
