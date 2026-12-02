"""基元聚类与拟合（需求 4）。

把亚像素边缘点组织成有序链，按局部方向突变切分，逐段用最小二乘
拟合直线 / 圆弧基元，输出几何参数、残差均方根与置信度，并对低置
信基元标注原因（噪声干扰 / 曲率突变 / 两点簇粘连）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

REASON_NOISE = "噪声干扰"
REASON_CURVATURE = "曲率突变"
REASON_SPARSE = "两点簇粘连"


def _neighbors8(y, x, h, w):
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w:
                yield ny, nx


def build_chains(edge_mask: np.ndarray):
    """把像素级边缘掩码组织为有序链（坐标为 (y, x) 序列）。

    先在结点像素（8 邻域度 >= 3）处断开边缘网络，得到简单路径组件；
    组件内按方向连续贪心排序；结点像素最后挂回最近链端，保证拐角
    区域仍参与拟合。
    """
    from .edges import _label_components

    h, w = edge_mask.shape
    junction = _junction_mask(edge_mask)
    backbone = edge_mask & ~junction
    labels, n_comp = _label_components(backbone)
    chains = []
    for comp_id in range(1, n_comp + 1):
        ys, xs = np.nonzero(labels == comp_id)
        pts = list(zip(ys.tolist(), xs.tolist()))
        if len(pts) <= 2:
            chains.append(pts)
            continue
        pt_set = set(pts)
        # 端点（组件内度为 1）优先作为起点
        start = pts[0]
        for p in pts:
            deg = sum(1 for q in _neighbors8(*p, h, w) if q in pt_set)
            if deg == 1:
                start = p
                break
        order = [start]
        pt_set.discard(start)
        cur = start
        prev_dir = None
        while pt_set:
            cands = [q for q in _neighbors8(*cur, h, w) if q in pt_set]
            if cands:
                if prev_dir is None or len(cands) == 1:
                    nxt = cands[0]
                else:
                    nxt = min(
                        cands,
                        key=lambda q: -((q[0] - cur[0]) * prev_dir[0]
                                        + (q[1] - cur[1]) * prev_dir[1]),
                    )
            else:
                # 组件内跳跃到最近未访问点，保持链完整
                nxt = min(pt_set, key=lambda q: (q[0] - cur[0]) ** 2
                          + (q[1] - cur[1]) ** 2)
            prev_dir = (nxt[0] - cur[0], nxt[1] - cur[1])
            order.append(nxt)
            pt_set.discard(nxt)
            cur = nxt
        chains.append(order)
    # 结点像素挂回 2px 内最近链端，使拐角处轮廓连续
    jys, jxs = np.nonzero(junction)
    if chains and len(jys):
        endpoints = [(c[0], c, 0) for c in chains] + [(c[-1], c, 1) for c in chains]
        for jy, jx in zip(jys.tolist(), jxs.tolist()):
            ep, chain, side = min(
                endpoints, key=lambda e: (e[0][0] - jy) ** 2 + (e[0][1] - jx) ** 2
            )
            if (ep[0] - jy) ** 2 + (ep[1] - jx) ** 2 <= 4:
                if side == 0:
                    chain.insert(0, (jy, jx))
                else:
                    chain.append((jy, jx))
    return chains


def _junction_mask(edge_mask: np.ndarray) -> np.ndarray:
    """真结点检测：8 邻域内边缘点形成 >=3 个连通组件的像素。

    对角曲线段的 2x2 像素块邻域只有 1~2 个组件，不会被误判；
    T/X 交叉口邻域有 3~4 个组件，被判定为结点。
    """
    junction = np.zeros_like(edge_mask)
    ys, xs = np.nonzero(edge_mask)
    h, w = edge_mask.shape
    for y, x in zip(ys.tolist(), xs.tolist()):
        y0, y1 = max(0, y - 1), min(h, y + 2)
        x0, x1 = max(0, x - 1), min(w, x + 2)
        nb = edge_mask[y0:y1, x0:x1].copy()
        nb[y - y0, x - x0] = False
        if _count_components_3x3(nb) >= 3:
            junction[y, x] = True
    return junction


def _count_components_3x3(patch: np.ndarray) -> int:
    pts = set(map(tuple, np.argwhere(patch).tolist()))
    count = 0
    while pts:
        count += 1
        stack = [pts.pop()]
        while stack:
            y, x = stack.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    q = (y + dy, x + dx)
                    if q in pts:
                        pts.discard(q)
                        stack.append(q)
    return count


def split_chain(chain, split_angle_rad: float, min_len: int = 4, window: int = 2):
    """按局部切线的累计转向把链切成方向一致的段。

    参考切线随链滑动更新；当前切线偏离参考超过阈值即切分。
    可捕获交叉口处分摊在多个像素上的渐进转向。
    """
    if len(chain) < 2 * min_len:
        return [chain]
    pts = np.array(chain, dtype=np.float64)
    k = min(window, len(chain) // 2)
    # 窗口化切线，抑制像素阶梯伪影造成的虚假转向
    tangents = pts[k:] - pts[:-k]          # shape (n-k, 2)
    norms = np.hypot(tangents[:, 0], tangents[:, 1])
    norms[norms == 0] = 1.0
    dirs = tangents / norms[:, None]
    cuts = [0]
    ref = dirs[0].copy()
    for i in range(len(dirs)):
        cosang = float(np.clip(dirs[i] @ ref, -1.0, 1.0))
        if math.acos(cosang) > split_angle_rad:
            cuts.append(i + k)
            ref = dirs[i].copy()
        else:
            # 滑动更新参考切线（平滑跟随曲线缓转）
            ref = 0.7 * ref + 0.3 * dirs[i]
            nrm = math.hypot(ref[0], ref[1])
            if nrm > 1e-9:
                ref /= nrm
    cuts.append(len(chain))
    segs = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        if b - a >= 2:
            segs.append(chain[a:b])
        elif segs:
            segs[-1].extend(chain[a:b])
        else:
            segs.append(chain[a:b])
    return [s for s in segs if len(s) >= 2]


def fit_line(xy: np.ndarray):
    """整体最小二乘直线拟合。返回 (起点, 终点, 法向, 残差rms)。"""
    centroid = xy.mean(axis=0)
    cov = np.cov((xy - centroid).T)
    eigvals, eigvecs = np.linalg.eigh(cov)
    axis = eigvecs[:, int(np.argmax(eigvals))]
    normal = np.array([-axis[1], axis[0]])
    t = (xy - centroid) @ axis
    p0 = centroid + axis * t.min()
    p1 = centroid + axis * t.max()
    resid = np.abs((xy - centroid) @ normal)
    rms = float(np.sqrt(np.mean(resid**2))) if len(resid) else 0.0
    return p0, p1, normal, rms


def fit_arc(xy: np.ndarray):
    """Kasa 代数圆拟合。返回 (圆心, 半径, 起始角, 终止角, 残差rms)。"""
    x, y = xy[:, 0], xy[:, 1]
    A = np.stack([2.0 * x, 2.0 * y, np.ones_like(x)], axis=1)
    b = x**2 + y**2
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, c = sol
    r = math.sqrt(max(c + cx * cx + cy * cy, 1e-12))
    center = np.array([cx, cy])
    resid = np.abs(np.hypot(x - cx, y - cy) - r)
    rms = float(np.sqrt(np.mean(resid**2)))
    ang = np.arctan2(y - cy, x - cx)
    # 沿链序展开角度，取首末作为起止角
    unwrapped = np.unwrap(ang)
    return center, r, float(unwrapped[0]), float(unwrapped[-1]), rms


@dataclass
class Primitive:
    pid: int
    kind: str                 # "line" | "arc"
    params: dict              # 几何参数
    rms: float                # 残差均方根（像素）
    support: int              # 支持点数
    confidence: float         # [0,1]
    low_confidence: bool
    reasons: list = field(default_factory=list)
    point_indices: list = field(default_factory=list)  # 亚像素点索引

    def to_dict(self):
        return {
            "pid": self.pid,
            "kind": self.kind,
            "params": {k: (list(map(float, v)) if hasattr(v, "__len__") else float(v))
                       for k, v in self.params.items()},
            "rms": self.rms,
            "support": self.support,
            "confidence": round(self.confidence, 4),
            "low_confidence": self.low_confidence,
            "reasons": self.reasons,
            "point_indices": self.point_indices,
        }


def _segment_confidence(rms, support, residual_threshold, min_support):
    conf_res = max(0.0, 1.0 - rms / max(residual_threshold, 1e-9))
    conf_sup = min(1.0, support / max(min_support, 1))
    return conf_res * conf_sup


def _fit_best(xy):
    """对点列同时拟合直线与圆弧，返回较优者 (kind, params, rms)。

    带一轮离群点修剪：剔除残差 > 2.5*rms 的点后重拟合，抑制结点
    污染点对参数的拉扯；rms 为修剪后的内点残差。
    """
    p0, p1, normal, rms_line = fit_line(xy)
    center, radius, a0, a1, rms_arc = fit_arc(xy)
    if rms_line <= rms_arc * 1.05 or len(xy) < 5:
        kind = "line"
    else:
        kind = "arc"
    # 离群点修剪重拟合
    if len(xy) >= 6:
        if kind == "line":
            centroid = xy.mean(axis=0)
            resid = np.abs((xy - centroid) @ normal)
        else:
            resid = np.abs(np.hypot(xy[:, 0] - center[0], xy[:, 1] - center[1]) - radius)
        rms0 = rms_line if kind == "line" else rms_arc
        inliers = xy[resid <= max(2.5 * rms0, 0.15)]
        if len(inliers) >= max(3, len(xy) // 2):
            if kind == "line":
                p0, p1, normal, rms_line = fit_line(inliers)
            else:
                center, radius, a0, a1, rms_arc = fit_arc(inliers)
    if kind == "line":
        return "line", {"p0": p0, "p1": p1, "normal": normal}, rms_line
    span = math.degrees(_arc_span(xy, center)) if len(xy) >= 2 else 0.0
    return "arc", {"center": center, "radius": radius,
                   "angle_start": a0, "angle_end": a1,
                   "angle_span_deg": span}, rms_arc


def _merge_short_segments(segs, index_of, sub_xy, cfg):
    """吸收支持不足的短段：并入 2.5px 内端点邻近的长段（联合残差达标）。"""
    segs = [list(s) for s in segs]
    pts_of = [[index_of[tuple(p)] for p in s if tuple(p) in index_of] for s in segs]
    tiny = [i for i, s in enumerate(segs) if len(s) < cfg["min_support"]]
    big = [i for i, s in enumerate(segs) if len(s) >= cfg["min_support"]]
    absorbed = set()
    for ti in tiny:
        tp = np.array(segs[ti], dtype=np.float64)
        best = None
        for bi in big:
            bp = np.array(segs[bi], dtype=np.float64)
            ends_t = tp[[0, -1]]
            ends_b = bp[[0, -1]]
            d = min(
                np.hypot(*(et - eb)) for et in ends_t for eb in ends_b
            )
            if d > 2.5:
                continue
            idx = pts_of[ti] + pts_of[bi]
            if len(idx) < 2:
                continue
            _, _, rms = _fit_best(sub_xy[idx])
            if best is None or rms < best[0]:
                best = (rms, bi)
        if best and best[0] <= cfg["residual_threshold"]:
            segs[best[1]] = segs[best[1]] + segs[ti]
            pts_of[best[1]] = pts_of[best[1]] + pts_of[ti]
            absorbed.add(ti)
    return [s for i, s in enumerate(segs) if i not in absorbed]


def _turn_std(seg):
    """段内转向角标准差（弧度），跳过距离 >1.5px 的跨跳点。"""
    pts = np.array(seg, dtype=np.float64)
    if len(pts) < 3:
        return 0.0
    steps = np.diff(pts, axis=0)
    nrm = np.hypot(steps[:, 0], steps[:, 1])
    ok = nrm <= 1.5
    dirs = steps[ok] / nrm[ok, None]
    if len(dirs) < 2:
        return 0.0
    cosang = np.clip((dirs[:-1] * dirs[1:]).sum(axis=1), -1.0, 1.0)
    return float(np.arccos(cosang).std())


def fit_primitives(subpix, edge_mask, cfg, chains=None):
    """聚类 + 拟合主流程。返回 Primitive 列表。

    subpix: SubpixelPoints；edge_mask: 像素级候选掩码。
    """
    if chains is None:
        chains = build_chains(edge_mask)
    # 像素坐标 -> 亚像素点索引
    index_of = {tuple(p): i for i, p in enumerate(subpix.pixel_yx.tolist())}
    split_rad = math.radians(cfg["split_angle_deg"])
    prims: list[Primitive] = []
    pid = 0
    all_segs = []
    for chain in chains:
        all_segs.extend(split_chain(chain, split_rad))
    all_segs = _merge_short_segments(all_segs, index_of, subpix.sub_xy, cfg)
    for seg in all_segs:
            idx = [index_of[tuple(p)] for p in seg if tuple(p) in index_of]
            if len(idx) < 3:
                # 支持点 <3 的段无几何意义，不生成基元（点仍参与偏差统计）
                continue
            xy = subpix.sub_xy[idx]
            kind, params, rms = _fit_best(xy)
            support = len(idx)
            conf = _segment_confidence(
                rms, support, cfg["residual_threshold"], cfg["min_support"]
            )
            reasons = []
            if support < cfg["min_support"]:
                reasons.append(REASON_SPARSE)
            if rms > cfg["residual_threshold"]:
                # 区分噪声干扰与曲率突变：段内转向角方差大视为曲率突变
                if _turn_std(seg) > math.radians(10.0):
                    reasons.append(REASON_CURVATURE)
                else:
                    reasons.append(REASON_NOISE)
            low = bool(reasons) or conf < 0.3
            prims.append(
                Primitive(
                    pid=pid,
                    kind=kind,
                    params=params,
                    rms=float(rms),
                    support=support,
                    confidence=float(conf),
                    low_confidence=low,
                    reasons=reasons,
                    point_indices=idx,
                )
            )
            pid += 1
    return prims


def _arc_span(xy, center):
    ang = np.unwrap(np.arctan2(xy[:, 1] - center[1], xy[:, 0] - center[0]))
    return float(ang.max() - ang.min())


def merge_compatible_arcs(prims, sub_xy, cfg):
    """相容圆弧合并：被交叉口打断的同圆短弧段联合重拟合。

    短弧段圆拟合病态（跨度小 -> 圆心/半径误差大），若两段弧的并集
    联合拟合残差达标且角度跨度增大，则合并为一个基元。
    合并门限：两段端点距离 <= 6px（同一边界被结点打断的间隙），
    且并集未修剪残差达标，防止跨符号的伪同圆合并。
    """
    prims = list(prims)

    def end_dist(pa, pb):
        ea = sub_xy[[pa.point_indices[0], pa.point_indices[-1]]]
        eb = sub_xy[[pb.point_indices[0], pb.point_indices[-1]]]
        return min(float(np.hypot(*(x - y))) for x in ea for y in eb)

    while True:
        best = None
        arcs = [p for p in prims if p.kind == "arc"]
        for a in range(len(arcs)):
            for b in range(a + 1, len(arcs)):
                pa, pb = arcs[a], arcs[b]
                if end_dist(pa, pb) > 6.0:
                    continue
                idx = list(pa.point_indices) + list(pb.point_indices)
                xy = sub_xy[idx]
                # 未修剪残差做验收，避免修剪把异圆点剃掉后假通过
                _c, _r, _a0, _a1, rms_raw = fit_arc(xy)
                if rms_raw > cfg["residual_threshold"]:
                    continue
                kind, params, rms = _fit_best(xy)
                if kind != "arc":
                    continue
                span = _arc_span(xy, params["center"])
                gain = span - max(
                    _arc_span(sub_xy[pa.point_indices], pa.params["center"]),
                    _arc_span(sub_xy[pb.point_indices], pb.params["center"]),
                )
                if gain <= 0:
                    continue
                if best is None or gain > best[0]:
                    best = (gain, pa, pb, params, rms, idx)
        if best is None:
            return prims
        _, pa, pb, params, rms, idx = best
        support = len(idx)
        conf = _segment_confidence(
            rms, support, cfg["residual_threshold"], cfg["min_support"]
        )
        reasons = []
        if support < cfg["min_support"]:
            reasons.append(REASON_SPARSE)
        if rms > cfg["residual_threshold"]:
            reasons.append(REASON_NOISE)
        merged = Primitive(
            pid=min(pa.pid, pb.pid),
            kind="arc",
            params=params,
            rms=float(rms),
            support=support,
            confidence=float(conf),
            low_confidence=bool(reasons) or conf < 0.3,
            reasons=reasons,
            point_indices=idx,
        )
        prims = [p for p in prims if p is not pa and p is not pb]
        prims.append(merged)
