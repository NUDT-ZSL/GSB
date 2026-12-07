from __future__ import annotations

DEFAULT_SEED = 20261208

N_WORKPIECES = 30
WORKPIECE_IDS = tuple(f"WP-{index:02d}" for index in range(1, N_WORKPIECES + 1))
STAGES = ("rough_grind", "fine_grind", "polish")
STAGE_CODES = {"rough_grind": "R", "fine_grind": "F", "polish": "P"}

HOLDOUT_WORKPIECES = tuple(f"WP-{index:02d}" for index in range(24, 31))
UPGRADE_SCOPE_WORKPIECES = (
    "WP-02",
    "WP-05",
    "WP-08",
    "WP-11",
    "WP-14",
    "WP-17",
    "WP-20",
    "WP-24",
    "WP-27",
    "WP-30",
)

DUPLICATE_KEYS = (
    ("WP-02", "rough_grind"),
    ("WP-05", "polish"),
    ("WP-09", "fine_grind"),
    ("WP-13", "rough_grind"),
    ("WP-17", "polish"),
    ("WP-21", "fine_grind"),
)

SUPERSEDED_KEYS = (
    ("WP-04", "fine_grind"),
    ("WP-10", "polish"),
    ("WP-18", "rough_grind"),
    ("WP-22", "fine_grind"),
)

VOIDED_KEYS = (
    ("WP-06", "rough_grind"),
    ("WP-15", "fine_grind"),
    ("WP-24", "polish"),
)

LATE_LABEL_KEYS = (
    ("WP-03", "fine_grind"),
    ("WP-11", "polish"),
    ("WP-19", "rough_grind"),
)

LEGACY_DUAL_VERSION_KEY = ("WP-05", "fine_grind")

MEASUREMENT_WINDOW_START = "2026-01-05T08:00:00+08:00"
CALIBRATION_V1_EFFECTIVE = "2025-10-01T00:00:00+08:00"
CALIBRATION_V2_EFFECTIVE = "2026-03-01T00:00:00+08:00"
CALIBRATION_V21_EFFECTIVE = "2026-04-01T00:00:00+08:00"
UPGRADE_ANALYSIS_AT = "2026-03-05T00:00:00+08:00"
HISTORY_READBACK_AT = "2026-04-10T00:00:00+08:00"
LEGACY_POOL_BUILT_AT = "2026-02-20T00:00:00+08:00"

STAGE_LABELS = {
    "rough_grind": "粗磨",
    "fine_grind": "精磨",
    "polish": "抛光",
}

