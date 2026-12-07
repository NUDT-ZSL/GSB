"""Deterministic latency statistics (nearest-rank percentiles)."""

import math


def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0
    k = max(1, math.ceil(p / 100 * len(sorted_vals)))
    return sorted_vals[k - 1]


def distribution(values):
    vals = sorted(values)
    if not vals:
        return {"count": 0, "min": 0, "p50": 0, "p90": 0, "p99": 0, "max": 0, "mean": 0}
    return {
        "count": len(vals),
        "min": vals[0],
        "p50": percentile(vals, 50),
        "p90": percentile(vals, 90),
        "p99": percentile(vals, 99),
        "max": vals[-1],
        "mean": round(sum(vals) / len(vals), 4),
    }
