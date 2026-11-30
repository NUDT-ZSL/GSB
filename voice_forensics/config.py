from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
import os


@dataclass(frozen=True)
class FeatureConfig:
    """Deterministic DSP parameters. Changing these invalidates stored embeddings."""

    feature_version: str = "mfcc-channel-mvn-delta-pool-v2"
    target_sample_rate: int = 8000
    frame_length_ms: float = 25.0
    frame_shift_ms: float = 10.0
    pre_emphasis: float = 0.97
    n_mels: int = 26
    n_mfcc: int = 13
    delta_width: int = 2
    min_voice_seconds: float = 2.0
    vad_energy_margin_db: float = 3.0
    vad_energy_floor_db: float = -48.0
    vad_dynamic_range_db: float = 30.0
    vad_zcr_floor: float = 0.32
    vad_zcr_cap: float = 0.75
    vad_zcr_mad_scale: float = 3.0

    @property
    def embedding_dim(self) -> int:
        return 2 * 2 * self.n_mfcc

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VerificationConfig:
    default_target_far: float = 0.01
    score_std_floor: float = 0.08
    default_score_scale: float = 1.0
    single_registration_threshold: float = 0.60
    db_path: Path = field(
        default_factory=lambda: Path(
            os.getenv("VOICE_FORENSICS_DB", "data/voice_forensics.sqlite3")
        )
    )
    max_evidence_items: int = 3

    def to_dict(self) -> dict:
        values = asdict(self)
        values["db_path"] = str(self.db_path)
        return values
