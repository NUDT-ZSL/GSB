"""Shared constants and configuration records."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


MASTER_SEED = 20261210
FEATURE_NAMES = (
    "sample_mean",
    "sample_valid_count",
    "sample_sum_clamped",
    "sample_peak",
    "local_sum_clamped",
    "local_peak",
    "valid_percent",
    "position_cluster",
    "reflection_cluster",
    "candidate_rank",
)
FEATURE_DIM = len(FEATURE_NAMES)

SCORE_ABS_TOL = 1e-4
BATCH_REL_TOL = 1e-3
MAX_TIME_RATIO = 2.5
RELAXED_TIME_RATIO = 3.0
MAX_PEAK_RSS_BYTES = 768 * 1024 * 1024


@dataclass(frozen=True)
class CorpusSpec:
    """Deterministic corpus/specification used by the generator."""

    name: str
    seed: int = MASTER_SEED
    n_batches: int = 12
    min_batch_size: int = 8
    max_batch_size: int = 28
    fixed_batch_size: int | None = None
    min_valid_length: int = 9
    max_valid_length: int = 52
    fixed_valid_length: int | None = None
    short_ratio: float = 0.20
    short_max_length: int = 4
    all_short_max_length: int | None = None
    pad_width: int = 64
    candidate_min: int = 1
    candidate_max: int = 4
    forced_empty_batches: tuple[int, ...] = ()
    forced_singleton_batches: tuple[int, ...] = ()
    duplicate_ratio: float = 0.18

    def validate(self) -> None:
        if self.n_batches <= 0:
            raise ValueError("n_batches must be positive")
        if self.fixed_batch_size is not None and self.fixed_batch_size < 0:
            raise ValueError("fixed_batch_size must be non-negative")
        if self.min_batch_size < 0 or self.max_batch_size < self.min_batch_size:
            raise ValueError("invalid batch-size interval")
        if self.min_valid_length <= 0 or self.max_valid_length < self.min_valid_length:
            raise ValueError("invalid valid-length interval")
        if self.fixed_valid_length is not None and self.fixed_valid_length <= 0:
            raise ValueError("fixed_valid_length must be positive")
        if not 0.0 <= self.short_ratio <= 1.0:
            raise ValueError("short_ratio must be in [0, 1]")
        if self.all_short_max_length is not None and self.all_short_max_length <= 0:
            raise ValueError("all_short_max_length must be positive")
        if self.pad_width <= 0:
            raise ValueError("pad_width must be positive")
        if self.candidate_min <= 0 or self.candidate_max < self.candidate_min:
            raise ValueError("invalid candidate-count interval")
        if not 0.0 <= self.duplicate_ratio <= 1.0:
            raise ValueError("duplicate_ratio must be in [0, 1]")


@dataclass(frozen=True)
class RunConfig:
    """One microbatch/window/delivery processing configuration."""

    name: str
    microbatch_size: int
    window_microbatches: int
    delivery_seed: int = MASTER_SEED
    amp_enabled: bool = True
    cache_enabled: bool = True
    reduce_dtype: str = "float16"

    def validate(self) -> None:
        if self.microbatch_size <= 0:
            raise ValueError("microbatch_size must be positive")
        if self.window_microbatches <= 0:
            raise ValueError("window_microbatches must be positive")
        if self.reduce_dtype not in {"float16", "bfloat16"}:
            raise ValueError("reduce_dtype must be float16 or bfloat16")


@dataclass(frozen=True)
class ReferenceSample:
    sample_id: str
    batch_id: str
    candidate_intensities: dict[str, float]
    total_intensity: float
    valid_intensity_position_count: int


@dataclass(frozen=True)
class BatchTruth:
    batch_id: str
    sample_count: int
    valid_intensity_position_count: int
    candidate_position_count: int
    candidate_reflection_totals: dict[str, float]
    total_candidate_intensity: float


@dataclass
class ResourceRecord:
    elapsed_seconds: float
    peak_rss_bytes: int
    used_swap_bytes: int = 0


@dataclass
class RunEvidence:
    run_dir: Path
    summary: dict[str, Any]
    resource: ResourceRecord
    extra: dict[str, Any] = field(default_factory=dict)


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_data_dir() -> Path:
    return repo_root() / "data"


def default_reports_dir() -> Path:
    return repo_root() / "reports"
