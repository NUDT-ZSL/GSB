"""遮挡判定：逐像素深度缓存统计器官对遮挡关系，并与层级父子关系对照."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .model import Sample, ancestors


@dataclass
class OcclusionPair:
    front: int  # 遮挡方（更靠近相机）
    back: int  # 被遮挡方
    pixels: int  # 遮挡像素数
    area_ratio: float  # 占重叠区像素的比例


def occlusion_table(renders: dict) -> list:
    """对每对有投影重叠的器官统计遮挡像素数与面积比."""
    oids = sorted(renders)
    pairs: list[OcclusionPair] = []
    for i, a in enumerate(oids):
        for b in oids[i + 1:]:
            da = renders[a].depth
            db = renders[b].depth
            overlap = np.isfinite(da) & np.isfinite(db)
            n_overlap = int(overlap.sum())
            if n_overlap == 0:
                continue
            a_front = int((overlap & (da < db)).sum())
            b_front = n_overlap - a_front
            if a_front:
                pairs.append(OcclusionPair(a, b, a_front, a_front / n_overlap))
            if b_front:
                pairs.append(OcclusionPair(b, a, b_front, b_front / n_overlap))
    return pairs


def bbox_contains(sample: Sample, outer: int, inner: int) -> bool:
    o = sample.organs[outer]
    i = sample.organs[inner]
    return bool(np.all(o.bbox_min <= i.bbox_min) and np.all(o.bbox_max >= i.bbox_max))


@dataclass
class Inconsistency:
    kind: str
    organ_a: int
    organ_b: int
    evidence: str


def find_inconsistencies(sample: Sample, pairs: list) -> list:
    """与层级父子关系对照，输出不一致清单."""
    by_pair = {(p.front, p.back): p for p in pairs}
    out: list[Inconsistency] = []
    for oid in sorted(sample.organs):
        chain = ancestors(sample.organs, oid)
        if chain is None:
            continue
        for anc in chain:
            fwd = by_pair.get((anc, oid))  # 祖先遮挡下层（期望方向）
            rev = by_pair.get((oid, anc))  # 下层遮挡祖先（异常方向）
            fwd_n = fwd.pixels if fwd else 0
            rev_n = rev.pixels if rev else 0
            if rev_n > fwd_n:
                out.append(Inconsistency(
                    "DESCENDANT_OCCLUDES_ANCESTOR", anc, oid,
                    f"器官 {anc} 声明为 {oid} 的祖先，但被其遮挡 {rev_n} 像素"
                    f"（反向仅 {fwd_n} 像素）"))
            if bbox_contains(sample, anc, oid) and fwd_n == 0 and rev_n == 0:
                out.append(Inconsistency(
                    "CONTAINED_BUT_NO_OCCLUSION", anc, oid,
                    f"器官 {anc} 的包围盒完全包裹 {oid}，但二者无任何遮挡像素"))
    return out
