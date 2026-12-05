"""Configuration parsing and validation.

The JSON input describes:

* bars: beat ranges, the melody voice, per-voice target loudness, and a
  dynamic-range cap;
* voices: score annotations (bar, pitch, onset/duration in beats, amplitude);
* weak segments: score-time ranges that receive a known attenuation;
* measurement, gain, and jump-detection parameters.

All frame and sample ranges use integer sample indices derived from
``sample_rate`` and ``beats_per_second``.  Floating-point beat positions are
rounded only at the final sample-index boundary so that a repeated run is
byte-for-byte reproducible.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


class ConfigError(ValueError):
    """Raised when the archival score configuration is inconsistent."""


@dataclass
class MeasurementConfig:
    window_length: int = 1024
    hop_length: int = 256
    silence_floor_db: float = -120.0
    verification_tolerance_db: float = 0.25

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "MeasurementConfig":
        raw = raw or {}
        cfg = cls(
            window_length=int(raw.get("window_length", 1024)),
            hop_length=int(raw.get("hop_length", 256)),
            silence_floor_db=float(raw.get("silence_floor_db", -120.0)),
            verification_tolerance_db=float(
                raw.get("verification_tolerance_db", 0.25)
            ),
        )
        if cfg.window_length < 2:
            raise ConfigError("measurement.window_length must be >= 2")
        if cfg.hop_length < 1:
            raise ConfigError("measurement.hop_length must be >= 1")
        return cfg


@dataclass
class GainConfig:
    ceiling_dbfs: float = -1.0
    min_gain_db: float = -24.0
    max_gain_db: float = 24.0
    target_tolerance_db: float = 0.05
    peak_tolerance_db: float = 0.01

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "GainConfig":
        raw = raw or {}
        cfg = cls(
            ceiling_dbfs=float(raw.get("ceiling_dbfs", -1.0)),
            min_gain_db=float(raw.get("min_gain_db", -24.0)),
            max_gain_db=float(raw.get("max_gain_db", 24.0)),
            target_tolerance_db=float(raw.get("target_tolerance_db", 0.05)),
            peak_tolerance_db=float(raw.get("peak_tolerance_db", 0.01)),
        )
        if cfg.ceiling_dbfs >= 0.0:
            raise ConfigError("gain_limits.ceiling_dbfs must be below 0 dBFS")
        if cfg.min_gain_db > cfg.max_gain_db:
            raise ConfigError("min_gain_db must not exceed max_gain_db")
        return cfg


@dataclass
class DetectionConfig:
    level_threshold_db: float = 3.0
    sample_jump_threshold: float = 0.02
    window_length: int = 512
    hop_length: int = 128
    weak_internal_scan: bool = True

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "DetectionConfig":
        raw = raw or {}
        cfg = cls(
            level_threshold_db=float(raw.get("level_threshold_db", 3.0)),
            sample_jump_threshold=float(raw.get("sample_jump_threshold", 0.02)),
            window_length=int(raw.get("window_length", 512)),
            hop_length=int(raw.get("hop_length", 128)),
            weak_internal_scan=bool(raw.get("weak_internal_scan", True)),
        )
        if cfg.window_length < 4:
            raise ConfigError("detection.window_length must be >= 4")
        if cfg.hop_length < 1:
            raise ConfigError("detection.hop_length must be >= 1")
        if cfg.level_threshold_db < 0.0 or cfg.sample_jump_threshold < 0.0:
            raise ConfigError("detection thresholds must be non-negative")
        return cfg


@dataclass
class BarSpec:
    index: int
    start_beat: float
    beats: float
    melody_voice: int
    targets_db: dict[int, float]
    dynamic_range_limit_db: float
    start_sample: int = 0
    end_sample: int = 0

    @property
    def length_samples(self) -> int:
        return self.end_sample - self.start_sample

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start_beat": self.start_beat,
            "beats": self.beats,
            "melody_voice": self.melody_voice,
            "targets_db": {str(k): v for k, v in sorted(self.targets_db.items())},
            "dynamic_range_limit_db": self.dynamic_range_limit_db,
            "start_sample": self.start_sample,
            "end_sample": self.end_sample,
            "length_samples": self.length_samples,
        }


@dataclass
class VoiceSpec:
    id: int
    name: str
    gain_db: float
    notes: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "gain_db": self.gain_db,
            "notes": copy.deepcopy(self.notes),
        }


@dataclass
class WeakSegmentSpec:
    id: str
    voice: int
    bar_index: int
    start_beat: float
    duration_beats: float
    attenuation_db: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "voice": self.voice,
            "bar": self.bar_index,
            "start_beat": self.start_beat,
            "duration_beats": self.duration_beats,
            "attenuation_db": self.attenuation_db,
        }


@dataclass
class AdjustmentSpec:
    voice_id: int
    bars: list[int] | str
    target_db: float | None = None
    gain_delta_db: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "voice_id": self.voice_id,
            "bars": copy.deepcopy(self.bars),
            "target_db": self.target_db,
            "gain_delta_db": self.gain_delta_db,
        }


@dataclass
class Config:
    seed: int
    sample_rate: int
    beats_per_second: float
    bars: list[BarSpec]
    voices: list[VoiceSpec]
    weak_segments: list[WeakSegmentSpec]
    measurement: MeasurementConfig = field(default_factory=MeasurementConfig)
    gain_limits: GainConfig = field(default_factory=GainConfig)
    detection: DetectionConfig = field(default_factory=DetectionConfig)
    demo_adjustment: AdjustmentSpec | None = None
    name: str = "archive_session"
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def voice_ids(self) -> list[int]:
        return [voice.id for voice in self.voices]

    @property
    def bar_indices(self) -> list[int]:
        return [bar.index for bar in self.bars]

    @property
    def total_samples(self) -> int:
        return self.bars[-1].end_sample

    @property
    def samples_per_beat(self) -> float:
        return self.sample_rate / self.beats_per_second

    def bar_by_index(self, index: int) -> BarSpec:
        for bar in self.bars:
            if bar.index == index:
                return bar
        raise ConfigError(f"unknown bar index {index}")

    def voice_by_id(self, voice_id: int) -> VoiceSpec:
        for voice in self.voices:
            if voice.id == voice_id:
                return voice
        raise ConfigError(f"unknown voice id {voice_id}")

    def target_for(self, bar_index: int, voice_id: int) -> float:
        bar = self.bar_by_index(bar_index)
        if voice_id not in bar.targets_db:
            raise ConfigError(
                f"bar {bar_index} has no target loudness for voice {voice_id}"
            )
        return bar.targets_db[voice_id]

    def to_dict(self, include_demo: bool = True) -> dict[str, Any]:
        out = {
            "name": self.name,
            "seed": self.seed,
            "sample_rate": self.sample_rate,
            "beats_per_second": self.beats_per_second,
            "bars": [bar.to_dict() for bar in self.bars],
            "voices": [voice.to_dict() for voice in self.voices],
            "weak_segments": [segment.to_dict() for segment in self.weak_segments],
            "measurement": {
                "window_length": self.measurement.window_length,
                "hop_length": self.measurement.hop_length,
                "silence_floor_db": self.measurement.silence_floor_db,
                "verification_tolerance_db": self.measurement.verification_tolerance_db,
            },
            "gain_limits": {
                "ceiling_dbfs": self.gain_limits.ceiling_dbfs,
                "min_gain_db": self.gain_limits.min_gain_db,
                "max_gain_db": self.gain_limits.max_gain_db,
                "target_tolerance_db": self.gain_limits.target_tolerance_db,
                "peak_tolerance_db": self.gain_limits.peak_tolerance_db,
            },
            "detection": {
                "level_threshold_db": self.detection.level_threshold_db,
                "sample_jump_threshold": self.detection.sample_jump_threshold,
                "window_length": self.detection.window_length,
                "hop_length": self.detection.hop_length,
                "weak_internal_scan": self.detection.weak_internal_scan,
            },
        }
        if include_demo and self.demo_adjustment is not None:
            out["demo_adjustment"] = self.demo_adjustment.to_dict()
        return out

    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.to_dict(include_demo=True),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def clone(self) -> "Config":
        return copy.deepcopy(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Config":
        try:
            seed = int(raw.get("seed", 0))
            sample_rate = int(raw.get("sample_rate", 48000))
            beats_per_second = float(raw.get("beats_per_second", 2.0))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"invalid top-level numeric field: {exc}") from exc
        if sample_rate <= 0 or beats_per_second <= 0:
            raise ConfigError("sample_rate and beats_per_second must be positive")

        bars_raw = raw.get("bars")
        if not isinstance(bars_raw, list) or not bars_raw:
            raise ConfigError("bars must be a non-empty list")
        voices_raw = raw.get("voices")
        if not isinstance(voices_raw, list) or not voices_raw:
            raise ConfigError("voices must be a non-empty list")

        voice_ids: set[int] = set()
        voices: list[VoiceSpec] = []
        for item in voices_raw:
            try:
                voice_id = int(item["id"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ConfigError("every voice needs an integer id") from exc
            if voice_id in voice_ids:
                raise ConfigError(f"duplicate voice id {voice_id}")
            voice_ids.add(voice_id)
            notes = item.get("notes")
            if not isinstance(notes, list) or not notes:
                raise ConfigError(f"voice {voice_id} needs a non-empty notes list")
            normalized_notes: list[dict[str, Any]] = []
            for note in notes:
                if not isinstance(note, dict):
                    raise ConfigError(f"voice {voice_id} has a malformed note")
                pitch_raw = note.get("pitch", note.get("midi"))
                duration_raw = note.get(
                    "duration_beats", note.get("duration")
                )
                missing = [
                    field_name
                    for field_name, value in (
                        ("bar", note.get("bar")),
                        ("pitch/midi", pitch_raw),
                        ("start_beat", note.get("start_beat")),
                        ("duration_beats/duration", duration_raw),
                        ("amplitude", note.get("amplitude")),
                    )
                    if value is None
                ]
                if missing:
                    raise ConfigError(
                        f"voice {voice_id} note missing fields: {missing}"
                    )
                normalized_notes.append(
                    {
                        "bar": int(note["bar"]),
                        "pitch": int(pitch_raw),
                        "start_beat": float(note["start_beat"]),
                        "duration_beats": float(duration_raw),
                        "amplitude": float(note["amplitude"]),
                        "phase": (
                            None
                            if note.get("phase") is None
                            else float(note["phase"])
                        ),
                    }
                )
            voices.append(
                VoiceSpec(
                    id=voice_id,
                    name=str(item.get("name", f"voice_{voice_id}")),
                    gain_db=float(item.get("gain_db", 0.0)),
                    notes=normalized_notes,
                )
            )

        bars: list[BarSpec] = []
        bar_indices: set[int] = set()
        cursor_beat = 0.0
        for item in bars_raw:
            try:
                bar_index = int(item["index"])
                beats = float(item.get("beats", item.get("length_beats")))
            except (KeyError, TypeError, ValueError) as exc:
                raise ConfigError("every bar needs integer index and beats") from exc
            if bar_index in bar_indices:
                raise ConfigError(f"duplicate bar index {bar_index}")
            if beats <= 0:
                raise ConfigError(f"bar {bar_index} beats must be positive")
            start_beat = float(item.get("start_beat", cursor_beat))
            if abs(start_beat - cursor_beat) > 1e-9:
                raise ConfigError(
                    f"bar {bar_index} starts at beat {start_beat}, expected "
                    f"contiguous beat {cursor_beat}"
                )
            melody_voice = int(item.get("melody_voice", voices[0].id))
            if melody_voice not in voice_ids:
                raise ConfigError(
                    f"bar {bar_index} melody_voice {melody_voice} is undefined"
                )
            targets_raw = item.get("targets_db")
            if targets_raw is None:
                scalar_target = item.get(
                    "target_db", item.get("target_loudness_db")
                )
                if scalar_target is not None:
                    targets_raw = {str(voice_id): scalar_target for voice_id in voice_ids}
            if not isinstance(targets_raw, dict) or not targets_raw:
                raise ConfigError(
                    f"bar {bar_index} needs targets_db or a scalar target_db"
                )
            targets_db: dict[int, float] = {}
            for key, value in targets_raw.items():
                try:
                    voice_id = int(key)
                    target = float(value)
                except (TypeError, ValueError) as exc:
                    raise ConfigError(
                        f"bar {bar_index} has a malformed targets_db entry"
                    ) from exc
                if voice_id not in voice_ids:
                    raise ConfigError(
                        f"bar {bar_index} target references unknown voice {voice_id}"
                    )
                targets_db[voice_id] = target
            missing = voice_ids.difference(targets_db)
            if missing:
                raise ConfigError(
                    f"bar {bar_index} is missing targets for voices {sorted(missing)}"
                )
            dr_limit = float(
                item.get(
                    "dynamic_range_limit_db",
                    item.get(
                        "max_dynamic_range_db",
                        item.get("dynamic_range_max_db", 12.0),
                    ),
                )
            )
            if dr_limit < 0:
                raise ConfigError(
                    f"bar {bar_index} dynamic_range_limit_db must be non-negative"
                )
            bars.append(
                BarSpec(
                    index=bar_index,
                    start_beat=start_beat,
                    beats=beats,
                    melody_voice=melody_voice,
                    targets_db=targets_db,
                    dynamic_range_limit_db=dr_limit,
                )
            )
            bar_indices.add(bar_index)
            cursor_beat = start_beat + beats

        spb = sample_rate / beats_per_second
        for bar in bars:
            bar.start_sample = int(round(bar.start_beat * spb))
            bar.end_sample = int(round((bar.start_beat + bar.beats) * spb))
            if bar.end_sample <= bar.start_sample:
                raise ConfigError(f"bar {bar.index} rounds to an empty sample range")
        if bars[0].start_sample != 0:
            raise ConfigError("the first bar must start at sample 0")
        for previous, current in zip(bars, bars[1:]):
            if current.start_sample != previous.end_sample:
                raise ConfigError("bar sample ranges must be contiguous")

        weak_raw = raw.get("weak_segments", [])
        if not isinstance(weak_raw, list):
            raise ConfigError("weak_segments must be a list")
        weak_segments: list[WeakSegmentSpec] = []
        used_ids: set[str] = set()
        for i, item in enumerate(weak_raw):
            if not isinstance(item, dict):
                raise ConfigError("weak_segments entries must be objects")
            segment_id = str(item.get("id", f"weak_{i + 1}"))
            if segment_id in used_ids:
                raise ConfigError(f"duplicate weak segment id {segment_id}")
            used_ids.add(segment_id)
            try:
                voice_id = int(item["voice"])
                bar_index = int(item["bar"])
                start_beat = float(item["start_beat"])
                duration = float(item["duration_beats"])
                attenuation = float(item["attenuation_db"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ConfigError(
                    f"weak segment {segment_id} is missing numeric fields"
                ) from exc
            if voice_id not in voice_ids:
                raise ConfigError(
                    f"weak segment {segment_id} references unknown voice {voice_id}"
                )
            if bar_index not in bar_indices:
                raise ConfigError(
                    f"weak segment {segment_id} references unknown bar {bar_index}"
                )
            bar = next(bar for bar in bars if bar.index == bar_index)
            if duration <= 0 or start_beat < 0 or start_beat + duration > bar.beats + 1e-9:
                raise ConfigError(
                    f"weak segment {segment_id} lies outside bar {bar_index}"
                )
            if attenuation > 0:
                raise ConfigError(
                    f"weak segment {segment_id} attenuation_db must be <= 0"
                )
            weak_segments.append(
                WeakSegmentSpec(
                    id=segment_id,
                    voice=voice_id,
                    bar_index=bar_index,
                    start_beat=start_beat,
                    duration_beats=duration,
                    attenuation_db=attenuation,
                )
            )

        demo_raw = raw.get("demo_adjustment")
        demo_adjustment = None
        if isinstance(demo_raw, dict):
            try:
                demo_adjustment = AdjustmentSpec(
                    voice_id=int(demo_raw["voice_id"]),
                    bars=copy.deepcopy(demo_raw.get("bars", "all")),
                    target_db=(
                        None
                        if demo_raw.get("target_db") is None
                        else float(demo_raw["target_db"])
                    ),
                    gain_delta_db=float(demo_raw.get("gain_delta_db", 0.0)),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ConfigError(f"malformed demo_adjustment: {exc}") from exc
            if demo_adjustment.voice_id not in voice_ids:
                raise ConfigError("demo_adjustment references an unknown voice")
            if demo_adjustment.target_db is None and demo_adjustment.gain_delta_db == 0:
                raise ConfigError(
                    "demo_adjustment must change target_db or gain_delta_db"
                )

        config = cls(
            seed=seed,
            sample_rate=sample_rate,
            beats_per_second=beats_per_second,
            bars=bars,
            voices=voices,
            weak_segments=weak_segments,
            measurement=MeasurementConfig.from_dict(raw.get("measurement")),
            gain_limits=GainConfig.from_dict(raw.get("gain_limits")),
            detection=DetectionConfig.from_dict(raw.get("detection")),
            demo_adjustment=demo_adjustment,
            name=str(raw.get("name", "archive_session")),
            raw=copy.deepcopy(raw),
        )

        for voice in config.voices:
            for note in voice.notes:
                if note["bar"] not in bar_indices:
                    raise ConfigError(
                        f"voice {voice.id} note references unknown bar {note['bar']}"
                    )
                bar = config.bar_by_index(note["bar"])
                if note["start_beat"] < 0 or note["start_beat"] + note["duration_beats"] > bar.beats + 1e-9:
                    raise ConfigError(
                        f"voice {voice.id} note lies outside bar {note['bar']}"
                    )
                if note["amplitude"] < 0:
                    raise ConfigError("note amplitude must be non-negative")
        return config


def load_config(path: str | Path) -> Config:
    """Load and validate a JSON score/archive configuration."""

    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict):
        raise ConfigError("the configuration root must be a JSON object")
    return Config.from_dict(raw)


def dump_json(path: str | Path, value: Any) -> None:
    """Write deterministic, human-readable JSON (sorted keys, no timestamp)."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2)
    path.write_text(text + "\n", encoding="utf-8")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def iter_cells(voice_ids: Iterable[int], bar_indices: Iterable[int]) -> Iterable[tuple[int, int]]:
    for voice_id in sorted(voice_ids):
        for bar_index in sorted(bar_indices):
            yield voice_id, bar_index
