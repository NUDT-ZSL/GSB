"""真值偏差核验（需求 5）。

以解析真值多边形为参考，把亚像素边缘点投影到最近真值边界，统计法向
距离的中位数、上分位数与最大偏差，输出偏差分布报告与超差区域清单
（符号编号、连续超差点区段、偏差方向）。
"""

from __future__ import annotations

import numpy as np


def _ensure_ccw(poly):
    area = 0.0
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        area += x0 * y1 - x1 * y0
    return poly if area > 0 else poly[::-1]


class GroundTruth:
    """真值多边形集合，支持最近边界投影与带符号法向距离。"""

    def __init__(self, symbols):
        self.symbols = symbols
        self.segments = []  # (symbol_id, p0, p1, outward_normal)
        for sym in symbols:
            poly = _ensure_ccw([tuple(map(float, p)) for p in sym["polygon"]])
            n = len(poly)
            for i in range(n):
                p0 = np.array(poly[i])
                p1 = np.array(poly[(i + 1) % n])
                edge = p1 - p0
                length = np.hypot(*edge)
                if length < 1e-9:
                    continue
                # CCW 多边形外法向 = 边方向右转 90°
                outward = np.array([edge[1], -edge[0]]) / length
                self.segments.append((sym["id"], p0, p1, outward))

    def project(self, points_xy: np.ndarray):
        """返回 (signed_dist, symbol_id, closest_point)。符号距离：沿外法向为正。"""
        n = len(points_xy)
        best_dist = np.full(n, np.inf)
        best_signed = np.zeros(n)
        best_sym = np.full(n, -1, dtype=int)
        best_closest = np.zeros((n, 2))
        for sym_id, p0, p1, outward in self.segments:
            edge = p1 - p0
            L2 = float(edge @ edge)
            t = ((points_xy - p0) @ edge) / L2
            t = np.clip(t, 0.0, 1.0)
            closest = p0 + t[:, None] * edge
            diff = points_xy - closest
            dist = np.hypot(diff[:, 0], diff[:, 1])
            better = dist < best_dist
            best_dist[better] = dist[better]
            best_sym[better] = sym_id
            best_closest[better] = closest[better]
            best_signed[better] = (diff[better] * outward).sum(axis=1)
        return best_signed, best_sym, best_closest


def analyze_deviation(subpix, chains, gt: GroundTruth, cfg):
    """统计法向偏差并生成超差区域清单。"""
    signed, sym_ids, _ = gt.project(subpix.sub_xy)
    abs_dev = np.abs(signed)
    q = float(cfg["upper_quantile"])
    report = {
        "count": int(len(abs_dev)),
        "median": float(np.median(abs_dev)) if len(abs_dev) else 0.0,
        "upper_quantile": q,
        "upper_quantile_value": float(np.quantile(abs_dev, q)) if len(abs_dev) else 0.0,
        "max": float(abs_dev.max()) if len(abs_dev) else 0.0,
        "tolerance": float(cfg["tolerance"]),
    }
    # 近真值边界子集（排除噪声斑点等离群边缘），反映真实轮廓定位精度
    near = abs_dev[abs_dev <= 2.0]
    report["near_gt"] = {
        "count": int(len(near)),
        "median": float(np.median(near)) if len(near) else 0.0,
        "upper_quantile_value": float(np.quantile(near, q)) if len(near) else 0.0,
        "max": float(near.max()) if len(near) else 0.0,
    }
    exceed = abs_dev > cfg["tolerance"]
    # 按链序把连续超差点聚成区段（允许 <=2 个非超差点的小间隙）
    index_of = {tuple(p): i for i, p in enumerate(subpix.pixel_yx.tolist())}
    exceed_segments = []
    for chain in chains:
        idxs = [index_of[tuple(p)] for p in chain if tuple(p) in index_of]
        run = []
        gap = 0
        for i in idxs:
            if exceed[i]:
                if run and gap:
                    run.extend(gap)
                gap = []
                run.append(i)
            else:
                if run:
                    gap.append(i)
                    if len(gap) > 2:
                        exceed_segments.append(run)
                        run = []
                        gap = []
        if run:
            exceed_segments.append(run)
    # 过滤过短区段（<3 点），避免清单被孤立噪点淹没
    exceed_segments = [s for s in exceed_segments if len(s) >= 3]
    regions = []
    for run in exceed_segments:
        syms, counts = np.unique(sym_ids[run], return_counts=True)
        sym_id = int(syms[int(np.argmax(counts))])
        mean_signed = float(np.mean(signed[run]))
        regions.append(
            {
                "symbol_id": sym_id,
                "point_indices": [int(i) for i in run],
                "length": len(run),
                "mean_deviation": mean_signed,
                "max_abs_deviation": float(np.max(abs_dev[run])),
                "direction": "外凸" if mean_signed > 0 else "内凹",
                "start_xy": [float(v) for v in subpix.sub_xy[run[0]]],
                "end_xy": [float(v) for v in subpix.sub_xy[run[-1]]],
            }
        )
    report["exceed_count"] = int(exceed.sum())
    report["exceed_ratio"] = float(exceed.mean()) if len(exceed) else 0.0
    return report, regions, signed, sym_ids
