"""Cause candidate ranking and retest suggestions (req 4).

Every defect region receives two cause scores: a reverberation cause
driven by the broadband elevation feature and a component-resonance
cause driven by the narrowband prominence feature combined with the
best component match.  The ranking summary states which spectral
feature decided the order; low-confidence regions get retest advice.
"""

from .constants import CONFIDENCE_THRESHOLD, RANK_MARGIN


def _feature_score(value):
    return value / (value + 2.0) if value > 0 else 0.0


def rank_causes(regions, matches):
    """Rank cause candidates per region and emit retest suggestions."""
    by_region = {}
    for match in matches:
        by_region.setdefault(match["region_id"], []).append(match)

    rankings = []
    retests = []
    for region in regions:
        region_matches = by_region.get(region["region_id"], [])
        best = max(region_matches, key=lambda m: m["score"], default=None)
        elevation = region["broadband_elevation"]
        prominence = region["narrowband_prominence"]

        rev_score = _feature_score(elevation)
        res_score = _feature_score(prominence) * (0.4 + 0.6 * (best["score"] if best else 0.0))

        candidates = [
            {
                "cause": "reverberation_standing_wave",
                "score": round(rev_score, 6),
                "feature": "broadband_elevation",
                "feature_value": round(elevation, 6),
                "component_id": None,
            },
            {
                "cause": "component_resonance",
                "score": round(res_score, 6),
                "feature": "narrowband_prominence",
                "feature_value": round(prominence, 6),
                "component_id": best["component_id"] if best else None,
            },
        ]
        candidates.sort(key=lambda c: c["score"], reverse=True)
        for rank, candidate in enumerate(candidates, start=1):
            candidate["rank"] = rank

        top, second = candidates[0], candidates[1]
        deciding = top["feature"]
        summary = (
            f"region {region['region_id']}: narrowband prominence "
            f"{prominence:.2f} vs broadband elevation {elevation:.2f}; "
            f"'{deciding}' decides the order -> "
            f"{top['cause']} ({top['score']:.3f}) ahead of "
            f"{second['cause']} ({second['score']:.3f})"
        )
        rankings.append(
            {
                "region_id": region["region_id"],
                "candidates": candidates,
                "deciding_feature": deciding,
                "summary": summary,
            }
        )

        gap = top["score"] - second["score"]
        if top["score"] < CONFIDENCE_THRESHOLD or gap < RANK_MARGIN:
            retests.append(
                {
                    "region_id": region["region_id"],
                    "reason": (
                        f"top cause score {top['score']:.3f} "
                        f"(threshold {CONFIDENCE_THRESHOLD}), "
                        f"score gap {gap:.3f} (margin {RANK_MARGIN})"
                    ),
                    "suggestion": (
                        f"densify measurement points inside box {region['box']} "
                        f"and re-run detection for this region"
                    ),
                }
            )
    return rankings, retests
