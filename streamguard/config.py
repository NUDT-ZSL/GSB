"""Configuration loading and validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class JitterBurst:
    start_s: float
    end_s: float
    amplitude_ms: float


@dataclass(frozen=True)
class LossBurst:
    start_s: float
    end_s: float
    probability: float


@dataclass(frozen=True)
class SpeechSeed:
    id: str
    speaker: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class MeetingConfig:
    seed: int
    duration_s: float
    slot_s: float
    nominal_audio_interval_ms: float
    nominal_video_interval_ms: float
    sample_rate_hz: int
    playout_chunk_samples: int
    base_network_delay_ms: float
    base_jitter_ms: float
    jitter_bursts: tuple[JitterBurst, ...]
    loss_bursts: tuple[LossBurst, ...]
    speech_events: tuple[SpeechSeed, ...]
    initial_buffer_ms: float
    target_headroom_ms: float
    min_buffer_base_ms: float
    jitter_buffer_factor: float
    loss_packet_guard_packets: int
    loss_rate_guard_ms: float
    aec_delay_ms: float
    aec_margin_ms: float
    max_speedup_rate: float
    rate_denominator: int
    pitch_tolerance_cents: float
    max_total_speedup_s: float
    max_cumulative_delay_ms: float
    av_sync_tolerance_ms: float
    baseline_av_offset_ms: float
    video_speedup_follow_ratio: float
    loss_underrun_threshold: float
    loss_underrun_min_run: int

    @property
    def chunk_s(self) -> float:
        return self.playout_chunk_samples / self.sample_rate_hz

    @property
    def aec_required_buffer_ms(self) -> float:
        return self.aec_delay_ms + self.aec_margin_ms

    @property
    def pitch_rate_limit(self) -> float:
        return 2.0 ** (self.pitch_tolerance_cents / 1200.0)

    @property
    def effective_max_rate(self) -> float:
        return min(self.max_speedup_rate, self.pitch_rate_limit)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "duration_s": self.duration_s,
            "slot_s": self.slot_s,
            "nominal_audio_interval_ms": self.nominal_audio_interval_ms,
            "nominal_video_interval_ms": self.nominal_video_interval_ms,
            "sample_rate_hz": self.sample_rate_hz,
            "playout_chunk_samples": self.playout_chunk_samples,
            "base_network_delay_ms": self.base_network_delay_ms,
            "base_jitter_ms": self.base_jitter_ms,
            "jitter_bursts": [
                {
                    "start_s": item.start_s,
                    "end_s": item.end_s,
                    "amplitude_ms": item.amplitude_ms,
                }
                for item in self.jitter_bursts
            ],
            "loss_bursts": [
                {
                    "start_s": item.start_s,
                    "end_s": item.end_s,
                    "probability": item.probability,
                }
                for item in self.loss_bursts
            ],
            "speech_events": [
                {
                    "id": item.id,
                    "speaker": item.speaker,
                    "start_s": item.start_s,
                    "end_s": item.end_s,
                }
                for item in self.speech_events
            ],
            "initial_buffer_ms": self.initial_buffer_ms,
            "target_headroom_ms": self.target_headroom_ms,
            "min_buffer_base_ms": self.min_buffer_base_ms,
            "jitter_buffer_factor": self.jitter_buffer_factor,
            "loss_packet_guard_packets": self.loss_packet_guard_packets,
            "loss_rate_guard_ms": self.loss_rate_guard_ms,
            "aec_delay_ms": self.aec_delay_ms,
            "aec_margin_ms": self.aec_margin_ms,
            "max_speedup_rate": self.max_speedup_rate,
            "rate_denominator": self.rate_denominator,
            "pitch_tolerance_cents": self.pitch_tolerance_cents,
            "max_total_speedup_s": self.max_total_speedup_s,
            "max_cumulative_delay_ms": self.max_cumulative_delay_ms,
            "av_sync_tolerance_ms": self.av_sync_tolerance_ms,
            "baseline_av_offset_ms": self.baseline_av_offset_ms,
            "video_speedup_follow_ratio": self.video_speedup_follow_ratio,
            "loss_underrun_threshold": self.loss_underrun_threshold,
            "loss_underrun_min_run": self.loss_underrun_min_run,
        }


def _require(mapping: dict[str, Any], key: str) -> Any:
    if key not in mapping:
        raise ValueError(f"missing configuration field: {key}")
    return mapping[key]


def config_from_mapping(raw: dict[str, Any]) -> MeetingConfig:
    jitter_bursts = []
    for item in raw.get("jitter_bursts", []):
        burst = JitterBurst(
            start_s=float(item["start_s"]),
            end_s=float(item["end_s"]),
            amplitude_ms=float(item["amplitude_ms"]),
        )
        if burst.start_s < 0 or burst.end_s <= burst.start_s or burst.amplitude_ms < 0:
            raise ValueError(f"invalid jitter burst: {item}")
        jitter_bursts.append(burst)

    loss_bursts = []
    for item in raw.get("loss_bursts", []):
        burst = LossBurst(
            start_s=float(item["start_s"]),
            end_s=float(item["end_s"]),
            probability=float(item["probability"]),
        )
        if (
            burst.start_s < 0
            or burst.end_s <= burst.start_s
            or not 0.0 <= burst.probability <= 1.0
        ):
            raise ValueError(f"invalid loss burst: {item}")
        loss_bursts.append(burst)

    speech_events = []
    for item in raw.get("speech_events", []):
        event = SpeechSeed(
            id=str(item["id"]),
            speaker=str(item["speaker"]),
            start_s=float(item["start_s"]),
            end_s=float(item["end_s"]),
        )
        if event.start_s < 0 or event.end_s <= event.start_s:
            raise ValueError(f"invalid speech event: {item}")
        speech_events.append(event)

    config = MeetingConfig(
        seed=int(raw.get("seed", 20261203)),
        duration_s=float(_require(raw, "duration_s")),
        slot_s=float(_require(raw, "slot_s")),
        nominal_audio_interval_ms=float(_require(raw, "nominal_audio_interval_ms")),
        nominal_video_interval_ms=float(_require(raw, "nominal_video_interval_ms")),
        sample_rate_hz=int(_require(raw, "sample_rate_hz")),
        playout_chunk_samples=int(_require(raw, "playout_chunk_samples")),
        base_network_delay_ms=float(_require(raw, "base_network_delay_ms")),
        base_jitter_ms=float(raw.get("base_jitter_ms", 0.0)),
        jitter_bursts=tuple(jitter_bursts),
        loss_bursts=tuple(loss_bursts),
        speech_events=tuple(speech_events),
        initial_buffer_ms=float(_require(raw, "initial_buffer_ms")),
        target_headroom_ms=float(_require(raw, "target_headroom_ms")),
        min_buffer_base_ms=float(_require(raw, "min_buffer_base_ms")),
        jitter_buffer_factor=float(_require(raw, "jitter_buffer_factor")),
        loss_packet_guard_packets=int(_require(raw, "loss_packet_guard_packets")),
        loss_rate_guard_ms=float(_require(raw, "loss_rate_guard_ms")),
        aec_delay_ms=float(_require(raw, "aec_delay_ms")),
        aec_margin_ms=float(_require(raw, "aec_margin_ms")),
        max_speedup_rate=float(_require(raw, "max_speedup_rate")),
        rate_denominator=int(_require(raw, "rate_denominator")),
        pitch_tolerance_cents=float(_require(raw, "pitch_tolerance_cents")),
        max_total_speedup_s=float(_require(raw, "max_total_speedup_s")),
        max_cumulative_delay_ms=float(_require(raw, "max_cumulative_delay_ms")),
        av_sync_tolerance_ms=float(_require(raw, "av_sync_tolerance_ms")),
        baseline_av_offset_ms=float(_require(raw, "baseline_av_offset_ms")),
        video_speedup_follow_ratio=float(
            _require(raw, "video_speedup_follow_ratio")
        ),
        loss_underrun_threshold=float(_require(raw, "loss_underrun_threshold")),
        loss_underrun_min_run=int(_require(raw, "loss_underrun_min_run")),
    )
    validate_config(config)
    return config


def validate_config(config: MeetingConfig) -> None:
    if config.duration_s <= 0:
        raise ValueError("duration_s must be positive")
    if config.slot_s <= 0:
        raise ValueError("slot_s must be positive")
    if config.nominal_audio_interval_ms <= 0:
        raise ValueError("nominal_audio_interval_ms must be positive")
    if config.nominal_video_interval_ms <= 0:
        raise ValueError("nominal_video_interval_ms must be positive")
    if config.sample_rate_hz <= 0 or config.playout_chunk_samples <= 0:
        raise ValueError("sample rate and playout chunk must be positive")
    if config.base_jitter_ms < 0:
        raise ValueError("base_jitter_ms must be non-negative")
    if config.initial_buffer_ms < 0:
        raise ValueError("initial_buffer_ms must be non-negative")
    if config.target_headroom_ms < 0:
        raise ValueError("target_headroom_ms must be non-negative")
    if config.min_buffer_base_ms < 0:
        raise ValueError("min_buffer_base_ms must be non-negative")
    if config.jitter_buffer_factor < 0:
        raise ValueError("jitter_buffer_factor must be non-negative")
    if config.loss_packet_guard_packets < 0:
        raise ValueError("loss_packet_guard_packets must be non-negative")
    if config.loss_rate_guard_ms < 0:
        raise ValueError("loss_rate_guard_ms must be non-negative")
    if config.aec_delay_ms < 0 or config.aec_margin_ms < 0:
        raise ValueError("AEC delay and margin must be non-negative")
    if config.max_speedup_rate < 1.0:
        raise ValueError("max_speedup_rate must be >= 1")
    if config.rate_denominator <= 0:
        raise ValueError("rate_denominator must be positive")
    if config.pitch_tolerance_cents < 0:
        raise ValueError("pitch_tolerance_cents must be non-negative")
    if config.max_total_speedup_s < 0:
        raise ValueError("max_total_speedup_s must be non-negative")
    if config.max_cumulative_delay_ms <= 0:
        raise ValueError("max_cumulative_delay_ms must be positive")
    if config.av_sync_tolerance_ms < 0:
        raise ValueError("av_sync_tolerance_ms must be non-negative")
    if not 0.0 <= config.video_speedup_follow_ratio <= 1.0:
        raise ValueError("video_speedup_follow_ratio must be in [0, 1]")
    if not 0.0 <= config.loss_underrun_threshold <= 1.0:
        raise ValueError("loss_underrun_threshold must be in [0, 1]")
    if config.loss_underrun_min_run < 1:
        raise ValueError("loss_underrun_min_run must be >= 1")
    if config.chunk_s <= 0:
        raise ValueError("playout chunk duration must be positive")
    if abs(config.slot_s / config.chunk_s - round(config.slot_s / config.chunk_s)) > 1e-6:
        raise ValueError("slot_s must be an integer multiple of playout chunk duration")


def load_config(path: str | Path, seed_override: int | None = None) -> MeetingConfig:
    with Path(path).open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if seed_override is not None:
        raw["seed"] = int(seed_override)
    return config_from_mapping(raw)
