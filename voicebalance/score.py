"""Resolve score annotations into concrete sample ranges."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .config import BarSpec, Config, ConfigError, WeakSegmentSpec


@dataclass(frozen=True)
class NoteEvent:
    voice_id: int
    bar_index: int
    pitch: int
    frequency_hz: float
    start_beat: float
    duration_beats: float
    amplitude: float
    phase: float | None
    start_sample: int
    end_sample: int

    @property
    def length_samples(self) -> int:
        return self.end_sample - self.start_sample

    def to_dict(self) -> dict[str, Any]:
        return {
            "voice_id": self.voice_id,
            "bar_index": self.bar_index,
            "pitch": self.pitch,
            "frequency_hz": self.frequency_hz,
            "start_beat": self.start_beat,
            "duration_beats": self.duration_beats,
            "amplitude": self.amplitude,
            "phase": self.phase,
            "start_sample": self.start_sample,
            "end_sample": self.end_sample,
            "length_samples": self.length_samples,
        }


@dataclass(frozen=True)
class WeakEvent:
    id: str
    voice_id: int
    bar_index: int
    start_beat: float
    duration_beats: float
    attenuation_db: float
    start_sample: int
    end_sample: int

    @property
    def length_samples(self) -> int:
        return self.end_sample - self.start_sample

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "voice_id": self.voice_id,
            "bar_index": self.bar_index,
            "start_beat": self.start_beat,
            "duration_beats": self.duration_beats,
            "attenuation_db": self.attenuation_db,
            "start_sample": self.start_sample,
            "end_sample": self.end_sample,
            "length_samples": self.length_samples,
        }


@dataclass
class Score:
    config: Config
    notes: list[NoteEvent]
    weak_events: list[WeakEvent]
    phases: dict[str, float]

    def notes_for(self, voice_id: int, bar_index: int) -> list[NoteEvent]:
        return [
            note
            for note in self.notes
            if note.voice_id == voice_id and note.bar_index == bar_index
        ]

    def weak_for(self, voice_id: int, bar_index: int | None = None) -> list[WeakEvent]:
        return [
            event
            for event in self.weak_events
            if event.voice_id == voice_id
            and (bar_index is None or event.bar_index == bar_index)
        ]

    def bar_for_sample(self, sample: int) -> BarSpec:
        for bar in self.config.bars:
            if bar.start_sample <= sample < bar.end_sample:
                return bar
        raise ConfigError(f"sample {sample} is outside the score")

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.config.seed,
            "sample_rate": self.config.sample_rate,
            "beats_per_second": self.config.beats_per_second,
            "samples_per_beat": self.config.samples_per_beat,
            "bars": [bar.to_dict() for bar in self.config.bars],
            "notes": [note.to_dict() for note in self.notes],
            "weak_events": [event.to_dict() for event in self.weak_events],
            "phases": {key: self.phases[key] for key in sorted(self.phases)},
        }


def midi_to_hz(pitch: int) -> float:
    return 440.0 * math.pow(2.0, (float(pitch) - 69.0) / 12.0)


def resolve_score(config: Config) -> Score:
    """Convert beat-based annotations to deterministic integer sample ranges."""

    spb = config.samples_per_beat
    notes: list[NoteEvent] = []
    for voice in config.voices:
        for note in voice.notes:
            bar = config.bar_by_index(note["bar"])
            start_sample = bar.start_sample + int(round(note["start_beat"] * spb))
            end_sample = bar.start_sample + int(
                round((note["start_beat"] + note["duration_beats"]) * spb)
            )
            if end_sample > bar.end_sample:
                end_sample = bar.end_sample
            if end_sample <= start_sample:
                raise ConfigError(
                    f"voice {voice.id} note in bar {bar.index} has zero samples"
                )
            notes.append(
                NoteEvent(
                    voice_id=voice.id,
                    bar_index=bar.index,
                    pitch=note["pitch"],
                    frequency_hz=midi_to_hz(note["pitch"]),
                    start_beat=note["start_beat"],
                    duration_beats=note["duration_beats"],
                    amplitude=note["amplitude"],
                    phase=note["phase"],
                    start_sample=start_sample,
                    end_sample=end_sample,
                )
            )

    weak_events: list[WeakEvent] = []
    for segment in config.weak_segments:
        bar = config.bar_by_index(segment.bar_index)
        start_sample = bar.start_sample + int(round(segment.start_beat * spb))
        end_sample = bar.start_sample + int(
            round((segment.start_beat + segment.duration_beats) * spb)
        )
        if end_sample > bar.end_sample:
            end_sample = bar.end_sample
        if end_sample <= start_sample:
            raise ConfigError(
                f"weak segment {segment.id} has zero samples"
            )
        weak_events.append(
            WeakEvent(
                id=segment.id,
                voice_id=segment.voice,
                bar_index=segment.bar_index,
                start_beat=segment.start_beat,
                duration_beats=segment.duration_beats,
                attenuation_db=segment.attenuation_db,
                start_sample=start_sample,
                end_sample=end_sample,
            )
        )

    notes.sort(key=lambda item: (item.start_sample, item.voice_id, item.pitch))
    weak_events.sort(key=lambda item: (item.start_sample, item.voice_id, item.id))
    phases: dict[str, float] = {}
    return Score(
        config=config,
        notes=notes,
        weak_events=weak_events,
        phases=phases,
    )


def weak_overlap(
    weak_events: list[WeakEvent], voice_id: int, bar_index: int
) -> list[WeakEvent]:
    return [
        event
        for event in weak_events
        if event.voice_id == voice_id and event.bar_index == bar_index
    ]
