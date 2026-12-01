"""Deterministic domain constants shared by parsing, generation and recall."""

from __future__ import annotations


SCHEMA_VERSION = "1.0"
FIXED_SEED = 20261202
HISTOGRAM_BINS = 16
SHAPE_DIMENSIONS = 12

# The samples deliberately stay in a small, closed numeric version space.  The
# open ends use finite sentinels so every parsed interval remains JSON-safe and
# directly comparable.
VERSION_FLOOR = 0.0
VERSION_CEILING = 999.0

MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "RV-40E": ("RV-40E", "RV40E", "RV-40-E", "40E"),
    "RV-63E": ("RV-63E", "RV63E", "RV-63-E", "63E"),
    "RV-110E": ("RV-110E", "RV110E", "RV-110-E", "110E"),
    "RV-160E": ("RV-160E", "RV160E", "RV-160-E", "160E"),
    "RV-180E": ("RV-180E", "RV180E", "RV-180-E", "180E"),
}

CATEGORY_INFO: dict[str, dict[str, object]] = {
    "END_COVER": {
        "name": "端盖",
        "aliases": (
            "端盖总成",
            "输出轴端盖",
            "输出端盖",
            "输入端盖",
            "END_COVER",
            "端盖",
        ),
    },
    "BEARING_COVER": {
        "name": "轴承盖",
        "aliases": ("轴承端盖", "BEARING_COVER", "轴承盖"),
    },
    "OIL_SEAL_COVER": {
        "name": "油封盖",
        "aliases": ("油封端盖", "OIL_SEAL_COVER", "油封盖"),
    },
    "VENT_PLUG": {
        "name": "透气塞",
        "aliases": ("通气塞", "VENT_PLUG", "透气塞"),
    },
}

CATEGORY_NAMES: dict[str, str] = {
    code: str(info["name"]) for code, info in CATEGORY_INFO.items()
}

DOMAIN_KEYWORDS: tuple[str, ...] = (
    "输出轴端",
    "输出端",
    "输入端",
    "加强筋",
    "铝合金",
    "密封失效",
    "漏油",
    "渗油",
    "裂纹",
    "磨损",
    "锈蚀",
    "变形",
    "异响",
    "高温",
    "密封",
    "法兰",
    "螺栓",
    "安装孔",
    "轴承",
    "油封",
    "轴颈",
    "铸铁",
    "散热",
    "透气",
    "通气",
    "堵塞",
    "定位",
    "更换",
    "维修",
)

KEYWORD_SYNONYMS: dict[str, str] = {
    "渗漏": "漏油",
    "油渗": "渗油",
    "裂痕": "裂纹",
    "磨损痕迹": "磨损",
    "发热": "高温",
}

TEXT_WEIGHTS = {
    "model": 0.45,
    "category": 0.30,
    "keyword": 0.25,
}

APPEARANCE_WEIGHTS = {
    "histogram": 0.65,
    "shape": 0.35,
}

FUSION_WEIGHTS = {
    "appearance": 0.65,
    "adaptation": 0.35,
}

DEFAULT_APPEARANCE_MIN_SCORE = 0.35
DEFAULT_TEXT_MIN_SCORE = 0.35
DEFAULT_MIN_RECOMMENDATIONS = 2

CHAIN_STATUS_LABELS = {
    "complete": "链路完整",
    "model_mismatch": "机型不符",
    "category_mismatch": "类别不符",
    "version_not_covered": "版本区间不覆盖",
    "reference_conflict": "多重引用冲突",
}

CHAIN_LINK_SCORES = {
    "complete": 1.0,
    "model_mismatch": 0.10,
    "category_mismatch": 0.20,
    "version_not_covered": 0.30,
    "reference_conflict": 0.05,
}
