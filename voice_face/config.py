"""Configuration for the offline generator."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .errors import BusinessError, E_CONFIG


@dataclass(frozen=True)
class GenerationConfig:
    seed: int = 20240117
    steps: int = 12
    frame_size: int = 1024
    hop_samples: int = 256
    f0_min: float = 60.0
    f0_max: float = 500.0
    voiced_threshold: float = 0.30
    silence_threshold: float = 0.0025
    high_energy_threshold: float = 0.65
    high_peak_threshold: float = 0.985
    smooth_window: int = 5
    smooth_alpha: float = 0.45
    smooth_strength_threshold: float = 0.35
    noise_scale: float = 0.035
    low_score_threshold: float = 0.60

    def validate(self) -> None:
        if not isinstance(self.seed, int) or isinstance(self.seed, bool):
            raise BusinessError(E_CONFIG, "seed 必须为整数")
        if not 0 <= self.seed < 2**64:
            raise BusinessError(E_CONFIG, "seed 必须位于 [0, 2^64)")
        if not isinstance(self.steps, int) or self.steps <= 0:
            raise BusinessError(E_CONFIG, "steps 必须为正整数")
        if not isinstance(self.frame_size, int) or self.frame_size <= 0:
            raise BusinessError(E_CONFIG, "frame_size 必须为正整数")
        if not isinstance(self.hop_samples, int) or self.hop_samples <= 0:
            raise BusinessError(E_CONFIG, "hop_samples 必须为正整数")
        if not isinstance(self.smooth_window, int) or self.smooth_window <= 0:
            raise BusinessError(E_CONFIG, "smooth_window 必须为正整数")
        if self.smooth_window % 2 == 0:
            raise BusinessError(E_CONFIG, "smooth_window 必须为奇数")
        if not self.f0_min < self.f0_max:
            raise BusinessError(E_CONFIG, "f0_min 必须小于 f0_max")
        if not 0 <= self.smooth_alpha <= 1:
            raise BusinessError(E_CONFIG, "smooth_alpha 必须位于 [0, 1]")
        if not 0 <= self.smooth_strength_threshold <= 1:
            raise BusinessError(
                E_CONFIG, "smooth_strength_threshold 必须位于 [0, 1]"
            )
        if self.noise_scale < 0:
            raise BusinessError(E_CONFIG, "noise_scale 不能为负数")
        if not 0 <= self.low_score_threshold <= 1:
            raise BusinessError(E_CONFIG, "low_score_threshold 必须位于 [0, 1]")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "GenerationConfig":
        allowed = set(cls.__dataclass_fields__)
        unknown = set(value) - allowed
        if unknown:
            raise BusinessError(
                E_CONFIG, f"未知配置项: {', '.join(sorted(unknown))}"
            )
        config = cls(**value)
        config.validate()
        return config

    def snapshot_dict(self) -> dict[str, Any]:
        """Everything that can affect generated numeric output."""

        return {
            "seed": self.seed,
            "steps": self.steps,
            "analysis": {
                "frame_size": self.frame_size,
                "hop_samples": self.hop_samples,
                "f0_min": self.f0_min,
                "f0_max": self.f0_max,
                "voiced_threshold": self.voiced_threshold,
                "silence_threshold": self.silence_threshold,
                "high_energy_threshold": self.high_energy_threshold,
                "high_peak_threshold": self.high_peak_threshold,
            },
            "generation": {"noise_scale": self.noise_scale},
            "smoothing": {
                "window": self.smooth_window,
                "alpha": self.smooth_alpha,
                "strength_threshold": self.smooth_strength_threshold,
            },
            "verification": {"low_score_threshold": self.low_score_threshold},
        }
