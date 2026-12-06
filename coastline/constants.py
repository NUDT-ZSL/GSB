from __future__ import annotations

DEFAULT_SEED = 20261207
FORMAT_VERSION = 1

IMAGE_WIDTH = 640
IMAGE_HEIGHT = 400

MORPHOLOGY_CLASSES = (
    "tidal_flat",
    "salt_marsh",
    "beach",
    "mudflat",
)

MORPHOLOGY_LABELS = {
    "tidal_flat": "潮滩",
    "salt_marsh": "盐沼",
    "beach": "砂质海滩",
    "mudflat": "泥滩",
}

CHANGE_CLASSES = (
    "stable",
    "slight_erosion",
    "significant_erosion",
    "accretion",
)

CHANGE_LABELS = {
    "stable": "稳定",
    "slight_erosion": "轻微侵蚀",
    "significant_erosion": "显著侵蚀",
    "accretion": "淤涨",
}

CHANGE_CODES = {
    "stable": 0,
    "slight_erosion": 1,
    "significant_erosion": 2,
    "accretion": 3,
}

CHANGE_CODE_NAMES = {value: key for key, value in CHANGE_CODES.items()}

CHANGE_COLORS = {
    "stable": (89, 187, 138),
    "slight_erosion": (238, 183, 82),
    "significant_erosion": (220, 83, 75),
    "accretion": (64, 137, 210),
}

STABLE_ABS_PX = 2.0
SIGNIFICANT_EROSION_PX = -7.0

OFFSET_TOLERANCE_PX = 1.25
MIN_CLASS_REGION_PIXELS = 20

SHORELINE_COLOR = (255, 0, 186)
SKETCH_LINE_COLOR = (72, 84, 96)

ZONE_HALF_WIDTH_PX = 58
CONTOUR_STEP_PX = 2.5
SPARSE_SPACING_PX = 140.0
MIN_VERTEX_SPACING_PX = 6.0
TURN_THRESHOLD_DEG = 8.0

DEFAULT_CHANNELS = ("tide", "wave")
RESPONSE_CHANNELS = ("tide", "wave")
