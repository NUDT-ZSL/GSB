"""Region-to-component candidate matching (req 3).

Candidate components are collected by geometric adjacency between the
region centre and component polygons.  The match score combines the
adjacency distance with the cosine similarity between the region's
spectral signature and the component material reference spectrum.
Boundary cases (two candidates at nearly equal distance) keep all
candidates and are flagged as attribution-uncertain.
"""

import math

from .constants import (
    ADJACENCY_MAX_DIST_M,
    BOUNDARY_DIST_EPS_M,
    GEO_SCORE_SCALE_M,
    W_GEO,
    W_SPEC,
    material_reference_spectrum,
)


def _point_in_polygon(x, y, polygon):
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            cross = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < cross:
                inside = not inside
    return inside


def point_polygon_distance(point, polygon):
    """Distance from a point to a polygon; zero when inside."""
    x, y = point
    if _point_in_polygon(x, y, polygon):
        return 0.0
    best = math.inf
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        length_sq = dx * dx + dy * dy
        t = 0.0 if length_sq == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length_sq))
        dist = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
        best = min(best, dist)
    return best


def cosine_similarity(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def adjacency_candidates(center, components, max_dist=ADJACENCY_MAX_DIST_M):
    candidates = []
    for comp in components:
        dist = point_polygon_distance(center, comp["polygon"])
        if dist <= max_dist:
            candidates.append((comp, dist))
    candidates.sort(key=lambda item: item[1])
    return candidates


def match_score(distance, spectral_similarity):
    geo = math.exp(-distance / GEO_SCORE_SCALE_M)
    return W_GEO * geo + W_SPEC * max(0.0, spectral_similarity), geo


def match_regions(regions, components):
    """Build candidate component matches with scores for every region."""
    matches = []
    for region in regions:
        candidates = adjacency_candidates(region["center"], components)
        if not candidates:
            continue
        distances = [d for _, d in candidates]
        boundary_uncertain = (
            len(candidates) >= 2 and abs(distances[0] - distances[1]) < BOUNDARY_DIST_EPS_M
        )
        for comp, dist in candidates:
            reference = material_reference_spectrum(comp["material"])
            sim = cosine_similarity(region["spectrum_signature"], reference)
            score, geo = match_score(dist, sim)
            matches.append(
                {
                    "region_id": region["region_id"],
                    "component_id": comp["component_id"],
                    "distance_m": round(dist, 6),
                    "geo_score": round(geo, 6),
                    "spectral_similarity": round(sim, 6),
                    "score": round(score, 6),
                    "boundary_uncertain": bool(boundary_uncertain),
                }
            )
    return matches
