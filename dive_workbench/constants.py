"""Shared constants for the workbench and deterministic sample generator."""

from __future__ import annotations

from pathlib import Path

DEFAULT_SEED = 20240601
SAMPLE_RATE = 48_000
FPS = 30
DURATION_S = 18.0
FRAME_WIDTH = 128
FRAME_HEIGHT = 72
FRAME_TICKS = SAMPLE_RATE // FPS

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
PROJECTS_DIR = ROOT / "projects"

CAMERAS = ("poolside", "handheld", "wide")
CAMERA_LABELS = {
    "poolside": "池边机",
    "handheld": "水下手持机",
    "wide": "广角机",
}

# The poolside camera is the timing reference.  Its local clock is also the
# unified timeline.  The other cameras deliberately start at different times
# and have small, opposing clock rates.
CAMERA_TRUTH = {
    "poolside": {"offset_s": 0.0, "rate": 1.0},
    "handheld": {"offset_s": 0.073, "rate": 1.0 + 38e-6},
    "wide": {"offset_s": 0.121, "rate": 1.0 - 24e-6},
}

SYNC_THRESHOLD_S = 0.100
MIN_PIP_INSET_PX = 12
SUBTITLE_HEIGHT_PX = 34
SUBTITLE_WIDTH_PX = 600
CANVAS_WIDTH = FRAME_WIDTH * 5
CANVAS_HEIGHT = FRAME_HEIGHT * 5

PROJECT_SCHEMA_VERSION = 1
DATA_SCHEMA_VERSION = 1
