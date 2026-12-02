"""Pipeline configuration: adaptive sampling policy and acceptance tolerances."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from . import (
    DEFAULT_EXPOSURE,
    DEFAULT_MAX_SAMPLES,
    DEFAULT_STEP_PX,
    EXPOSURE_MAX_S,
    EXPOSURE_MIN_S,
    MAX_SAMPLES_MAX,
    MAX_SAMPLES_MIN,
    MV_LEN_TOL_ABS_PX,
    MV_LEN_TOL_REL,
    BLUR_FAST_MAE_TOL_255,
    DRIFT_PIXEL_TOL_255,
    FAST_PATH_PX,
    STEP_PX_MAX,
    STEP_PX_MIN,
)
from .errors import ConfigError, ExposureRangeError


@dataclass(frozen=True)
class RunConfig:
    """Sampling/blur policy for one run.

    ``exposure`` is the effective shutter duration in seconds.  The generator
    records the exposure used for the analytic truth; a run may override it to
    exercise parameter-change recomputation.
    """

    exposure: float = DEFAULT_EXPOSURE
    max_samples: int = DEFAULT_MAX_SAMPLES
    step_px: float = DEFAULT_STEP_PX
    fast_path_px: float = FAST_PATH_PX
    mv_len_tol_abs_px: float = MV_LEN_TOL_ABS_PX
    mv_len_tol_rel: float = MV_LEN_TOL_REL
    blur_fast_mae_tol_255: float = BLUR_FAST_MAE_TOL_255
    drift_pixel_tol_255: float = DRIFT_PIXEL_TOL_255

    def validate(self, frame_dt: float | None = None) -> "RunConfig":
        exp = float(self.exposure)
        if not (EXPOSURE_MIN_S <= exp <= EXPOSURE_MAX_S) or exp != exp:
            raise ExposureRangeError(
                f"exposure duration {self.exposure!r} is out of range "
                f"[{EXPOSURE_MIN_S}, {EXPOSURE_MAX_S}] seconds",
                details={
                    "field": "exposure",
                    "value": self.exposure,
                    "min_s": EXPOSURE_MIN_S,
                    "max_s": EXPOSURE_MAX_S,
                },
            )
        if frame_dt is not None and exp > float(frame_dt) + 1e-12:
            raise ExposureRangeError(
                f"exposure {exp:.4f}s exceeds frame interval {frame_dt:.4f}s; "
                "centered exposures must fit inside one frame period",
                details={
                    "field": "exposure",
                    "value": exp,
                    "frame_dt_s": float(frame_dt),
                },
            )
        if isinstance(self.max_samples, bool) or not isinstance(
                self.max_samples, (int, np.integer)):
            raise ConfigError("max_samples must be an integer",
                              details={"field": "max_samples", "value": self.max_samples})
        if not (MAX_SAMPLES_MIN <= int(self.max_samples) <= MAX_SAMPLES_MAX):
            raise ConfigError(
                f"max_samples {self.max_samples} out of range "
                f"[{MAX_SAMPLES_MIN}, {MAX_SAMPLES_MAX}]",
                details={"field": "max_samples", "value": self.max_samples,
                         "min": MAX_SAMPLES_MIN, "max": MAX_SAMPLES_MAX},
            )
        if not (STEP_PX_MIN <= float(self.step_px) <= STEP_PX_MAX):
            raise ConfigError(
                f"step_px {self.step_px} out of range [{STEP_PX_MIN}, {STEP_PX_MAX}]",
                details={"field": "step_px", "value": self.step_px},
            )
        for name in ("fast_path_px", "mv_len_tol_abs_px", "mv_len_tol_rel",
                     "blur_fast_mae_tol_255", "drift_pixel_tol_255"):
            value = float(getattr(self, name))
            if not np.isfinite(value) or value <= 0:
                raise ConfigError(f"config field {name} must be a positive finite number",
                                  details={"field": name, "value": getattr(self, name)})
        return self

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunConfig":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in (data or {}).items() if k in known})

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def config_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:16]

