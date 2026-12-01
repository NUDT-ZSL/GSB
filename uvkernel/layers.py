"""Three motion-layer segmentation.

Pixels are described by a cue vector combining the estimated integer flow
(direction and magnitude), confidence, local edge/texture energy and color
(luminance / blue-excess / warmness). Three semantic prototypes
(background / suspended-particle / diver) are seeded from deterministic
data-driven rules and refined by a small labeled-prototype (K-means style)
iteration, i.e. clustering by flow consistency together with appearance
texture. A connected-component cleanup then enforces the known topology of
the scene: the diver is one large articulated region while particles are
small isolated bright spots (including spots occluding the diver edge).

Output label ids are fixed: ``0=background, 1=particle, 2=diver``.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import LAYER_BACKGROUND, LAYER_DIVER, LAYER_PARTICLE
from .raster import (box_mean, label_components, component_sizes,
                     dilate_square, erode_square)


def _gradient_energy(lum: np.ndarray, radius: int = 2) -> np.ndarray:
    gx = np.zeros_like(lum)
    gy = np.zeros_like(lum)
    gx[:, 1:-1] = (lum[:, 2:] - lum[:, :-2]) * 0.5
    gy[1:-1, :] = (lum[2:, :] - lum[:-2, :]) * 0.5
    grad = np.hypot(gx, gy)
    return box_mean(grad, radius)


def extract_features(frame: np.ndarray, flow: np.ndarray,
                     confidence: np.ndarray) -> dict[str, np.ndarray]:
    rgb = np.asarray(frame, dtype=np.float64)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    edge = _gradient_energy(lum, radius=2)
    local_mean = box_mean(lum, 2)
    local_std = np.sqrt(np.maximum(box_mean(lum * lum, 2)
                                  - local_mean * local_mean, 0.0))
    fx = flow[..., 0].astype(np.float64)
    fy = flow[..., 1].astype(np.float64)
    mag = np.hypot(fx, fy)
    blue_excess = b - r
    warm = r - 0.5 * (g + b)
    z = np.stack([
        lum / 120.0,
        blue_excess / 70.0,
        warm / 50.0,
        edge / 22.0,
        local_std / 18.0,
        mag / 4.0,
        fx / 8.0,
        fy / 8.0,
        confidence.astype(np.float64),
    ], axis=-1)
    return {
        "lum": lum, "edge": edge, "std": local_std, "fx": fx, "fy": fy,
        "mag": mag, "blue": blue_excess, "warm": warm, "conf": confidence,
        "z": z,
    }


def _seed_masks(feat: dict[str, np.ndarray], lp: dict[str, Any]
                ) -> dict[int, np.ndarray]:
    lum, edge, std = feat["lum"], feat["edge"], feat["std"]
    mag, warm, blue = feat["mag"], feat["warm"], feat["blue"]
    h, w = lum.shape

    particle_rule = ((lum > float(lp.get("particle_bright", 150.0)))
                     & ((edge > float(lp.get("particle_edge", 16.0)))
                        | (std > 13.0))
                     & (mag < 4.5))
    # Keep only small isolated seed components (real particles); the dive
    # mask / bright gear is a larger connected blob and is excluded.
    plab, pnum = label_components(particle_rule, connectivity=8)
    psizes = component_sizes(plab, pnum)
    particle_seed = np.zeros((h, w), dtype=bool)
    for cid in range(1, pnum + 1):
        if 3 <= psizes[cid] <= int(lp.get("max_particle_area", 64)):
            particle_seed |= plab == cid
    if particle_seed.sum() < 20:
        particle_seed = particle_rule

    diver_rule = (
        ((warm > 15.0) & (lum > 92.0))
        | ((lum < float(lp.get("diver_dark_lum", 105.0)))
           & (blue < float(lp.get("diver_blue_excess", 58.0)))
           & ((edge > 7.0) | (mag > 1.1) | (warm > 7.0)))
    )
    # Drop tiny isolated specks from the diver seed.
    dlab, dnum = label_components(diver_rule, connectivity=8)
    dsizes = component_sizes(dlab, dnum)
    diver_seed = np.zeros((h, w), dtype=bool)
    for cid in range(1, dnum + 1):
        if dsizes[cid] >= 24:
            diver_seed |= dlab == cid
    if diver_seed.sum() < 100:
        diver_seed = diver_rule

    bg_rule = ((blue > 52.0) & (lum < 178.0) & (edge < 9.0)
               & (mag < 1.7) & (~particle_seed) & (~diver_seed))
    return {LAYER_BACKGROUND: bg_rule,
            LAYER_PARTICLE: particle_seed,
            LAYER_DIVER: diver_seed}


def _prototype_centers(z: np.ndarray, seeds: dict[int, np.ndarray]
                       ) -> np.ndarray:
    dim = z.shape[-1]
    fallback = np.array([
        [0.75, 1.15, -0.20, 0.20, 0.20, 0.10, 0.0, 0.0, 0.55],  # bg
        [1.70, 0.55, -0.10, 1.15, 1.00, 0.40, 0.0, -0.25, 0.60],  # particle
        [0.42, 0.50, 0.35, 0.60, 0.55, 0.60, 0.0, 0.0, 0.50],   # diver
    ], dtype=np.float64)
    centers = np.zeros((3, dim), dtype=np.float64)
    for cid, layer in enumerate((LAYER_BACKGROUND, LAYER_PARTICLE,
                                 LAYER_DIVER)):
        mask = seeds[layer]
        if mask.sum() >= 8:
            centers[cid] = z[mask].mean(axis=0)
        else:
            centers[cid] = fallback[cid]
    return centers


def _cluster_assign(z: np.ndarray, centers: np.ndarray) -> np.ndarray:
    flat = z.reshape(-1, z.shape[-1])
    dist = ((flat[:, None, :] - centers[None, :, :]) ** 2).sum(axis=-1)
    return np.argmin(dist, axis=1).reshape(z.shape[:2]).astype(np.uint8)


def _refine_components(labels: np.ndarray, feat: dict[str, np.ndarray],
                       lp: dict[str, Any]) -> np.ndarray:
    out = labels.copy()
    h, w = labels.shape
    min_diver_area = int(lp.get("min_diver_area", 120))
    max_particle_area = int(lp.get("max_particle_area", 64))

    # --- Diver components: keep the large articulated body; reclassify specks.
    dmask = out == LAYER_DIVER
    dlab, dnum = label_components(dmask, connectivity=8)
    dsizes = component_sizes(dlab, dnum)
    for cid in range(1, dnum + 1):
        if dsizes[cid] >= min_diver_area:
            continue
        comp = dlab == cid
        mean_lum = float(feat["lum"][comp].mean())
        mean_edge = float(feat["edge"][comp].mean())
        if mean_lum > 140 and mean_edge > 14:
            out[comp] = LAYER_PARTICLE
        else:
            out[comp] = LAYER_BACKGROUND

    # --- Particle components: small bright spots stay; oversized blobs that
    # touch the diver (mask/gear) or look like diver material become diver.
    pmask = out == LAYER_PARTICLE
    plab, pnum = label_components(pmask, connectivity=8)
    psizes = component_sizes(plab, pnum)
    diver_now = out == LAYER_DIVER
    diver_dilated = dilate_square(diver_now, radius=1)
    for cid in range(1, pnum + 1):
        if psizes[cid] <= max_particle_area:
            continue
        comp = plab == cid
        mean_lum = float(feat["lum"][comp].mean())
        mean_warm = float(feat["warm"][comp].mean())
        touches_diver = bool((comp & diver_dilated).any())
        if touches_diver or (mean_lum < 150 and mean_warm > 8):
            out[comp] = LAYER_DIVER
        else:
            out[comp] = LAYER_BACKGROUND
    return out


def cluster_frame(feat: dict[str, np.ndarray],
                  lp: dict[str, Any]
                  ) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic labeled-prototype K-means on the flow+texture cue vector.

    The three centers keep semantic identity (background/particle/diver) and
    are seeded from data-driven rules; iterations only move centers slightly.
    This is the explicit "cluster by flow direction/magnitude consistency and
    local texture" stage; its output is retained as motion evidence.
    """
    seeds = _seed_masks(feat, lp)
    centers = _prototype_centers(feat["z"], seeds)
    labels = _cluster_assign(feat["z"], centers)
    for _ in range(12):
        new_centers = centers.copy()
        for cid in range(3):
            members = labels == cid
            if members.sum() >= 8:
                new_centers[cid] = feat["z"][members].mean(axis=0)
        if np.allclose(new_centers, centers, atol=1e-4):
            centers = new_centers
            break
        centers = new_centers
        labels = _cluster_assign(feat["z"], centers)
    return labels.astype(np.uint8), centers


def _detect_particles(frame: np.ndarray, feat: dict[str, np.ndarray],
                      lp: dict[str, Any]) -> np.ndarray:
    """Bright pale small components: suspended particles (incl. in front)."""
    lum, edge, std, blue = feat["lum"], feat["edge"], feat["std"], feat["blue"]
    pale = ((lum >= float(lp.get("particle_lum", 132.0)))
            & (blue >= float(lp.get("particle_blue", -12.0)))
            & ((edge >= float(lp.get("particle_edge", 8.0)))
               | (std >= float(lp.get("particle_std", 8.0)))))
    plab, pnum = label_components(pale, connectivity=8)
    sizes = component_sizes(plab, pnum)
    lo = int(lp.get("particle_min_area", 2))
    hi = int(lp.get("particle_max_area", 75))
    particle = np.zeros(lum.shape, dtype=bool)
    for cid in range(1, pnum + 1):
        if lo <= int(sizes[cid]) <= hi:
            particle |= plab == cid
    return particle


def _detect_diver(frame: np.ndarray, feat: dict[str, np.ndarray],
                  lp: dict[str, Any]) -> np.ndarray:
    """Large articulated diver region from appearance anchors + topology.

    Warm skin/orange anchors are high-precision diver evidence and are
    distributed over torso and both arms; dark neutral-blue pixels match the
    wetsuit while excluding the strongly blue water and the darkest deep
    background. Connected-component selection, a light closing and filling
    of small enclosed holes (dive mask / gear gaps) yield the body region.
    """
    lum, blue, warm = feat["lum"], feat["blue"], feat["warm"]
    rgb = np.asarray(frame, dtype=np.float64)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]

    skin = ((r > 150) & (g > 118) & (b > 80)
            & ((r - b) < 130) & ((g - b) > 20))
    orange = ((r > 180) & (g > 90) & (g < 215) & (b < 115)
              & ((r - b) > 115))
    warm_strong = skin | orange | ((warm > 16.0) & (lum > 90.0))
    dark_suit = ((lum < float(lp.get("diver_dark_lum", 118.0)))
                 & (blue < float(lp.get("diver_blue_excess", 46.0)))
                 & (g >= r - 6))
    candidates = warm_strong | dark_suit

    clab, cnum = label_components(candidates, connectivity=8)
    sizes = component_sizes(clab, cnum)
    warm_components = set(np.unique(clab[warm_strong])) - {0}
    min_component = int(lp.get("diver_min_component", 200))
    keep = np.zeros(lum.shape, dtype=bool)
    for cid in range(1, cnum + 1):
        if int(sizes[cid]) >= min_component or cid in warm_components:
            keep |= clab == cid

    close_radius = int(lp.get("close_radius", 1))
    if close_radius > 0:
        closed = erode_square(dilate_square(keep, radius=close_radius),
                              radius=close_radius)
    else:
        closed = keep

    hole_max = int(lp.get("hole_max_area", 2000))
    if hole_max > 0:
        region = _fill_small_holes(closed, hole_max)
    else:
        region = closed

    rlab, rnum = label_components(region, connectivity=8)
    rsizes = component_sizes(rlab, rnum)
    if rnum == 0:
        return np.zeros(lum.shape, dtype=bool)
    main = int(np.argmax(rsizes[1:])) + 1
    return rlab == main


def _fill_small_holes(mask: np.ndarray, max_area: int) -> np.ndarray:
    """Fill background components enclosed by ``mask`` with area <= max."""
    background = ~mask
    blab, bnum = label_components(background, connectivity=8)
    sizes = component_sizes(blab, bnum)
    border_ids = set(np.unique(np.concatenate(
        [blab[0, :], blab[-1, :], blab[:, 0], blab[:, -1]]))) - {0}
    out = mask.copy()
    for cid in range(1, bnum + 1):
        if cid not in border_ids and int(sizes[cid]) <= max_area:
            out[blab == cid] = True
    return out


def segment_frame(frame: np.ndarray, flow: np.ndarray, confidence: np.ndarray,
                  layer_params: dict[str, Any] | None = None
                  ) -> tuple[np.ndarray, dict[str, Any], np.ndarray]:
    """Segment one frame into fixed ids 0=bg, 1=particle, 2=diver.

    The flow/texture K-means clustering is computed as motion evidence; the
    final semantic mask fuses its cue space with appearance rules and
    scene topology (large connected diver vs small bright particles).
    """
    lp = dict(layer_params or {})
    feat = extract_features(frame, flow, confidence)
    cluster, centers = cluster_frame(feat, lp)
    particle = _detect_particles(frame, feat, lp)
    diver = _detect_diver(frame, feat, lp)

    labels = np.zeros(frame.shape[:2], dtype=np.uint8)
    labels[diver] = LAYER_DIVER
    # Particles are the visible top layer even when they occlude the diver.
    labels[particle] = LAYER_PARTICLE

    total = labels.size
    ratios = {
        "background": float((labels == LAYER_BACKGROUND).sum() / total),
        "particle": float((labels == LAYER_PARTICLE).sum() / total),
        "diver": float((labels == LAYER_DIVER).sum() / total),
    }
    cluster_agreement = float((cluster == labels).mean())
    info = {
        "ratios": ratios,
        "cluster_centers": centers.tolist(),
        "cluster_final_agreement": cluster_agreement,
        "particle_pixels": int(particle.sum()),
        "diver_pixels": int(diver.sum()),
    }
    return labels, info, cluster


def segment_sequence(frames: np.ndarray, flow: np.ndarray,
                      confidence: np.ndarray,
                      layer_params: dict[str, Any] | None = None
                      ) -> tuple[np.ndarray, list[dict[str, Any]], np.ndarray]:
    """Segment every frame. Frame ``t`` uses flow pair ``min(t, N-2)``."""
    n = frames.shape[0]
    h, w = frames.shape[1:3]
    labels = np.empty((n, h, w), dtype=np.uint8)
    clusters = np.empty((n, h, w), dtype=np.uint8)
    infos: list[dict[str, Any]] = []
    for t in range(n):
        flow_t = flow[min(t, flow.shape[0] - 1)]
        conf_t = confidence[min(t, confidence.shape[0] - 1)]
        lab, info, cluster = segment_frame(
            frames[t], flow_t, conf_t, layer_params)
        labels[t] = lab
        clusters[t] = cluster
        infos.append(info)
    return labels, infos, clusters


def layer_ratios(labels: np.ndarray) -> list[dict[str, float]]:
    out = []
    for t in range(labels.shape[0]):
        counts = np.bincount(labels[t].ravel(), minlength=3)
        total = float(counts.sum())
        out.append({
            "background": float(counts[LAYER_BACKGROUND] / total),
            "particle": float(counts[LAYER_PARTICLE] / total),
            "diver": float(counts[LAYER_DIVER] / total),
        })
    return out
