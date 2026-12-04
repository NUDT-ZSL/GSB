"""切面轮廓：平面与三角网格求交，交线段定序连接为闭合轮廓."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import Organ

TOL = 1e-7


def plane_mesh_segments(vertices, faces, normal, offset):
    """逐三角形求交，返回 (K,2,3) 交线段端点."""
    d = vertices @ normal - offset
    seg_list = []
    for tri in faces:
        dv = d[tri]
        pts = []
        for e0, e1 in ((0, 1), (1, 2), (2, 0)):
            d0, d1 = dv[e0], dv[e1]
            if d0 * d1 < 0.0:
                t = d0 / (d0 - d1)
                pts.append(vertices[tri[e0]] * (1.0 - t) + vertices[tri[e1]] * t)
            elif abs(d0) < TOL and abs(d1) >= TOL:
                pts.append(vertices[tri[e0]].copy())
        uniq = []
        for p in pts:
            if not any(np.linalg.norm(p - q) < TOL for q in uniq):
                uniq.append(p)
        if len(uniq) == 2:
            seg_list.append([uniq[0], uniq[1]])
    if not seg_list:
        return np.zeros((0, 2, 3))
    return np.array(seg_list)


def _key(p, tol):
    return tuple(np.round(p / tol).astype(np.int64))


@dataclass
class ContourResult:
    oid: int
    segments: np.ndarray
    loops: list = field(default_factory=list)
    broken: list = field(default_factory=list)
    gaps: list = field(default_factory=list)

    @property
    def closed(self):
        return len(self.loops) > 0 and not self.broken


def chain_segments(oid, segments, tol=1e-6):
    """按端点定序连接：能闭合成环的进 loops，否则进 broken 并记录断口."""
    result = ContourResult(oid, segments)
    if len(segments) == 0:
        return result
    adj = {}
    for i, seg in enumerate(segments):
        for p in seg:
            adj.setdefault(_key(p, tol), []).append(i)
    used = np.zeros(len(segments), dtype=bool)

    for start in range(len(segments)):
        if used[start]:
            continue
        chain = [segments[start][0], segments[start][1]]
        used[start] = True
        for end_idx in (0, -1):
            while True:
                tip = chain[end_idx]
                nxt = None
                for cand in adj.get(_key(tip, tol), []):
                    if not used[cand]:
                        nxt = cand
                        break
                if nxt is None:
                    break
                used[nxt] = True
                seg = segments[nxt]
                if np.linalg.norm(seg[0] - tip) < np.linalg.norm(seg[1] - tip):
                    far = seg[1]
                else:
                    far = seg[0]
                if end_idx == 0:
                    chain.insert(0, far)
                else:
                    chain.append(far)
        poly = np.array(chain)
        if np.linalg.norm(poly[0] - poly[-1]) < tol * 10 and len(poly) >= 4:
            result.loops.append(poly)
        else:
            result.broken.append(poly)
            result.gaps.append((poly[0].copy(), poly[-1].copy()))
    return result


def organ_contour(organ, normal, offset):
    segs = plane_mesh_segments(organ.vertices, organ.faces, normal, offset)
    return chain_segments(organ.oid, segs)
