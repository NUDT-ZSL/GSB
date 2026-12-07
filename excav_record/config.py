"""Central, deterministic configuration for the whole pipeline.

All thresholds that the acceptance checks depend on live here so that the
pipeline and the independent reference can each document the same operating
point while keeping their implementations separate.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

SAMPLE_RATE = 16000


@dataclass(frozen=True)
class VADConfig:
    frame_len: int = 400          # 25 ms at 16 kHz
    frame_shift: int = 160        # 10 ms frame hop
    quantile_window_frames: int = 400  # trailing ~4.0 s sliding history
    noise_quantile: float = 0.10       # low quantile tracks background floor
    quantile_warmup_frames: int = 12
    threshold_high_db: float = 7.0   # onset threshold above noise floor
    threshold_low_db: float = 2.5    # hysteresis release threshold
    min_active_frames: int = 4       # reject runs shorter than 40 ms
    short_pause_bridge_frames: int = 8  # bridge intra-segment gaps <= 8 frames (~80 ms)
    refine_block_samples: int = 40  # 2.5 ms fine envelope blocks
    refine_threshold_ratio: float = 2.6
    zcr_noise_max: float = 0.55


@dataclass(frozen=True)
class TranscribeConfig:
    syllable_hop: int = 10          # voiced syllable length, in hops (100 ms)
    char_slot_hop: int = 12         # one character slot (120 ms)
    comma_extra_hop: int = 3       # extra gap after , 、 ； ：
    sentence_extra_hop: int = 10   # extra gap after 。 ！ ？
    band_count: int = 48
    band_f_low_hz: float = 300.0
    band_f_high_hz: float = 4200.0
    burst_block_samples: int = 160  # 10 ms syllable envelope blocks
    min_burst_blocks: int = 3       # reject bursts shorter than ~30 ms
    sentence_gap_samples: int = 1700  # ~106 ms: separates 。 gaps from comma gaps
    comma_gap_samples: int = 650     # ~41 ms: longer inter-syllable gap => ，
    conf_low_threshold: float = 0.62
    margin_ambiguous: float = 0.08
    snr_good_db: float = 15.0
    snr_bad_db: float = 5.0
    flatness_good: float = 0.08
    flatness_bad: float = 0.30


@dataclass(frozen=True)
class MergeConfig:
    merge_gap_max_ms: float = 600.0
    merge_sim_min: float = 0.55
    dedup_sim_min: float = 0.80
    dedup_min_chars: int = 6
    sentence_terminators: tuple[str, ...] = ("。", "！", "？")
    punctuation: tuple[str, ...] = (
        "，", "。", "、", "；", "：", "！", "？", ",", ".", ";", ":",
        "!", "?", "（", "）", "(", ")", "“", "”", '"', "‘", "’",
        "《", "》", "—", "－", "-", "~", " ", "\t", "\n",
    )

    @property
    def merge_gap_max_samples(self) -> int:
        return int(round(self.merge_gap_max_ms * SAMPLE_RATE / 1000.0))


@dataclass(frozen=True)
class TimestampConfig:
    ms_per_sample: float = 1000.0 / SAMPLE_RATE
    min_sentence_ms: int = 1


@dataclass(frozen=True)
class PipelineConfig:
    vad: VADConfig = VADConfig()
    transcribe: TranscribeConfig = TranscribeConfig()
    merge: MergeConfig = MergeConfig()
    timestamp: TimestampConfig = TimestampConfig()
    sample_rate: int = SAMPLE_RATE

    def config_hash(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_CONFIG = PipelineConfig()


# Fixed seed bases for the two required extreme samples.
BATCH_SPECS = (
    {
        "batch_id": "long_pause_dominated",
        "kind": "long_pause_dominated",
        "seed": 2026120801,
        "title": "长停顿主导：探方T0102地层讲解",
    },
    {
        "batch_id": "response_dense",
        "kind": "response_dense",
        "seed": 2026120802,
        "title": "应答密集：探方T0305多人整理现场",
    },
)


def batch_dir_name(batch_id: str, seed: int) -> str:
    return f"{batch_id}_seed{seed}"
