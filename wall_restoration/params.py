from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .errors import ParameterError


ALGORITHM_VERSION = "wall-restoration-lab-v1"


@dataclass(frozen=True)
class TargetGamut:
    l_min: float = 18.0
    l_max: float = 91.0
    chroma_max: float = 42.0

    def validate(self) -> None:
        if self.l_min < 0.0 or self.l_max > 100.0 or self.l_min >= self.l_max:
            raise ParameterError(
                "Target gamut lightness bounds must satisfy 0 <= l_min < l_max <= 100.",
                parameter="target_gamut",
            )
        if self.chroma_max <= 0.0:
            raise ParameterError(
                "Target gamut chroma_max must be positive.",
                parameter="target_gamut",
            )

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


@dataclass(frozen=True)
class MappingParams:
    opacity: float = 0.62
    emphasis: float = 1.45
    levels: int = 7
    hue_shift_limit_deg: float = 0.5
    window: int = 5
    low_contrast_threshold: float = 8.0
    target_gamut: TargetGamut = field(default_factory=TargetGamut)

    def validate(self) -> None:
        if not 0.0 <= self.opacity <= 1.0:
            raise ParameterError(
                "Opacity must be in [0, 1].",
                parameter="opacity",
            )
        if not 0.5 <= self.emphasis <= 3.0:
            raise ParameterError(
                "Damage emphasis must be in [0.5, 3.0].",
                parameter="emphasis",
            )
        if isinstance(self.levels, bool) or not isinstance(self.levels, int) or self.levels <= 0:
            raise ParameterError(
                "Quantization levels must be a positive integer; zero is invalid.",
                parameter="levels",
            )
        if self.levels > 32:
            raise ParameterError(
                "Quantization levels must not exceed 32.",
                parameter="levels",
            )
        if self.hue_shift_limit_deg < 0.0 or self.hue_shift_limit_deg > 30.0:
            raise ParameterError(
                "Hue-shift limit must be in [0, 30] degrees.",
                parameter="hue_shift_limit_deg",
            )
        if self.window < 3 or self.window % 2 == 0:
            raise ParameterError(
                "Contrast window must be an odd integer >= 3.",
                parameter="window",
            )
        if self.low_contrast_threshold < 0.0 or self.low_contrast_threshold > 100.0:
            raise ParameterError(
                "Low-contrast threshold must be in [0, 100] CIELAB L units.",
                parameter="low_contrast_threshold",
            )
        self.target_gamut.validate()

    def to_dict(self) -> dict[str, Any]:
        return {
            "opacity": self.opacity,
            "emphasis": self.emphasis,
            "levels": self.levels,
            "hue_shift_limit_deg": self.hue_shift_limit_deg,
            "window": self.window,
            "low_contrast_threshold": self.low_contrast_threshold,
            "target_gamut": self.target_gamut.to_dict(),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MappingParams":
        gamut_payload = payload.get("target_gamut", {})
        gamut = TargetGamut(
            l_min=float(gamut_payload.get("l_min", 18.0)),
            l_max=float(gamut_payload.get("l_max", 91.0)),
            chroma_max=float(gamut_payload.get("chroma_max", 42.0)),
        )
        params = cls(
            opacity=float(payload.get("opacity", 0.62)),
            emphasis=float(payload.get("emphasis", 1.45)),
            levels=int(payload.get("levels", 7)),
            hue_shift_limit_deg=float(payload.get("hue_shift_limit_deg", 0.5)),
            window=int(payload.get("window", 5)),
            low_contrast_threshold=float(payload.get("low_contrast_threshold", 8.0)),
            target_gamut=gamut,
        )
        params.validate()
        return params

    def version_payload(self, seed: int, height: int, width: int) -> dict[str, Any]:
        return {
            "algorithm_version": ALGORITHM_VERSION,
            "seed": int(seed),
            "height": int(height),
            "width": int(width),
            "parameters": self.to_dict(),
        }
