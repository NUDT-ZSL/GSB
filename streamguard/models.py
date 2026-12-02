"""Shared data models for the meeting replay kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PacketRecord:
    stream: str
    seq: int
    sent_ms: float
    arrival_ms: float | None
    one_way_delay_ms: float | None
    lost: bool
    jitter_burst: bool
    loss_burst: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "stream": self.stream,
            "seq": self.seq,
            "sent_ms": self.sent_ms,
            "arrival_ms": self.arrival_ms,
            "one_way_delay_ms": self.one_way_delay_ms,
            "lost": self.lost,
            "jitter_burst": self.jitter_burst,
            "loss_burst": self.loss_burst,
        }


@dataclass
class SpeechEvent:
    id: str
    speaker: str
    start_ms: float
    end_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "speaker": self.speaker,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
        }


@dataclass
class DoubleTalkEvent:
    id: str
    speakers: list[str]
    speech_ids: list[str]
    start_ms: float
    end_ms: float

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms

    @property
    def signature(self) -> str:
        return (
            f"{self.id}@{self.start_ms:.3f}-{self.end_ms:.3f}:"
            f"{'+'.join(self.speech_ids)}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "speakers": self.speakers,
            "speech_ids": self.speech_ids,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration_ms": round(self.duration_ms, 3),
            "signature": self.signature,
        }


@dataclass
class StreamSlotStats:
    stream: str
    sent_packets: int = 0
    received_packets: int = 0
    lost_packets: int = 0
    loss_rate: float = 0.0
    max_loss_run: int = 0
    weighted_jitter_ms: float = 0.0
    jitter_p95_ms: float = 0.0
    mean_arrival_delay_ms: float = 0.0
    interval_samples: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "stream": self.stream,
            "sent_packets": self.sent_packets,
            "received_packets": self.received_packets,
            "lost_packets": self.lost_packets,
            "loss_rate": round(self.loss_rate, 6),
            "max_loss_run": self.max_loss_run,
            "weighted_jitter_ms": round(self.weighted_jitter_ms, 6),
            "jitter_p95_ms": round(self.jitter_p95_ms, 6),
            "mean_arrival_delay_ms": round(self.mean_arrival_delay_ms, 6),
            "interval_samples": self.interval_samples,
        }


@dataclass
class NetworkSlotStats:
    slot_index: int
    start_ms: float
    end_ms: float
    audio: StreamSlotStats
    video: StreamSlotStats
    minimum_buffer_ms: float = 0.0
    loss_guard_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_index": self.slot_index,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "audio": self.audio.to_dict(),
            "video": self.video.to_dict(),
            "minimum_buffer_ms": round(self.minimum_buffer_ms, 6),
            "loss_guard_ms": round(self.loss_guard_ms, 6),
        }


@dataclass
class SimulationState:
    water_s: float
    delay_s: float
    buffering: bool = False
    buffering_start_s: float | None = None
    active_underrun_id: str | None = None
    step_remainder: int = 0
    planned_extra_s: float = 0.0
    actual_extra_s: float = 0.0
    underruns: list[dict[str, Any]] = field(default_factory=list)

