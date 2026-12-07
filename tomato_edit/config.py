"""Shared constants, action parsing and acceptance presets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

VERSION: Final = "1.0.0"

LATENT_DIM_BASE: Final = 12
LATENT_DIM_HASH_SPREAD: Final = 8
LATENT_DIM_AREA_GAIN: Final = 10

GEN_STEP_BASE: Final = 4
GEN_STEP_AREA_GAIN: Final = 8
GEN_STEP_MIN: Final = 6
GEN_STEP_MAX: Final = 24

BOUNDARY_BAND: Final = 4

ACTION_KEYWORDS: Final = {
    "highlight": (
        "高亮",
        "提亮",
        "highlight",
        "brighten",
        "boost",
    ),
    "deocclude": (
        "去遮挡",
        "去遮",
        "去除遮挡",
        "deocclude",
        "de-occlude",
        "unocclude",
        "un-occlude",
    ),
    "recolor": (
        "换色",
        "变色",
        "改色",
        "recolor",
        "recolour",
        "hue",
    ),
}

CONDITION_KEYWORDS: Final = (
    "果实",
    "成熟",
    "未成熟",
    "光泽",
    "哑光",
    "均匀",
    "柔和",
    "鲜明",
    "高光",
    "果萼",
    "红色",
    "橙色",
    "紫色",
    "绿色",
    "ripe",
    "unripe",
    "glossy",
    "matte",
    "uniform",
    "soft",
    "vivid",
    "specular",
    "calyx",
    "red",
    "orange",
    "purple",
    "green",
    "smooth",
    "crisp",
)

_TOKEN_RE: Final = re.compile(r"[A-Za-z0-9_\-]+|[\u3400-\u9fff]+")


@dataclass(frozen=True)
class DriftThresholds:
    boundary_displacement_px: float
    flow_inconsistency_px: float
    flicker_pixels: int
    flicker_ratio: float
    name: str

    def as_dict(self) -> dict[str, float | int | str]:
        return {
            "name": self.name,
            "boundary_displacement_px": self.boundary_displacement_px,
            "flow_inconsistency_px": self.flow_inconsistency_px,
            "flicker_pixels": self.flicker_pixels,
            "flicker_ratio": self.flicker_ratio,
        }


SLOW_THRESHOLDS: Final = DriftThresholds(
    boundary_displacement_px=2.50,
    flow_inconsistency_px=0.22,
    flicker_pixels=12,
    flicker_ratio=0.150,
    name="slow",
)

FAST_THRESHOLDS: Final = DriftThresholds(
    boundary_displacement_px=3.50,
    flow_inconsistency_px=0.30,
    flicker_pixels=15,
    flicker_ratio=0.150,
    name="fast",
)


def thresholds_for(growth: str) -> DriftThresholds:
    if growth == "fast":
        return FAST_THRESHOLDS
    return SLOW_THRESHOLDS


def tokenize(text: str) -> list[str]:
    return [m.group(0) for m in _TOKEN_RE.finditer(text)]


def detect_action(text: str) -> tuple[str, str]:
    """Return (canonical action, matched literal)."""

    lower = text.lower()
    best: tuple[int, str, str] | None = None
    for action, words in ACTION_KEYWORDS.items():
        for word in words:
            idx = lower.find(word.lower())
            if idx >= 0:
                candidate = (idx, action, word)
                if best is None or idx < best[0] or (
                    idx == best[0] and len(word) > len(best[2])
                ):
                    best = candidate
    if best is None:
        return "highlight", ""
    return best[1], best[2]


def extract_keywords(text: str) -> list[str]:
    """Extract appearance-condition keywords, preserving occurrence order."""

    lower = text.lower()
    found: list[tuple[int, str]] = []
    for keyword in CONDITION_KEYWORDS:
        idx = lower.find(keyword.lower())
        if idx >= 0:
            found.append((idx, keyword.lower()))
    action_words = {
        w.lower() for words in ACTION_KEYWORDS.values() for w in words
    }
    for token in tokenize(text):
        low = token.lower()
        if low not in action_words and low not in {k for _, k in found}:
            if low not in ("frame", "timestamp", "action", "condition"):
                found.append((lower.find(low), low))
    found.sort(key=lambda item: (item[0], item[1]))
    out: list[str] = []
    for _, word in found:
        if word not in out:
            out.append(word)
    return out


@dataclass(frozen=True)
class Preset:
    name: str
    frames: int
    width: int
    height: int
    interval: float
    growth: str
    radius_start: float
    radius_end: float
    start_center: tuple[float, float]
    end_center: tuple[float, float]
    anomaly_frames: tuple[int, ...]
    anomaly_radius_bump: float
    anomaly_light_bump: float
    action: str
    conditions: str
    occluder: bool
    drop_masks: tuple[int, ...] = ()
    duplicate_timestamps: tuple[int, ...] = ()


PRESETS: Final = {
    "slow": Preset(
        name="slow",
        frames=26,
        width=224,
        height=160,
        interval=2.0,
        growth="slow",
        radius_start=10.0,
        radius_end=13.2,
        start_center=(112.0, 82.0),
        end_center=(124.0, 76.0),
        anomaly_frames=(9, 18),
        anomaly_radius_bump=2.6,
        anomaly_light_bump=0.42,
        action="highlight",
        conditions="果实 成熟 红色 光泽 均匀 高光",
        occluder=True,
    ),
    "fast": Preset(
        name="fast",
        frames=22,
        width=224,
        height=160,
        interval=1.0,
        growth="fast",
        radius_start=9.0,
        radius_end=22.5,
        start_center=(108.0, 84.0),
        end_center=(134.0, 72.0),
        anomaly_frames=(7, 15),
        anomaly_radius_bump=4.2,
        anomaly_light_bump=0.52,
        action="deocclude",
        conditions="果实 成熟 红色 均匀 去遮挡 明亮",
        occluder=True,
    ),
    "alignment_broken": Preset(
        name="alignment_broken",
        frames=14,
        width=224,
        height=160,
        interval=1.5,
        growth="slow",
        radius_start=10.0,
        radius_end=12.2,
        start_center=(110.0, 82.0),
        end_center=(118.0, 78.0),
        anomaly_frames=(),
        anomaly_radius_bump=0.0,
        anomaly_light_bump=0.0,
        action="recolor",
        conditions="果实 成熟 橙色 鲜明 果萼",
        occluder=True,
        drop_masks=(4,),
        duplicate_timestamps=(6,),
    ),
}


def preset_for(name: str) -> Preset:
    try:
        return PRESETS[name]
    except KeyError as exc:
        raise ValueError(
            f"unknown preset {name!r}; choose from {', '.join(sorted(PRESETS))}"
        ) from exc
