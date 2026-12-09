from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = PROJECT_ROOT / "data" / "generated"
REPORTS_ROOT = PROJECT_ROOT / "reports"
ACCEPTANCE_ROOT = REPORTS_ROOT / "acceptance"
RUNS_ROOT = REPORTS_ROOT / "runs"

SEED = 20261210
WORKER_COUNT = 2

GRADIENT_MAX_ABS_LIMIT = 1.0e-5
OUTPUT_MAX_ABS_LIMIT = 1.0e-6
WEIGHTED_REL_ERROR_LIMIT = 1.0e-3
TIME_RATIO_LIMIT = 4.0
MEMORY_LIMIT_MIB = 1536

MICROBATCH_GRID = (4, 8)
WINDOW_GRID = (2, 4)
CANONICAL_MICROBATCH = 8
CANONICAL_WINDOW = 2


@dataclass(frozen=True)
class CorpusProfile:
    name: str
    step_count: int
    experiment_count: int
    seq_len: int
    seed: int
    block_event_size: int
    short_fragment_ratio: float
    high_padding_ratio: float
    duplicate_events: int
    canceled_step_count: int
    canceled_delivery_groups: int
    retx_steps_per_group: int
    description: str


PROFILES: dict[str, CorpusProfile] = {
    "standard": CorpusProfile(
        name="standard",
        step_count=160,
        experiment_count=8,
        seq_len=12,
        seed=124201,
        block_event_size=10,
        short_fragment_ratio=0.25,
        high_padding_ratio=0.25,
        duplicate_events=12,
        canceled_step_count=4,
        canceled_delivery_groups=2,
        retx_steps_per_group=6,
        description="Normal daily mix with ordinary duplicates, cancellations and retransmissions.",
    ),
    "stress_max": CorpusProfile(
        name="stress_max",
        step_count=384,
        experiment_count=12,
        seq_len=16,
        seed=124202,
        block_event_size=12,
        short_fragment_ratio=0.60,
        high_padding_ratio=0.55,
        duplicate_events=24,
        canceled_step_count=6,
        canceled_delivery_groups=2,
        retx_steps_per_group=8,
        description="Upper stress tier: 60% steps contain a length 1-2 fragment; 55% have padding ratio >= 0.75.",
    ),
    "resource_scale": CorpusProfile(
        name="resource_scale",
        step_count=2048,
        experiment_count=16,
        seq_len=24,
        seed=124203,
        block_event_size=32,
        short_fragment_ratio=0.60,
        high_padding_ratio=0.55,
        duplicate_events=64,
        canceled_step_count=12,
        canceled_delivery_groups=2,
        retx_steps_per_group=16,
        description="Dedicated wall-clock/RSS scale with coarse microbatches and the same upper-tier mix.",
    ),
}


@dataclass(frozen=True)
class TrainConfig:
    microbatch_size: int = CANONICAL_MICROBATCH
    window_microbatches: int = CANONICAL_WINDOW
    worker_count: int = WORKER_COUNT
    learning_rate: float = 0.05
    feature_dim: int = 4
    hidden_dim: int = 16
    seed: int = SEED
    mode: str = "parallel"

    def as_dict(self) -> dict[str, object]:
        return {
            "microbatch_size": self.microbatch_size,
            "window_microbatches": self.window_microbatches,
            "worker_count": self.worker_count,
            "learning_rate": self.learning_rate,
            "feature_dim": self.feature_dim,
            "hidden_dim": self.hidden_dim,
            "seed": self.seed,
            "mode": self.mode,
        }


@dataclass
class FaultSpec:
    name: str = "none"
    window_id: int = 1
    rank: int = 0
    step_id: str | None = None
    cancel_step_id: str | None = None
    duplicate_retransmit_step_id: str | None = None


def ensure_runtime_dirs() -> None:
    for path in (DATA_ROOT, REPORTS_ROOT, ACCEPTANCE_ROOT, RUNS_ROOT):
        path.mkdir(parents=True, exist_ok=True)
