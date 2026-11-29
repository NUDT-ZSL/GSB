"""Directional block-matching texture synthesis.

The defect region is traversed from its boundary inward.  At every step the
target block on the fill front is matched against annular library patches:

* candidates are sorted same-direction first via :mod:`samples.rank_candidates`
* matching cost is measured on already-known pixels (SSD + gradient term)
* a reuse penalty prevents the same source patch being copied repeatedly
* when same-direction candidates run out, angular tolerance and then scale
  are relaxed instead of duplicating an earlier source
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import samples, structure, util

BLOCK = 13
OVERLAP = 4
ANGLE_TIERS = (np.deg2rad(15), np.deg2rad(35), np.deg2rad(60), np.pi / 2)


@dataclass
class FillRecord:
    order: int
    target_y: int
    target_x: int
    source_y: int
    source_x: int
    source_patch_id: int
    matching_cost: float
    angle_gap_deg: float
    scale_fallback: int
    reuse_penalty: float
    candidate_count: int
    target_angle_deg: float


def _block_centers(mask: np.ndarray, block: int, stride: int) -> list[tuple[int, int]]:
    half = block // 2
    h, w = mask.shape
    centers = []
    for cy in range(half, h - half, stride):
        for cx in range(half, w - half, stride):
            window = mask[cy - half:cy + half + 1, cx - half:cx + half + 1]
            if window.any():
                centers.append((cy, cx))
    return centers


def _fill_priority(filled, mask_normal, grad_magnitude, orient_conf,
                   cy, cx, half):
    """Criminisi-style confidence * data term, deterministic."""
    y0, y1 = cy - half, cy + half + 1
    x0, x1 = cx - half, cx + half + 1
    block_filled = filled[y0:y1, x0:x1]
    confidence_term = float(block_filled.mean())
    data = (abs(mask_normal[0][cy, cx]) + abs(mask_normal[1][cy, cx])) \
        * grad_magnitude[cy, cx] / 255.0
    orientation_bonus = 0.15 * orient_conf[cy, cx]
    return confidence_term * (data + 0.05) + orientation_bonus


def _matching_cost(work, filled, target, source, half, gx0, gy0, gx1, gy1):
    """SSD over known target pixels plus a gradient continuity term."""
    ty0, ty1 = target[0] - half, target[0] + half + 1
    tx0, tx1 = target[1] - half, target[1] + half + 1
    sy0, sy1 = source[0] - half, source[0] + half + 1
    sx0, sx1 = source[1] - half, source[1] + half + 1
    known = filled[ty0:ty1, tx0:tx1]
    if not known.any():
        return np.inf
    target_block = work[ty0:ty1, tx0:tx1]
    source_block = work[sy0:sy1, sx0:sx1]
    known_target = target_block[known]
    known_source = source_block[known]
    # Mean-normalized SSD compares texture structure; a separate term keeps
    # the absolute brightness aligned so flat isotropic regions stay flat.
    centered_t = known_target - known_target.mean()
    centered_s = known_source - known_source.mean()
    norm_ssd = np.mean((centered_t - centered_s) ** 2)
    brightness_gap = (known_target.mean() - known_source.mean()) ** 2
    ssd = 0.7 * norm_ssd + 0.3 * brightness_gap
    tg_x = gx0[ty0:ty1, tx0:tx1]
    tg_y = gy0[ty0:ty1, tx0:tx1]
    sg_x = gx1[sy0:sy1, sx0:sx1]
    sg_y = gy1[sy0:sy1, sx0:sx1]
    grad_cost = np.sum(
        ((tg_x - sg_x) ** 2 + (tg_y - sg_y) ** 2)[known]) / known.sum()
    return float(ssd + 0.25 * grad_cost)


def synthesize(image: np.ndarray,
               mask: np.ndarray,
               field: structure.OrientationField,
               patch_centers: np.ndarray,
               patch_records: list[samples.SamplePatch],
               block: int = BLOCK,
               stride: int = OVERLAP + 2,
               ) -> tuple[np.ndarray, np.ndarray, list[FillRecord]]:
    """Run directional block-matching synthesis over ``mask``."""
    half = block // 2
    work = image.copy()
    filled = ~mask.copy()
    gx, gy = util.image_gradients(work)
    mask_gy, mask_gx = np.gradient(mask.astype(np.float64))
    mask_normal = (-mask_gx, -mask_gy)
    grad_magnitude = np.hypot(gx, gy)
    # Local, spatially-bounded reuse map: for every filled target block we
    # remember its source.  The duplicate penalty only consults sources used
    # in the current block's spatial neighbourhood, which keeps the dependency
    # local and makes incremental recomputation exactly reproducible.
    recent_sources: list[tuple[int, int, int]] = []  # (cy, cx, patch_id)
    reuse_radius = block * 2
    history: list[FillRecord] = []
    order = 0

    centers = _block_centers(mask, block, stride)
    remaining = set(centers)
    while remaining:
        # Recompute priorities every pass: blocks adjacent to newly filled
        # pixels become confident fill-front targets.
        prioritized = sorted(
            ((_fill_priority(filled, mask_normal, grad_magnitude,
                             field.confidence, cy, cx, half),
              cy, cx) for cy, cx in remaining),
            key=lambda item: (-item[0], item[1], item[2]),
        )
        _, cy, cx = prioritized[0]
        remaining.remove((cy, cx))

        target_angle = float(field.angle[cy, cx])
        target_scale = float(field.scale[cy, cx])
        ranked = samples.rank_candidates(patch_records, target_angle,
                                         target_scale)
        best = None
        fallback_tier = len(ANGLE_TIERS) - 1
        for tier, limit in enumerate(ANGLE_TIERS):
            tier_candidates = [c for c in ranked
                               if c["angle_gap_deg"] <= np.rad2deg(limit)]
            if tier_candidates:
                fallback_tier = tier
                break
        else:
            tier_candidates = ranked

        for cand in tier_candidates:
            pid = cand["patch_id"]
            sy, sx = cand["center_y"], cand["center_x"]
            cost = _matching_cost(work, filled, (cy, cx), (sy, sx), half,
                                   gx, gy, gx, gy)
            nearby = sum(
                1 for (ry, rx, rpid) in recent_sources
                if rpid == pid and abs(ry - cy) + abs(rx - cx)
                <= reuse_radius)
            penalty = 12.0 * nearby
            total = cost + penalty
            if best is None or total < best[0]:
                best = (total, cost, penalty, cand, sy, sx, pid)
        if best is None:
            # Fully exhausted library: nearest valid neighbourhood mean.
            # This path is deterministic and only used in degenerate inputs.
            ring = samples.annular_band(mask)
            work[mask & ~filled] = float(np.mean(image[ring]))
            filled |= mask
            break

        total, cost, penalty, cand, sy, sx, pid = best
        recent_sources.append((cy, cx, pid))
        y0, y1 = cy - half, cy + half + 1
        x0, x1 = cx - half, cx + half + 1
        source_block = work[sy - half:sy + half + 1,
                            sx - half:sx + half + 1]
        target_unknown = ~filled[y0:y1, x0:x1]
        work[y0:y1, x0:x1][target_unknown] = source_block[target_unknown]
        filled[y0:y1, x0:x1] = True
        # Refresh Sobel gradients only over the edited block neighbourhood.
        py0, py1 = max(0, y0 - 2), min(work.shape[0], y1 + 2)
        px0, px1 = max(0, x0 - 2), min(work.shape[1], x1 + 2)
        pad_y0, pad_y1 = max(0, py0 - 1), min(work.shape[0], py1 + 1)
        pad_x0, pad_x1 = max(0, px0 - 1), min(work.shape[1], px1 + 1)
        local_gx, local_gy = util.image_gradients(
            work[pad_y0:pad_y1, pad_x0:pad_x1])
        gx[py0:py1, px0:px1] = local_gx[
            py0 - pad_y0:local_gx.shape[0] - (pad_y1 - py1),
            px0 - pad_x0:local_gx.shape[1] - (pad_x1 - px1)]
        gy[py0:py1, px0:px1] = local_gy[
            py0 - pad_y0:local_gy.shape[0] - (pad_y1 - py1),
            px0 - pad_x0:local_gy.shape[1] - (pad_x1 - px1)]
        grad_magnitude = np.hypot(gx, gy)
        history.append(FillRecord(
            order=order,
            target_y=int(cy),
            target_x=int(cx),
            source_y=int(sy),
            source_x=int(sx),
            source_patch_id=int(pid),
            matching_cost=round(float(cost), 6),
            angle_gap_deg=round(float(cand["angle_gap_deg"]), 4),
            scale_fallback=int(fallback_tier),
            reuse_penalty=round(float(penalty), 4),
            candidate_count=len(tier_candidates),
            target_angle_deg=round(float(np.rad2deg(target_angle)), 4),
        ))
        order += 1

    assert filled.all(), "synthesis left unfilled pixels"
    return work, filled, history


def replay_synthesis(image: np.ndarray,
                     mask: np.ndarray,
                     field: structure.OrientationField,
                     patch_records: list[samples.SamplePatch],
                     base_history: list[FillRecord],
                     affected_orders: set[int],
                     block: int = BLOCK,
                     stride: int = OVERLAP + 2,
                     ) -> tuple[np.ndarray, list[FillRecord]]:
    """Deterministically replay synthesis, recomputing only affected blocks.

    Unaffected blocks reuse their recorded source coordinates exactly, so
    their output pixels are frozen.  Affected blocks go through the same
    directional block-matching decision against the current library.  This is
    the primitive that makes incremental recomputation pixel-identical to a
    full run over the unchanged dependency region.
    """
    half = block // 2
    work = image.copy()
    filled = ~mask.copy()
    gx, gy = util.image_gradients(work)
    grad_magnitude = np.hypot(gx, gy)
    recent_sources: list[tuple[int, int, int]] = []
    reuse_radius = block * 2
    new_history: list[FillRecord] = []

    for record in base_history:
        cy, cx = record.target_y, record.target_x
        y0, y1 = cy - half, cy + half + 1
        x0, x1 = cx - half, cx + half + 1
        if record.order not in affected_orders:
            sy, sx = record.source_y, record.source_x
            pid = record.source_patch_id
            chosen_cost = record.matching_cost
            tier = record.scale_fallback
            angle_gap = record.angle_gap_deg
            candidate_count = record.candidate_count
            # Frozen block: keep the recorded decision and its penalty slot.
        else:
            target_angle = float(field.angle[cy, cx])
            target_scale = float(field.scale[cy, cx])
            ranked = samples.rank_candidates(patch_records, target_angle,
                                             target_scale)
            best = None
            tier = len(ANGLE_TIERS) - 1
            tier_candidates = ranked
            for tier_index, limit in enumerate(ANGLE_TIERS):
                candidates = [c for c in ranked
                              if c["angle_gap_deg"] <= np.rad2deg(limit)]
                if candidates:
                    tier = tier_index
                    tier_candidates = candidates
                    break
            for cand in tier_candidates:
                pid_cand = cand["patch_id"]
                sy_cand, sx_cand = cand["center_y"], cand["center_x"]
                cost = _matching_cost(work, filled, (cy, cx),
                                      (sy_cand, sx_cand), half,
                                      gx, gy, gx, gy)
                nearby = sum(
                    1 for (ry, rx, rpid) in recent_sources
                    if rpid == pid_cand
                    and abs(ry - cy) + abs(rx - cx) <= reuse_radius)
                penalty = 12.0 * nearby
                total = cost + penalty
                if best is None or total < best[0]:
                    best = (total, cost, penalty, cand, sy_cand, sx_cand,
                            pid_cand)
            if best is None:
                ring = samples.annular_band(mask)
                work[mask & ~filled] = float(np.mean(image[ring]))
                filled |= mask
                break
            total, chosen_cost, penalty, cand, sy, sx, pid = best
            angle_gap = cand["angle_gap_deg"]
            candidate_count = len(tier_candidates)

        recent_sources.append((cy, cx, pid))
        source_block = work[sy - half:sy + half + 1,
                            sx - half:sx + half + 1]
        target_unknown = ~filled[y0:y1, x0:x1]
        work[y0:y1, x0:x1][target_unknown] = source_block[target_unknown]
        filled[y0:y1, x0:x1] = True

        py0, py1 = max(0, y0 - 2), min(work.shape[0], y1 + 2)
        px0, px1 = max(0, x0 - 2), min(work.shape[1], x1 + 2)
        pad_y0, pad_y1 = max(0, py0 - 1), min(work.shape[0], py1 + 1)
        pad_x0, pad_x1 = max(0, px0 - 1), min(work.shape[1], px1 + 1)
        local_gx, local_gy = util.image_gradients(
            work[pad_y0:pad_y1, pad_x0:pad_x1])
        gx[py0:py1, px0:px1] = local_gx[
            py0 - pad_y0:local_gx.shape[0] - (pad_y1 - py1),
            px0 - pad_x0:local_gx.shape[1] - (pad_x1 - px1)]
        gy[py0:py1, px0:px1] = local_gy[
            py0 - pad_y0:local_gy.shape[0] - (pad_y1 - py1),
            px0 - pad_x0:local_gy.shape[1] - (pad_x1 - px1)]
        grad_magnitude = np.hypot(gx, gy)
        new_history.append(FillRecord(
            order=record.order, target_y=cy, target_x=cx,
            source_y=sy, source_x=sx, source_patch_id=pid,
            matching_cost=round(float(chosen_cost), 6),
            angle_gap_deg=round(float(angle_gap), 4),
            scale_fallback=int(tier),
            reuse_penalty=round(float(penalty) if record.order
                                in affected_orders else record.reuse_penalty,
                                4),
            candidate_count=int(candidate_count),
            target_angle_deg=record.target_angle_deg))
    assert filled.all(), "replay synthesis left unfilled pixels"
    return work, new_history
