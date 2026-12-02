"""Pipeline parameter objects, JSON loading and content-addressed version hashes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from . import PARAM_SCHEMA, FIXED_SEED


@dataclass
class LevelBFConfig:
    """Bilateral filter parameters for one detail level (k=0 is finest)."""

    sigma_spatial: float
    sigma_range: float
    radius: int | None = None

    def effective_radius(self) -> int:
        if self.radius is not None:
            return int(self.radius)
        return max(1, int(round(2.0 * self.sigma_spatial)))


@dataclass
class PyramidConfig:
    levels: int = 4
    scale_factor: int = 2
    blur_sigma: float = 1.0
    boundary: str = "edge"
    downsample_method: str = "gaussian_decimate"
    upsample_method: str = "bilinear_interpolate"

    def validate(self) -> None:
        if self.levels < 1:
            raise ValueError("pyramid.levels must be >= 1")
        if self.scale_factor < 2:
            raise ValueError("pyramid.scale_factor must be an integer >= 2")
        if self.blur_sigma <= 0:
            raise ValueError("pyramid.blur_sigma must be > 0")
        if self.boundary not in ("edge", "reflect"):
            raise ValueError("pyramid.boundary must be 'edge' or 'reflect'")


@dataclass
class GainConfig:
    enabled: bool = True
    window: int = 5
    tau: float = 1.0
    ref_percentile: float = 90.0
    nominal: float = 1.0
    flat_weight: float = 0.30
    edge_weight: float = 1.80
    clip_low: float = 0.35
    clip_high: float = 2.10

    def validate(self) -> None:
        if self.window < 3 or self.window % 2 == 0:
            raise ValueError("gain.window must be an odd integer >= 3")
        if not (0.0 < self.clip_low <= self.clip_high):
            raise ValueError("gain clip bounds must satisfy 0 < clip_low <= clip_high")
        if self.tau <= 0:
            raise ValueError("gain.tau must be > 0")


@dataclass
class MetricConfig:
    edge_dilate: int = 2
    flat_window: int = 7
    flat_std_max: float = 6.0
    edge_retention_min: float = 0.85
    flat_amp_max: float = 2.0
    sobel_eps: float = 1e-8


@dataclass
class PipelineConfig:
    seed: int = FIXED_SEED
    width: int = 320
    height: int = 240
    pyramid: PyramidConfig = field(default_factory=PyramidConfig)
    bilateral: list[LevelBFConfig] = field(default_factory=list)
    gain: GainConfig = field(default_factory=GainConfig)
    metrics: MetricConfig = field(default_factory=MetricConfig)
    tag: str = "run"

    def validate(self) -> None:
        self.pyramid.validate()
        self.gain.validate()
        n = self.pyramid.levels
        if len(self.bilateral) != n:
            raise ValueError(
                f"bilateral list length ({len(self.bilateral)}) must equal "
                f"pyramid.levels ({n}); provide one entry per detail level"
            )
        for k, bf in enumerate(self.bilateral):
            if bf.sigma_spatial <= 0 or bf.sigma_range <= 0:
                raise ValueError(f"bilateral[{k}] sigmas must be > 0")

    def bf(self, level: int) -> LevelBFConfig:
        return self.bilateral[level]

    def canonical_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(asdict(self), sort_keys=True, ensure_ascii=False))

    def parameter_dict(self) -> dict[str, Any]:
        """Processing parameters only; the run tag is a label, not a version input."""
        data = self.canonical_dict()
        data.pop("tag", None)
        return data

    def canonical_json(self) -> str:
        return json.dumps(self.canonical_dict(), sort_keys=True, ensure_ascii=False, indent=2)

    def param_version(self) -> str:
        blob = PARAM_SCHEMA + "\n" + json.dumps(
            self.parameter_dict(), sort_keys=True, ensure_ascii=False
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def layer_param_hash(self, stage: str, level: int, dataset_sha: str) -> str:
        """Content hash of exactly the parameters that determine one layer artifact.

        The pyramid chain is prefix-stable: ``A_k``/``D_k`` depend only on the
        operator parameters and on ``k`` steps, not on the total number of
        levels. This lets unchanged levels be reused when ``levels`` grows.
        stage is one of: approx, detail, filtered_detail, enhanced_detail, gain.
        """
        p = self.pyramid
        payload: dict[str, Any] = {
            "schema": PARAM_SCHEMA,
            "dataset_sha256": dataset_sha,
            "stage": stage,
            "level": level,
            "pyramid": {
                "scale_factor": p.scale_factor,
                "blur_sigma": p.blur_sigma,
                "boundary": p.boundary,
                "downsample_method": p.downsample_method,
                "upsample_method": p.upsample_method,
                "width": self.width,
                "height": self.height,
                "chain_steps": level,
            },
        }
        if stage in ("filtered_detail", "enhanced_detail", "gain"):
            bf = self.bf(level)
            payload["bilateral"] = {
                "sigma_spatial": bf.sigma_spatial,
                "sigma_range": bf.sigma_range,
                "radius": bf.effective_radius(),
            }
        if stage in ("enhanced_detail", "gain"):
            payload["gain"] = asdict(self.gain)
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()[:16]


def _build_dataclass(cls: type, raw: dict[str, Any]) -> Any:
    fields = {f.name for f in cls.__dataclass_fields__.values()}
    return cls(**{k: v for k, v in raw.items() if k in fields})


def config_from_dict(raw: dict[str, Any]) -> PipelineConfig:
    raw = dict(raw)
    pyramid = _build_dataclass(PyramidConfig, raw.get("pyramid", {}))
    gain = _build_dataclass(GainConfig, raw.get("gain", {}))
    metrics = _build_dataclass(MetricConfig, raw.get("metrics", {}))
    bilateral = [_build_dataclass(LevelBFConfig, item) for item in raw.get("bilateral", [])]
    cfg = PipelineConfig(
        seed=int(raw.get("seed", FIXED_SEED)),
        width=int(raw.get("width", 320)),
        height=int(raw.get("height", 240)),
        pyramid=pyramid,
        bilateral=bilateral,
        gain=gain,
        metrics=metrics,
        tag=str(raw.get("tag", "run")),
    )
    cfg.validate()
    return cfg


def load_config(path: str) -> PipelineConfig:
    with open(path, "r", encoding="utf-8") as handle:
        return config_from_dict(json.load(handle))


def dump_config(cfg: PipelineConfig, path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(cfg.canonical_json())
        handle.write("\n")
