"""Fixed default parameters for the offline deterministic sample."""

from __future__ import annotations

import copy
from typing import Any

DEFAULT_SEED = 20261205

SENSOR_TYPES: dict[str, str] = {
    "strain": "应变",
    "displacement": "位移",
    "vibration": "振动",
}

SENSOR_TYPE_ALIASES: dict[str, str] = {
    "strain": "strain",
    "STR": "strain",
    "STRAIN": "strain",
    "应变": "strain",
    "displacement": "displacement",
    "DISP": "displacement",
    "DISPLACEMENT": "displacement",
    "位移": "displacement",
    "vibration": "vibration",
    "VIB": "vibration",
    "VIBRATION": "vibration",
    "振动": "vibration",
}

DEFAULT_PARAMS: dict[str, Any] = {
    "schema_version": "1.0.0",
    "time_base": "UNIFIED_REFERENCE_CLOCK_MILLISECONDS",
    "origin_ms": 1796428800000,
    "window_duration_ms": 120000,
    "window_start_interval_ms": 180000,
    "window_count": 10,
    "cooldown_ms": 30000,
    "boundary_policy": "strict_interior_coverage_with_boundary_audit",
    "decision_window_rule": "half_open_start_inclusive_end_exclusive",
    "ruling_policy": {
        "retain_when": "at least one high-confidence mapped event is strictly inside the window",
        "insufficient_when": "no reliable interior event but boundary or low-confidence interval candidate exists",
        "rollback_when": "no reliable interior event and no boundary or uncertainty candidate",
        "minimum_reliable_events": 1,
    },
    "confidence_rules": {
        "min_anchors_high": 6,
        "max_median_rtt_ms": 100,
        "max_offset_iqr_ms": 30,
        "max_mad_ms": 20,
        "max_uncertainty_half_width_ms": 80,
    },
    "revision": {
        "enabled": True,
        "device_id": "STRAIN-S02",
        "bias_ms": -2520,
        "label": "field-calibration-bias-revision",
    },
}


def resolve_params(
    seed: int | None = None, overrides: dict[str, Any] | None = None
) -> dict[str, Any]:
    params = copy.deepcopy(DEFAULT_PARAMS)
    if seed is not None:
        params["seed"] = int(seed)
    if overrides:
        for key, value in overrides.items():
            if value is not None:
                params[key] = value
    params.setdefault("seed", DEFAULT_SEED)
    return params
