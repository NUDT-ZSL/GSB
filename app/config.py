"""Filesystem layout and tunable parameters for the workbench."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .errors import E_PARAM_INVALID, BusinessError

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DATASETS_DIR = DATA_DIR / "datasets"
RECORDS_DIR = DATA_DIR / "records"
OUTPUTS_DIR = DATA_DIR / "outputs"
INDEX_DIR = DATA_DIR / "index"
INDEX_PATH = INDEX_DIR / "completion_index.json"

DEFAULT_SEED = 20261204
DEFAULT_FPS = 10.0


def ensure_dirs() -> None:
    """Create all runtime directories (idempotent)."""
    for path in (DATA_DIR, DATASETS_DIR, RECORDS_DIR, OUTPUTS_DIR, INDEX_DIR):
        path.mkdir(parents=True, exist_ok=True)


@dataclass
class CompletionParams:
    """All tunable parameters for detection, fusion, completion and scoring."""

    seed: int = DEFAULT_SEED
    fps: float = DEFAULT_FPS
    ref_before: int = 2
    ref_after: int = 2
    short_gap_max: int = 4
    short_step: float = 1.0
    long_step: float | None = 2.0
    angle_tol_deg: float = 20.0
    texture_diff_threshold: float = 0.30
    w_appearance: float = 0.6
    w_motion: float = 0.4
    flow_levels: int = 3
    flow_window: int = 11
    fg_color_dist: float = 38.0
    sharp_low_ratio: float = 0.08
    frame_diff_threshold: float = 8.0

    def validate(self) -> "CompletionParams":
        if not isinstance(self.seed, int) or isinstance(self.seed, bool):
            raise BusinessError(E_PARAM_INVALID, "seed 必须是整数", details={"field": "seed"})
        if self.seed < 0:
            raise BusinessError(E_PARAM_INVALID, "seed 必须为非负整数", details={"field": "seed"})
        if not (1.0 <= float(self.fps) <= 240.0):
            raise BusinessError(E_PARAM_INVALID, "fps 必须位于 [1, 240]", details={"field": "fps"})
        for field in ("ref_before", "ref_after", "short_gap_max", "flow_levels", "flow_window"):
            value = getattr(self, field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise BusinessError(
                    E_PARAM_INVALID,
                    f"参数 {field} 必须是正整数",
                    details={"field": field, "value": value},
                )
        if self.flow_window % 2 == 0:
            raise BusinessError(
                E_PARAM_INVALID, "flow_window 必须是奇数", details={"field": "flow_window"}
            )
        for field in ("short_step",):
            value = getattr(self, field)
            if value is None or float(value) <= 0:
                raise BusinessError(
                    E_PARAM_INVALID,
                    f"参数 {field} 必须为正数",
                    details={"field": field, "value": value},
                )
        if self.long_step is not None and float(self.long_step) <= 0:
            raise BusinessError(
                E_PARAM_INVALID,
                "long_step 必须为正数或 null（长缺帧分支将拒绝）",
                details={"field": "long_step", "value": self.long_step},
            )
        if not (0.0 < float(self.angle_tol_deg) < 90.0):
            raise BusinessError(
                E_PARAM_INVALID,
                "angle_tol_deg 必须位于 (0, 90)",
                details={"field": "angle_tol_deg"},
            )
        if not (0.0 < float(self.texture_diff_threshold) <= 2.0):
            raise BusinessError(
                E_PARAM_INVALID,
                "texture_diff_threshold 必须位于 (0, 2]",
                details={"field": "texture_diff_threshold"},
            )
        if self.w_appearance < 0 or self.w_motion < 0:
            raise BusinessError(
                E_PARAM_INVALID,
                "外观与运动权重不能为负",
                details={"w_appearance": self.w_appearance, "w_motion": self.w_motion},
            )
        if self.w_appearance + self.w_motion <= 0:
            raise BusinessError(
                E_PARAM_INVALID,
                "外观与运动权重之和必须为正",
                details={"w_appearance": self.w_appearance, "w_motion": self.w_motion},
            )
        if self.fg_color_dist <= 0 or self.sharp_low_ratio <= 0:
            raise BusinessError(
                E_PARAM_INVALID,
                "前景阈值与清晰度比例必须为正",
                details={"fg_color_dist": self.fg_color_dist, "sharp_low_ratio": self.sharp_low_ratio},
            )
        return self

    def snapshot(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "CompletionParams":
        if not data:
            return cls().validate()
        known = {field for field in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = set(data) - known
        if unknown:
            raise BusinessError(
                E_PARAM_INVALID,
                f"未知参数: {sorted(unknown)}",
                details={"unknown": sorted(unknown)},
            )
        try:
            return cls(**data).validate()
        except TypeError as exc:  # pragma: no cover - defensive
            raise BusinessError(E_PARAM_INVALID, f"参数构造失败: {exc}") from exc
