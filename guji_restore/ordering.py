"""需求 3：装订组内生成候选阅读顺序链。

以页边轮廓连续性（纸高）、版心偏移与缺损互补关系构造有向边代价，
穷举排列取最小代价链；以正/倒序总代价裁决阅读方向。
输出每页位次与进入该位次所依据的边匹配代价。
"""

from __future__ import annotations

import itertools

import numpy as np

W_HEIGHT = 0.5       # 纸高差权重（封顶，防止单页异常主导全局排位）
HEIGHT_CAP = 20.0
W_NOTCH = 10.0       # 缺损互补缺失惩罚
NOTCH_SIM_MIN = 0.80
NOTCH_RES_MAX_MM = 5.0


def _notch_profiles(pm, edge):
    return [d for d in pm.defects if d.edge == edge]


def notch_complement(a, b, scale: float) -> tuple:
    """a 右缘缺损与 b 左缘缺损的互补度：返回 (similarity, residual_mm)。"""
    best = (0.0, float("inf"))
    for da in _notch_profiles(a, "right"):
        for db in _notch_profiles(b, "left"):
            res = (abs(da.y_top - db.y_top) + abs(da.y_bottom - db.y_bottom)) / scale
            n = min(len(da.depth_profile), len(db.depth_profile))
            if n < 8:
                continue
            pa = np.interp(np.linspace(0, 1, 64), np.linspace(0, 1, len(da.depth_profile)), da.depth_profile)
            pb = np.interp(np.linspace(0, 1, 64), np.linspace(0, 1, len(db.depth_profile)), db.depth_profile)
            rms_mm = float(np.sqrt(np.mean((pa - pb) ** 2))) / scale
            sim = float(np.exp(-rms_mm / 2.0))
            if sim > best[0]:
                best = (sim, res)
    return best


def build_order(measures: list, group_ids: list, cfg) -> dict:
    """对装订组页生成顺序链。返回链、每相邻对边贴合误差与方向裁决记录。"""
    by_id = {m.page_id: m for m in measures}
    members = [by_id[i] for i in group_ids if by_id[i].polygon is not None]
    scale = cfg.px_per_mm

    def edge_cost(a, b):
        dby = abs(b.block_y - a.block_y)
        dh = min(abs(a.height_px - b.height_px), HEIGHT_CAP)
        sim, res = notch_complement(a, b, scale)
        notch_pen = 0.0 if (sim >= NOTCH_SIM_MIN and res <= NOTCH_RES_MAX_MM) else 1.0
        return dby + W_HEIGHT * dh + W_NOTCH * notch_pen

    ids = [m.page_id for m in members]
    cost = {}
    for a, b in itertools.permutations(ids, 2):
        cost[(a, b)] = edge_cost(by_id[a], by_id[b])

    best_path, best_total = None, float("inf")
    for perm in itertools.permutations(ids):
        total = sum(cost[(perm[i], perm[i + 1])] for i in range(len(perm) - 1))
        if total < best_total - 1e-9:
            best_path, best_total = perm, total

    # 正/倒序裁决：比较链与其反向链的有向代价
    forward = best_total
    backward = sum(cost[(best_path[i + 1], best_path[i])] for i in range(len(best_path) - 1))
    if backward < forward:
        best_path = tuple(reversed(best_path))
        direction, decided = "reverse", "反向链有向代价更低"
        forward, backward = backward, forward
    else:
        direction, decided = "forward", "正向链有向代价更低（缺损互补方向一致）"

    # 链上相邻页边贴合误差（mm），并检测缺页断档
    entries, gaps = [], []
    diffs = [abs(by_id[best_path[i + 1]].block_y - by_id[best_path[i]].block_y)
             for i in range(len(best_path) - 1)]
    step_med = float(np.median(diffs)) if diffs else 0.0
    for pos, pid in enumerate(best_path, start=1):
        m = by_id[pid]
        if pos == 1:
            entries.append({"page_id": pid, "position": pos, "edge_cost_in": None,
                            "edge_fit_mm": None, "status": m.status})
            continue
        prev = by_id[best_path[pos - 2]]
        dby = abs(m.block_y - prev.block_y)
        dh_mm = abs(m.height_mm - prev.height_mm)
        sim, res = notch_complement(prev, m, scale)
        notch_term = 0.0 if (sim >= NOTCH_SIM_MIN and res <= NOTCH_RES_MAX_MM) else 0.5
        fit = abs(dby - step_med) / scale + dh_mm + notch_term
        entries.append({"page_id": pid, "position": pos,
                        "edge_cost_in": round(cost[(prev.page_id, pid)], 4),
                        "edge_fit_mm": round(fit, 4), "status": m.status,
                        "neighbor": prev.page_id})
        if step_med > 0 and dby >= 1.75 * step_med:
            gaps.append({"after": prev.page_id, "before": pid,
                         "missing_count": int(round(dby / step_med)) - 1})

    # 缺页占位：显式状态标记，不伪造几何
    for g in gaps:
        for _ in range(g["missing_count"]):
            entries.append({"page_id": None, "position": None,
                            "edge_cost_in": None, "edge_fit_mm": None,
                            "status": "missing_page",
                            "between": [g["after"], g["before"]]})

    return {
        "chain": entries,
        "order": list(best_path),
        "direction": direction,
        "direction_evidence": {
            "rule": decided,
            "forward_cost": round(forward, 4),
            "backward_cost": round(backward, 4),
        },
        "step_median_px": step_med,
        "gaps": gaps,
    }
