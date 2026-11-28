"""Shared configuration and validation for the product video pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


PIPELINE_VERSION = "1.0.0"
DEFAULT_SEED = 20261129
DEFAULT_FRAME_COUNT = 20
DEFAULT_WIDTH = 256
DEFAULT_HEIGHT = 180
DEFAULT_FPS = 24.0

MODE_WINDOWS = {
    "weak": 3,
    "balanced": 5,
    "strong": 9,
}

QUALITY_LIMITS = {
    "line_straightness_px": 0.85,
    "label_sharpness_ratio": 0.68,
    "critical_visibility_ratio": 1.0,
}

DELIVERY_LIMITS = {
    "min_crop_ratio": 0.82,
    "max_fill_ratio": 0.16,
}

MIN_FRAME_SIZE = 64
MAX_FRAME_SIZE = 4096
MIN_FRAME_COUNT = 3
MAX_FRAME_COUNT = 600


@dataclass(frozen=True)
class FrameConfig:
    """Parameters that can be changed independently for a frame interval."""

    smoothing_mode: str = "balanced"
    target_width: int = DEFAULT_WIDTH
    target_height: int = DEFAULT_HEIGHT
    min_crop_ratio: float = DELIVERY_LIMITS["min_crop_ratio"]
    max_fill_ratio: float = DELIVERY_LIMITS["max_fill_ratio"]

    @property
    def smoothing_window(self) -> int:
        return MODE_WINDOWS[self.smoothing_mode]

    def to_dict(self) -> dict[str, Any]:
        return {
            "smoothing_mode": self.smoothing_mode,
            "target_width": self.target_width,
            "target_height": self.target_height,
            "min_crop_ratio": self.min_crop_ratio,
            "max_fill_ratio": self.max_fill_ratio,
            "smoothing_window": self.smoothing_window,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "FrameConfig":
        value = value or {}
        return cls(
            smoothing_mode=str(value.get("smoothing_mode", "balanced")),
            target_width=int(value.get("target_width", DEFAULT_WIDTH)),
            target_height=int(value.get("target_height", DEFAULT_HEIGHT)),
            min_crop_ratio=float(
                value.get("min_crop_ratio", DELIVERY_LIMITS["min_crop_ratio"])
            ),
            max_fill_ratio=float(
                value.get("max_fill_ratio", DELIVERY_LIMITS["max_fill_ratio"])
            ),
        )


def default_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_paths(root: Path | None = None) -> dict[str, Path]:
    base = Path(root) if root else default_root()
    data = base / "data"
    return {
        "root": base,
        "data": data,
        "fixtures": data / "fixtures",
        "distorted": data / "fixtures" / "distorted",
        "ideal": data / "fixtures" / "ideal",
        "metadata": data / "fixtures" / "metadata.json",
        "database": data / "pipeline.sqlite3",
        "runs": data / "runs",
    }


def validate_frame_config(raw: dict[str, Any], current: FrameConfig | None = None) -> FrameConfig:
    """Validate an adjustment without mutating any stored configuration."""

    merged = (current or FrameConfig()).to_dict()
    merged.pop("smoothing_window", None)
    unknown = sorted(set(raw) - set(merged))
    if unknown:
        raise ValueError(
            "INVALID_PARAMETER: unknown configuration parameter(s): "
            + ", ".join(unknown)
        )
    merged.update({k: v for k, v in raw.items() if k in merged})

    mode = merged.get("smoothing_mode")
    if mode not in MODE_WINDOWS:
        raise ValueError(
            f"INVALID_PARAMETER: smoothing_mode must be one of {sorted(MODE_WINDOWS)}"
        )
    for key in ("target_width", "target_height"):
        try:
            number = int(merged[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"INVALID_PARAMETER: {key} must be an integer") from exc
        if not MIN_FRAME_SIZE <= number <= MAX_FRAME_SIZE:
            raise ValueError(
                f"INVALID_PARAMETER: {key} must be in "
                f"[{MIN_FRAME_SIZE}, {MAX_FRAME_SIZE}]"
            )
        merged[key] = number
    for key in ("min_crop_ratio", "max_fill_ratio"):
        try:
            number = float(merged[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"INVALID_PARAMETER: {key} must be numeric") from exc
        if not 0.05 <= number <= 0.99:
            raise ValueError(f"INVALID_PARAMETER: {key} must be in [0.05, 0.99]")
        merged[key] = number
    if merged["min_crop_ratio"] + merged["max_fill_ratio"] < 0.6:
        raise ValueError(
            "INVALID_PARAMETER: min_crop_ratio and max_fill_ratio leave no delivery strategy"
        )
    return FrameConfig(
        smoothing_mode=str(mode),
        target_width=merged["target_width"],
        target_height=merged["target_height"],
        min_crop_ratio=merged["min_crop_ratio"],
        max_fill_ratio=merged["max_fill_ratio"],
    )


def validate_frame_range(start: int, end: int, frame_count: int) -> tuple[int, int]:
    try:
        start_i, end_i = int(start), int(end)
    except (TypeError, ValueError) as exc:
        raise ValueError("INVALID_PARAMETER: start_frame and end_frame must be integers") from exc
    if start_i < 0 or end_i < 0:
        raise ValueError("RANGE_OUT_OF_BOUNDS: frame indexes must be non-negative")
    if start_i > end_i:
        raise ValueError("INVALID_PARAMETER: start_frame must not exceed end_frame")
    if end_i >= frame_count:
        raise ValueError(
            f"RANGE_OUT_OF_BOUNDS: valid frame range is 0..{frame_count - 1}"
        )
    return start_i, end_i
