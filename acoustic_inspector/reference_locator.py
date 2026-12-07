"""Independent defect-region reference locator (req 6).

Recomputes defect boxes and component match scores from the same
registered acoustic maps, the same adjacency rule and the same spectral
similarity definition as the main pipeline, but with a fully separate
implementation: it does NOT call the main pipeline's detection or
scoring functions.  Used to cross-check the main results pair by pair.
"""

import math

import numpy as np
from scipy.ndimage import label, uniform_filter

from . import constants as C


def _normalize(field, win_px):
    # Same definition as the main pipeline (background removal + global
    # MAD scaling) implemented with a box-filter background estimate.
    background = uniform_filter(field, size=win_px)
    residual = field - background
    mad = 1.4826 * np.median(np.abs(residual - np.median(residual)))
    return residual / (mad + C.MAD_FLOOR)


def _response(field, win_px):
    # Multi-scale DoG response via box filters at the spec'd scales.
    layers = []
    for s in win_px:
        inner = max(3, int(round(2 * s))) | 1
        outer = max(3, int(round(2 * C.DOG_RATIO * s))) | 1
        layers.append(uniform_filter(field, size=inner) - uniform_filter(field, size=outer))
    return np.max(np.stack(layers), axis=0)


def _polygon_distance(point, polygon):
    x, y = point
    inside = False
    n = len(polygon)
    best = math.inf
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            if x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
        dx, dy = x2 - x1, y2 - y1
        seg = dx * dx + dy * dy
        t = 0.0 if seg == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / seg))
        best = min(best, math.hypot(x - (x1 + t * dx), y - (y1 + t * dy)))
    return 0.0 if inside else best


def _cosine(a, b):
    dot = sum(p * q for p, q in zip(a, b))
    na = math.sqrt(sum(p * p for p in a))
    nb = math.sqrt(sum(q * q for q in b))
    return 0.0 if na == 0 or nb == 0 else dot / (na * nb)


def _extract(response, maps, kind, norm_bands):
    mask = response >= C.DETECTION_THRESHOLD
    mask[:2, :] = False
    mask[-2:, :] = False
    mask[:, :2] = False
    mask[:, -2:] = False
    labelled, count = label(mask)
    found = []
    for idx in range(1, count + 1):
        rows, cols = np.nonzero(labelled == idx)
        if len(rows) < C.MIN_REGION_PIXELS:
            continue
        peak = int(np.argmax(response[rows, cols]))
        py, px = int(rows[peak]), int(cols[peak])
        signature = [float(norm_bands[b, py, px]) for b in range(C.N_BANDS)]
        found.append(
            {
                "kind": kind,
                "center": [float(maps.grid_x[px]), float(maps.grid_y[py])],
                "box": [
                    float(maps.grid_x[cols.min()]),
                    float(maps.grid_y[rows.min()]),
                    float(maps.grid_x[cols.max()]),
                    float(maps.grid_y[rows.max()]),
                ],
                "spectrum_signature": signature,
            }
        )
    return found


def locate_and_score(maps, components, grid_resolution=C.GRID_RESOLUTION_M):
    """Independently locate regions and score component matches."""
    win_norm = max(3, int(round(2 * C.BACKGROUND_SIGMA_M / grid_resolution))) | 1
    win_scales = [s / grid_resolution for s in C.MULTISCALE_SIGMAS_M]
    norm_bands = np.stack(
        [_normalize(maps.bands[b], win_norm) for b in range(C.N_BANDS)]
    )

    broadband = norm_bands.mean(axis=0)
    prominence = norm_bands.max(axis=0) - np.median(norm_bands, axis=0)
    regions = _extract(_response(broadband, win_scales), maps, "reverberation_broadband", norm_bands)
    regions += _extract(_response(prominence, win_scales), maps, "resonance_narrowband", norm_bands)

    results = []
    for region in regions:
        candidates = []
        for comp in components:
            dist = _polygon_distance(region["center"], comp["polygon"])
            if dist <= C.ADJACENCY_MAX_DIST_M:
                candidates.append((comp, dist))
        candidates.sort(key=lambda item: item[1])
        distances = [d for _, d in candidates]
        uncertain = (
            len(candidates) >= 2
            and abs(distances[0] - distances[1]) < C.BOUNDARY_DIST_EPS_M
        )
        for comp, dist in candidates:
            reference = C.material_reference_spectrum(comp["material"])
            sim = _cosine(region["spectrum_signature"], reference)
            score = C.W_GEO * math.exp(-dist / C.GEO_SCORE_SCALE_M) + C.W_SPEC * max(0.0, sim)
            results.append(
                {
                    "kind": region["kind"],
                    "center": region["center"],
                    "component_id": comp["component_id"],
                    "distance_m": round(dist, 6),
                    "score": round(score, 6),
                    "boundary_uncertain": bool(uncertain),
                }
            )
    return results


def compare_with_main(main_regions, main_matches, reference_results, center_tol=0.5):
    """Pair main-pipeline matches with reference matches and diff scores."""
    main_by_region = {r["region_id"]: r for r in main_regions}
    pairs = []
    used_ref = set()
    for match in main_matches:
        region = main_by_region[match["region_id"]]
        best_idx, best_dist = None, None
        for idx, ref in enumerate(reference_results):
            if idx in used_ref or ref["component_id"] != match["component_id"]:
                continue
            dist = math.hypot(
                ref["center"][0] - region["center"][0],
                ref["center"][1] - region["center"][1],
            )
            if dist <= center_tol and (best_dist is None or dist < best_dist):
                best_idx, best_dist = idx, dist
        if best_idx is None:
            pairs.append(
                {
                    "region_id": match["region_id"],
                    "component_id": match["component_id"],
                    "main_score": match["score"],
                    "reference_score": None,
                    "score_diff": None,
                }
            )
        else:
            used_ref.add(best_idx)
            ref = reference_results[best_idx]
            pairs.append(
                {
                    "region_id": match["region_id"],
                    "component_id": match["component_id"],
                    "main_score": match["score"],
                    "reference_score": ref["score"],
                    "score_diff": round(abs(match["score"] - ref["score"]), 6),
                }
            )
    agreed = sum(1 for p in pairs if p["score_diff"] is not None)
    return {
        "pairs": pairs,
        "compared": len(pairs),
        "matched_pairs": agreed,
        "unmatched": len(pairs) - agreed,
    }
