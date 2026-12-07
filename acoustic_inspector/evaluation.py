"""Ground-truth verification of detected regions and matches (req 5).

Detected regions are checked against the defect regions embedded in the
synthetic survey map.  The report counts missed defects, false alarms
and component mismatches, and provides positional evidence for the
first inconsistent region.  Detections in sparse areas not covered by
the measurement layout are reported as unverifiable and excluded from
the false-alarm and mismatch counts.
"""

import math

from .constants import COVERAGE_RADIUS_M, MATCH_CENTER_TOL_M

_KIND_OF_TRUTH = {
    "reverberation": "reverberation_broadband",
    "resonance": "resonance_narrowband",
}


def _distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _is_covered(center, meas_points, radius=COVERAGE_RADIUS_M):
    return any(_distance(center, p["plan_xy"]) <= radius for p in meas_points)


def evaluate(regions, matches, truth_defects, meas_points):
    """Compare detections/matches against embedded ground truth."""
    by_region = {}
    for match in matches:
        by_region.setdefault(match["region_id"], []).append(match)
    for region_matches in by_region.values():
        region_matches.sort(key=lambda m: m["score"], reverse=True)

    used_regions = set()
    missed = []
    mismatches = []
    position_checks = []
    first_inconsistent = None

    for defect in truth_defects:
        want_kind = _KIND_OF_TRUTH[defect["kind"]]
        best_region, best_error = None, None
        for region in regions:
            if region["kind"] != want_kind or region["region_id"] in used_regions:
                continue
            error = _distance(region["center"], defect["center"])
            if error <= max(defect["radius"], MATCH_CENTER_TOL_M) and (
                best_error is None or error < best_error
            ):
                best_region, best_error = region, error
        if best_region is None:
            missed.append(defect["defect_id"])
            if first_inconsistent is None:
                first_inconsistent = {
                    "defect_id": defect["defect_id"],
                    "issue": "missed",
                    "evidence": {
                        "truth_center": defect["center"],
                        "truth_kind": want_kind,
                        "detected_centers": [r["center"] for r in regions],
                    },
                }
            continue
        used_regions.add(best_region["region_id"])
        position_checks.append(
            {
                "defect_id": defect["defect_id"],
                "region_id": best_region["region_id"],
                "position_error_m": round(best_error, 6),
            }
        )
        labels = defect["component_labels"]
        if labels:
            region_matches = by_region.get(best_region["region_id"], [])
            top = region_matches[0] if region_matches else None
            predicted = top["component_id"] if top else None
            if predicted not in labels:
                mismatches.append(
                    {
                        "defect_id": defect["defect_id"],
                        "region_id": best_region["region_id"],
                        "expected": labels,
                        "predicted": predicted,
                    }
                )
                if first_inconsistent is None:
                    first_inconsistent = {
                        "defect_id": defect["defect_id"],
                        "issue": "component_mismatch",
                        "evidence": {
                            "truth_center": defect["center"],
                            "region_center": best_region["center"],
                            "position_error_m": round(best_error, 6),
                            "expected_labels": labels,
                            "predicted_label": predicted,
                        },
                    }

    false_alarms = []
    unverifiable = []
    for region in regions:
        if region["region_id"] in used_regions:
            continue
        if not _is_covered(region["center"], meas_points):
            unverifiable.append(
                {
                    "region_id": region["region_id"],
                    "center": region["center"],
                    "note": "sparse area, no ground-truth coverage; cannot verify",
                }
            )
        else:
            false_alarms.append(region["region_id"])

    return {
        "counts": {
            "truth_defects": len(truth_defects),
            "detected_regions": len(regions),
            "missed": len(missed),
            "false_alarms": len(false_alarms),
            "mismatches": len(mismatches),
            "unverifiable": len(unverifiable),
        },
        "missed_defects": missed,
        "false_alarm_regions": false_alarms,
        "mismatches": mismatches,
        "unverifiable_regions": unverifiable,
        "position_checks": position_checks,
        "first_inconsistent": first_inconsistent,
    }
