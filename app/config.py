from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SAMPLES_DIR = DATA_DIR / "samples"
JOBS_DIR = DATA_DIR / "jobs"
LEXICON_PATH = DATA_DIR / "lexicon.json"
ASSIGNMENTS_DIR = DATA_DIR / "assignments"

SUPPORTED_SAMPLE_RATES = (8000, 16000)
DEFAULT_SAMPLE_RATE = 16000
FRAME_LENGTH_MS = 25.0
FRAME_HOP_MS = 10.0
N_MELS = 24
F0_MIN_HZ = 65.0
F0_MAX_HZ = 420.0


@dataclass(frozen=True)
class AlignmentConfig:
    """Fixed alignment parameters.

    Diagnosis thresholds are deliberately kept in a different object: changing
    a diagnosis threshold must never move an alignment boundary.
    """

    min_phone_frames: int = 2
    max_phone_multiplier: float = 4.5
    max_phone_extra_frames: int = 8
    max_phone_frames_cap: int = 120
    min_insert_frames: int = 2
    max_insert_frames: int = 80
    delete_cost: float = 0.20
    match_transition_cost: float = 0.08
    duration_penalty_weight: float = 0.80
    insertion_base_cost: float = 0.20
    insertion_emission_weight: float = 0.25
    insertion_per_frame_cost: float = 0.005


@dataclass(frozen=True)
class DiagnosisThresholds:
    substitution_spectral_distance: float = 0.045
    substitution_margin: float = 0.008
    substitution_f0_semitones: float = 4.5
    insertion_min_confidence: float = 0.42
    insertion_min_duration_ms: float = 50.0
    omission_min_confidence: float = 0.50

    def normalized(self) -> dict[str, float]:
        return {
            "substitution_spectral_distance": round(
                float(self.substitution_spectral_distance), 6
            ),
            "substitution_margin": round(float(self.substitution_margin), 6),
            "substitution_f0_semitones": round(
                float(self.substitution_f0_semitones), 6
            ),
            "insertion_min_confidence": round(
                float(self.insertion_min_confidence), 6
            ),
            "insertion_min_duration_ms": round(
                float(self.insertion_min_duration_ms), 6
            ),
            "omission_min_confidence": round(
                float(self.omission_min_confidence), 6
            ),
        }


def alignment_config_dict(config: AlignmentConfig | None = None) -> dict:
    cfg = config or AlignmentConfig()
    return {
        "min_phone_frames": cfg.min_phone_frames,
        "max_phone_frames": (
            "min(round(expected_frames * max_phone_multiplier + "
            "max_phone_extra_frames), max_phone_frames_cap)"
        ),
        "max_phone_multiplier": cfg.max_phone_multiplier,
        "max_phone_extra_frames": cfg.max_phone_extra_frames,
        "max_phone_frames_cap": cfg.max_phone_frames_cap,
        "min_insert_frames": cfg.min_insert_frames,
        "max_insert_frames": cfg.max_insert_frames,
        "delete_cost": cfg.delete_cost,
        "match_transition_cost": cfg.match_transition_cost,
        "duration_penalty_weight": cfg.duration_penalty_weight,
        "insertion_base_cost": cfg.insertion_base_cost,
        "insertion_emission_weight": cfg.insertion_emission_weight,
        "insertion_per_frame_cost": cfg.insertion_per_frame_cost,
        "algorithm": "deterministic constrained sequence DP (phone/insert/delete)",
    }


@dataclass(frozen=True)
class Settings:
    frame_length_ms: float = FRAME_LENGTH_MS
    frame_hop_ms: float = FRAME_HOP_MS
    n_mels: int = N_MELS
    supported_sample_rates: tuple[int, ...] = field(
        default_factory=lambda: SUPPORTED_SAMPLE_RATES
    )
    alignment: AlignmentConfig = field(default_factory=AlignmentConfig)
    thresholds: DiagnosisThresholds = field(default_factory=DiagnosisThresholds)


SETTINGS = Settings()


def supported_rates_text() -> str:
    return ", ".join(f"{rate} Hz" for rate in SETTINGS.supported_sample_rates)

