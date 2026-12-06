"""Shared constants and default analysis settings."""

from __future__ import annotations

SCHEMA_VERSION = 1

METRICS = ("memory", "connections")

EVENT_TYPE_ALIASES = {
    "chapter_release": "chapter_release",
    "chapter_publish": "chapter_release",
    "resource_release": "chapter_release",
    "publish": "chapter_release",
    "release": "chapter_release",
    "reading_status": "reading_status",
    "read_status": "reading_status",
    "reading_callback": "reading_status",
    "read_callback": "reading_status",
}

DEFAULT_CONFIG = {
    "quantile": 0.75,
    "window_size": 5,
    "growth_threshold_ratio": 0.01,
    "event_pre_window_seconds": 900,
    "mad_scale": 1.4826,
    "zero_mad_variance_floor": 0.0,
    "priority": {
        "weights": {
            "exhaustion": 0.5,
            "affected_metrics": 0.25,
            "event_strength": 0.25,
        },
        "horizon_seconds": 3600,
        "event_type_weights": {
            "chapter_release": 1.0,
            "reading_status": 0.5,
        },
        "event_strength_scale": 2.0,
        "metric_count_scale": 2.0,
        "action_policy": {
            "event_linked_action": "cleanup",
            "unlinked_action": "expand",
            "expansion_ratio": 0.1,
        },
    },
}

DEFAULT_DEVIATION_THRESHOLD = 3.0

