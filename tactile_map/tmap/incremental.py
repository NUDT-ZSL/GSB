"""增量重算与一致性比对（需求 6）。

参数变更或局部图像补丁后，只重算受影响边缘区间及其所属基元：
未受影响区域复用缓存中的定位结论。最后与从零全量重算逐边缘点
比对，输出一致性结论与首个不一致点。
"""

from __future__ import annotations

import math

import numpy as np

from . import edges, primitives, subpixel
from .pipeline import run_pipeline


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(radius):
        grown = out.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                grown |= np.roll(np.roll(out, dy, 0), dx, 1)
        out = grown
    return out


def affected_mask(shape, old_cfg, new_cfg, patch=None, old_mag=None) -> np.ndarray:
    """计算受影响像素区域。

    - 图像补丁：补丁矩形按平滑感受野外扩；
    - sigma 变化：整幅图受影响（平滑是全局的）；
    - 双阈值变化：仅幅值落在阈值变化带内的像素需重判强弱，外扩滞后
      连通传播范围；
    - 仅残差阈值变化：不影响边缘点（空掩码），只重标置信度。
    """
    h, w = shape
    mask = np.zeros((h, w), dtype=bool)
    margin = int(math.ceil(3.0 * max(old_cfg["sigma"], new_cfg["sigma"]))) + 2
    if patch is not None:
        x, y, pw, ph, _val = patch
        mask[y : y + ph, x : x + pw] = True
        mask = _dilate(mask, margin)
    if old_cfg["sigma"] != new_cfg["sigma"]:
        mask[:] = True
        return mask
    thr_changed = any(
        old_cfg[k] != new_cfg[k] for k in ("low_threshold", "high_threshold")
    )
    if thr_changed and old_mag is not None:
        band = np.zeros((h, w), dtype=bool)
        for key in ("low_threshold", "high_threshold"):
            lo, hi = sorted((old_cfg[key], new_cfg[key]))
            band |= (old_mag >= lo) & (old_mag < hi)
        mask |= _dilate(band, margin + 4)
    elif thr_changed:
        mask[:] = True
    return mask


def _roi_recompute(img, cfg, mask):
    """只在受影响区域的包围盒（含感受野边距）内重算边缘与亚像素点。"""
    margin = int(math.ceil(3.0 * cfg["sigma"])) + 2
    ys, xs = np.nonzero(mask)
    y0 = max(0, int(ys.min()) - margin)
    y1 = min(img.shape[0], int(ys.max()) + margin + 1)
    x0 = max(0, int(xs.min()) - margin)
    x1 = min(img.shape[1], int(xs.max()) + margin + 1)
    crop = img[y0:y1, x0:x1]
    er = edges.detect_edges(crop, cfg["sigma"], cfg["low_threshold"], cfg["high_threshold"])
    sp = subpixel.refine_subpixel(er)
    keep = []
    for i, (py, px) in enumerate(sp.pixel_yx):
        if mask[py + y0, px + x0]:
            keep.append(i)
    keep = np.array(keep, dtype=int)
    return {
        "pixel_yx": sp.pixel_yx[keep] + np.array([y0, x0]),
        "sub_xy": sp.sub_xy[keep] + np.array([x0, y0], dtype=np.float64),
        "offset": sp.offset[keep],
        "grad_dir": sp.grad_dir[keep],
        "strength": sp.strength[keep],
    }


def _window_of(mask, margin, shape):
    ys, xs = np.nonzero(mask)
    y0 = max(0, int(ys.min()) - margin)
    y1 = min(shape[0], int(ys.max()) + margin + 1)
    x0 = max(0, int(xs.min()) - margin)
    x1 = min(shape[1], int(xs.max()) + margin + 1)
    return y0, y1, x0, x1


def _expand_along_weak(direct, weak_combined):
    """把与直接受影响区经弱候选像素 8 连通的区域全部并入。

    滞后连接的保留状态可沿弱边缘链长距离传播，只有把这些像素纳入
    受影响区，局部重算才能与全量重算逐点一致。
    """
    grown = direct.copy()
    while True:
        dilated = _dilate(grown, 1)
        new_grown = grown | (dilated & weak_combined)
        if (new_grown == grown).all():
            return grown
        grown = new_grown


def _relabel_confidence(prim_dicts, new_cfg):
    """仅残差阈值/支持数变化时，按新参数重标置信度，不重拟合。"""
    out = []
    for p in prim_dicts:
        q = dict(p)
        conf_res = max(0.0, 1.0 - p["rms"] / max(new_cfg["residual_threshold"], 1e-9))
        conf_sup = min(1.0, p["support"] / max(new_cfg["min_support"], 1))
        q["confidence"] = round(conf_res * conf_sup, 4)
        reasons = []
        if p["support"] < new_cfg["min_support"]:
            reasons.append(primitives.REASON_SPARSE)
        if p["rms"] > new_cfg["residual_threshold"]:
            reasons.extend(r for r in p["reasons"] if r != primitives.REASON_SPARSE)
            if not any(r in q["reasons"] for r in (primitives.REASON_NOISE, primitives.REASON_CURVATURE)):
                reasons.append(primitives.REASON_NOISE)
        q["reasons"] = reasons
        q["low_confidence"] = bool(reasons) or q["confidence"] < 0.3
        out.append(q)
    return out


def incremental_recompute(base_img, new_img, old_cfg, new_cfg, cache, patch=None):
    """返回 (合并点集, 基元列表, 链, 统计信息)。"""
    old = cache["arrays"]
    mask = affected_mask(base_img.shape, old_cfg, new_cfg, patch, old_mag=old["mag"])
    stats = {"affected_pixels": int(mask.sum()), "total_pixels": int(mask.size)}
    cached_prims = cache["meta"]["primitives"]

    if not mask.any():
        # 边缘几何不变，仅按新阈值重标置信度
        merged = {k: old[k] for k in ("pixel_yx", "sub_xy", "offset", "grad_dir", "strength")}
        prims = _relabel_confidence(cached_prims, new_cfg)
        stats.update(recomputed_points=0, reused_points=int(len(merged["pixel_yx"])),
                     reused_primitives=len(prims), recomputed_primitives=0)
        return merged, prims, cache["meta"]["chains"], stats

    if mask.all():
        result = run_pipeline(new_img, new_cfg)
        sp = result["subpix"]
        merged = {"pixel_yx": sp.pixel_yx, "sub_xy": sp.sub_xy, "offset": sp.offset,
                  "grad_dir": sp.grad_dir, "strength": sp.strength}
        stats.update(recomputed_points=len(sp.pixel_yx), reused_points=0,
                     reused_primitives=0,
                     recomputed_primitives=len(result["primitives"]))
        return merged, [p.to_dict() for p in result["primitives"]], result["chains"], stats

    # 滞后传播扩张：弱候选在受影响区外可复用缓存（局部性），区内需探测
    margin = int(math.ceil(3.0 * new_cfg["sigma"])) + 2
    y0, y1, x0, x1 = _window_of(mask, margin, base_img.shape)
    probe = edges.detect_edges(
        new_img[y0:y1, x0:x1],
        new_cfg["sigma"],
        new_cfg["low_threshold"],
        new_cfg["high_threshold"],
    )
    weak_combined = old["weak_mask"].copy()
    direct_sub = mask[y0:y1, x0:x1]
    weak_sub = weak_combined[y0:y1, x0:x1]
    weak_sub[direct_sub] = probe.weak_mask[direct_sub]
    mask = _expand_along_weak(mask, weak_combined)
    stats["affected_pixels"] = int(mask.sum())

    roi = _roi_recompute(new_img, new_cfg, mask)
    old_pixel_yx = old["pixel_yx"]
    keep_old = ~mask[old_pixel_yx[:, 0], old_pixel_yx[:, 1]]
    keys = ("pixel_yx", "sub_xy", "offset", "grad_dir", "strength")
    merged = {k: np.concatenate([old[k][keep_old], roi[k]], axis=0) for k in keys}
    stats.update(recomputed_points=int(len(roi["pixel_yx"])),
                 reused_points=int(keep_old.sum()))

    edge_mask = np.zeros(base_img.shape, dtype=bool)
    edge_mask[merged["pixel_yx"][:, 0], merged["pixel_yx"][:, 1]] = True
    chains = primitives.build_chains(edge_mask)
    sp_view = subpixel.SubpixelPoints(
        pixel_yx=merged["pixel_yx"].astype(int),
        sub_xy=merged["sub_xy"],
        offset=merged["offset"],
        grad_dir=merged["grad_dir"],
        strength=merged["strength"],
    )
    affected_pts = set(
        map(tuple, merged["pixel_yx"][mask[merged["pixel_yx"][:, 0], merged["pixel_yx"][:, 1]]].tolist())
    )
    prims = []
    reused_prims = 0
    for chain in chains:
        chain_set = set(map(tuple, chain))
        if chain_set.isdisjoint(affected_pts):
            # 未受影响链：复用缓存中坐标完全覆盖该链的基元结论
            covering = [
                cp for cp in cached_prims
                if set(map(tuple, cp.get("pixel_coords", []))) <= chain_set
            ]
            union = set()
            for cp in covering:
                union |= set(map(tuple, cp.get("pixel_coords", [])))
            if covering and union == chain_set:
                prims.extend(covering)
                reused_prims += len(covering)
                continue
        sub_mask = np.zeros(base_img.shape, dtype=bool)
        for (py, px) in chain:
            sub_mask[py, px] = True
        prims.extend(p.to_dict() for p in primitives.fit_primitives(sp_view, sub_mask, new_cfg))
    stats["reused_primitives"] = reused_prims
    stats["recomputed_primitives"] = len(prims) - reused_prims
    return merged, prims, chains, stats


def compare_with_full(merged, full_result, atol=1e-9):
    """逐边缘点比对增量合并结果与从零全量重算结果。"""
    sp = full_result["subpix"]
    a = np.lexsort((merged["pixel_yx"][:, 1], merged["pixel_yx"][:, 0]))
    b = np.lexsort((sp.pixel_yx[:, 1], sp.pixel_yx[:, 0]))
    pa = merged["pixel_yx"][a]
    pb = sp.pixel_yx[b]
    report = {"consistent": True, "compared_points": 0, "first_mismatch": None}
    if pa.shape != pb.shape or not np.array_equal(pa, pb):
        report["consistent"] = False
        set_a = set(map(tuple, pa.tolist()))
        set_b = set(map(tuple, pb.tolist()))
        diff = set_a.symmetric_difference(set_b)
        coord = sorted(diff)[0] if diff else None
        report["first_mismatch"] = {
            "pixel": list(coord) if coord else None,
            "in_incremental": (coord in set_a) if coord else None,
            "in_full": (coord in set_b) if coord else None,
            "reason": "edge point set differs",
        }
        return report
    report["compared_points"] = int(len(pa))
    sa = merged["sub_xy"][a]
    sb = sp.sub_xy[b]
    oa = merged["offset"][a]
    ob = sp.offset[b]
    bad = np.nonzero((np.abs(sa - sb).max(axis=1) > atol) | (np.abs(oa - ob) > atol))[0]
    if len(bad):
        i = int(bad[0])
        report["consistent"] = False
        report["first_mismatch"] = {
            "pixel": [int(v) for v in pa[i]],
            "incremental_sub_xy": [float(v) for v in sa[i]],
            "full_sub_xy": [float(v) for v in sb[i]],
            "incremental_offset": float(oa[i]),
            "full_offset": float(ob[i]),
        }
    return report
