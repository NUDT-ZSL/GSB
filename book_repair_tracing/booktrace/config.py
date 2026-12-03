from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data" / "generated"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
BATCH_DIR = OUTPUT_DIR / "batches"
DB_PATH = PROJECT_ROOT / "data" / "booktrace.db"

SEED = 20261204
SPLIT_SEED = 20261204

TARGET_PAGE_ID = "PAGE-WS-FLIP-001"
WATER_CLASS = "water_stain"
NORMAL_CLASS = "normal"

LABEL_ORDER = [
    NORMAL_CLASS,
    WATER_CLASS,
    "edge_break",
    "fiber_loss",
    "color_fade",
]

LABEL_CN = {
    NORMAL_CLASS: "否定/无缺损",
    WATER_CLASS: "水渍缺损",
    "edge_break": "破损边缘",
    "fiber_loss": "纤维缺损",
    "color_fade": "色差褪色",
}


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    cn_name: str
    min_value: float
    max_value: float
    bin_count: int = 5


FEATURE_SPECS: list[FeatureSpec] = [
    FeatureSpec("texture_roughness", "纸张纹理", 0.0, 100.0, 5),
    FeatureSpec("fiber_direction_deg", "纤维走向", 0.0, 180.0, 5),
    FeatureSpec("edge_damage_score", "破损边缘", 0.0, 100.0, 5),
    FeatureSpec("color_delta_e", "色差", 0.0, 30.0, 5),
]

FEATURE_KEYS = [spec.key for spec in FEATURE_SPECS]

ANCHOR_SAMPLE_ID = "TR-WATER-ANCHOR-001"
NEW_FIBER_SOURCE_ID = "SRC-TR-FIB-NEW-BOUND"
OLD_TEXTURE_REVIEW_SOURCE_ID = "SRC-TR-TEX-REVIEW"

DOMINANT_INFLUENCE_THRESHOLD = 0.05
COOCCURRENCE_THRESHOLD = 0.005
COOCCURRENCE_THRESHOLD_V1 = 0.005
COOCCURRENCE_THRESHOLD_V2 = 0.0005
FORBIDDEN_JOINT_SHIFT = 0.10
TOP_ATTRIBUTION_COUNT = 8

ENSEMBLE_WEIGHT_GRID_STEP = 0.05
ENSEMBLE_WEIGHT_MIN = 0.10
ENSEMBLE_WEIGHT_MAX = 0.90


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
