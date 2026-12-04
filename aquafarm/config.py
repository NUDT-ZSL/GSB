"""Configuration loading and validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .io_utils import read_json
from .timeutil import parse_timestamp


PIPELINE_CONFIG_NAME = "pipeline_config.json"
TIDE_CONFIG_NAMES = ("tide_thresholds.json", "tide_config.json")


@dataclass(frozen=True)
class PipelineConfig:
    raw: dict[str, Any]
    window_origin: int
    window_width_seconds: int
    window_step_seconds: int
    late_water_span_seconds: int
    gap_threshold_seconds: int
    anomaly_ratio_threshold: float
    report_frequency_interval_seconds: int
    seed: int

    @classmethod
    def load(cls, path: Path) -> "PipelineConfig":
        data = read_json(path)
        required = {
            "window_origin",
            "window_width_seconds",
            "window_step_seconds",
            "late_water_span_seconds",
            "gap_threshold_seconds",
            "anomaly_ratio_threshold",
            "report_frequency_interval_seconds",
        }
        missing = sorted(required - data.keys())
        if missing:
            raise ValueError(f"pipeline config missing keys: {', '.join(missing)}")

        width = int(data["window_width_seconds"])
        step = int(data["window_step_seconds"])
        late_span = int(data["late_water_span_seconds"])
        gap_threshold = int(data["gap_threshold_seconds"])
        frequency = int(data["report_frequency_interval_seconds"])
        ratio = float(data["anomaly_ratio_threshold"])
        if width <= 0 or step <= 0:
            raise ValueError("window width and step must be positive")
        if width < step:
            raise ValueError("window width must be greater than or equal to step")
        if late_span < 0 or gap_threshold < 0 or frequency <= 0:
            raise ValueError("late span, gap threshold and frequency must be valid")
        if not 0.0 <= ratio <= 1.0:
            raise ValueError("anomaly_ratio_threshold must be in [0, 1]")

        return cls(
            raw=data,
            window_origin=parse_timestamp(data["window_origin"]),
            window_width_seconds=width,
            window_step_seconds=step,
            late_water_span_seconds=late_span,
            gap_threshold_seconds=gap_threshold,
            anomaly_ratio_threshold=ratio,
            report_frequency_interval_seconds=frequency,
            seed=int(data.get("seed", 0)),
        )


@dataclass(frozen=True)
class TideConfig:
    raw: dict[str, Any]
    deviation_threshold: float
    site_baselines: dict[str, float]

    @classmethod
    def load(cls, input_dir: Path) -> "TideConfig":
        path = next((input_dir / name for name in TIDE_CONFIG_NAMES if (input_dir / name).exists()), None)
        if path is None:
            raise FileNotFoundError(
                f"missing tide threshold config; looked for {', '.join(TIDE_CONFIG_NAMES)} in {input_dir}"
            )
        data = read_json(path)
        if "tide_deviation_threshold" not in data:
            raise ValueError("tide config missing tide_deviation_threshold")
        baselines = data.get("site_baseline") or data.get("site_baselines") or {}
        if not isinstance(baselines, dict) or not baselines:
            raise ValueError("tide config requires a non-empty site_baseline object")
        return cls(
            raw=data,
            deviation_threshold=float(data["tide_deviation_threshold"]),
            site_baselines={str(site): float(value) for site, value in baselines.items()},
        )
