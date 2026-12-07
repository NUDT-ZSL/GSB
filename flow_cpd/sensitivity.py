"""Run several sensitivity presets and quantify result stability."""

from __future__ import annotations

import numpy as np

from .caliber import annotate
from .classification import classify
from .config import DetectConfig, SENSITIVITY_PRESETS
from .decomposition import decompose
from .detection import detect_segments


def run_preset(norm, config: DetectConfig, holiday_months):
    deco = decompose(norm.months, norm.values, norm.imputed, config)
    segments = detect_segments(deco.robust_z, norm.months, config)
    segments = classify(segments, deco.robust_z, deco.baseline, deco.values,
                        deco.scale, config,
                        holiday_months, norm.months)
    events = caliber_event_months_from_norm(norm)
    segments = annotate(segments, events, config)
    return deco, segments


def caliber_event_months_from_norm(norm):
    events = []
    versions = norm.caliber_versions
    for i in range(1, len(versions)):
        if versions[i] != versions[i - 1]:
            events.append((norm.months[i], versions[i], 0.0))
    return events


def compare(norm, holiday_months,
            presets: dict[str, DetectConfig] | None = None) -> dict:
    presets = presets or SENSITIVITY_PRESETS
    results = {}
    for name, config in presets.items():
        _deco, segments = run_preset(norm, config, holiday_months)
        results[name] = {
            "segment_count": len(segments),
            "boundary_months": [s.start_month for s in segments[1:]],
            "categories": [s.category for s in segments],
            "segments": [s.to_dict() for s in segments],
        }

    counts = {name: payload["segment_count"]
              for name, payload in results.items()}
    stability = _stability(results)
    recommended = _recommend(counts, stability)
    return {
        "station": norm.station,
        "direction": norm.direction,
        "presets": results,
        "segment_counts": counts,
        "stability": stability,
        "recommended": recommended,
    }


def _stability(results: dict) -> dict:
    # Boundary agreement: fraction of balanced boundaries reproduced within
    # one month by each other preset.
    reference = "balanced" if "balanced" in results else next(iter(results))
    ref_bounds = np.array(results[reference]["boundary_months"], dtype=float)
    per_preset = {}
    for name, payload in results.items():
        bounds = np.array(payload["boundary_months"], dtype=float)
        if ref_bounds.size == 0:
            agreement = 1.0
        elif bounds.size == 0:
            agreement = 0.0
        else:
            dist = np.abs(ref_bounds[:, None] - bounds[None, :])
            agreement = float(np.mean(np.min(dist, axis=1) <= 1))
        per_preset[name] = {
            "boundary_agreement_vs_balanced": round(agreement, 3),
            "category_set": sorted(set(payload["categories"])),
        }
    counts = [p["segment_count"] for p in results.values()]
    return {
        "count_spread": max(counts) - min(counts),
        "per_preset": per_preset,
        "reference_preset": reference,
    }


def _recommend(counts: dict, stability: dict) -> str:
    spread = stability["count_spread"]
    if spread <= 1:
        return "balanced"
    # High count spread means the series is sensitive; stay conservative to
    # avoid outlier-driven segments.
    return "low" if spread >= 3 else "balanced"
