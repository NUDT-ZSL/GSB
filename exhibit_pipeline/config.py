from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from .util import read_json, stable_json_hash

PIPELINE_VERSION = "1.0.0"


@dataclass(frozen=True)
class Timebase:
    tick_hz: int
    target_fps_num: int
    target_fps_den: int
    audio_rate: int
    sync_tolerance_ms: float

    @property
    def target_fps(self) -> Fraction:
        return Fraction(self.target_fps_num, self.target_fps_den)

    @property
    def ticks_per_target_frame(self) -> int:
        exact = Fraction(self.tick_hz, 1) / self.target_fps
        if exact.denominator != 1:
            raise ValueError(f"target fps does not divide integer timebase: {exact}")
        return int(exact)

    def seconds_to_ticks(self, seconds: float | str | int | Fraction) -> int:
        return int(round(Fraction(str(seconds)) * self.tick_hz))

    def ticks_to_seconds(self, ticks: int) -> Fraction:
        return Fraction(int(ticks), self.tick_hz)

    def ticks_to_samples(self, ticks: int, sample_rate: int | None = None) -> int:
        rate = self.audio_rate if sample_rate is None else int(sample_rate)
        value = Fraction(int(ticks) * rate, self.tick_hz)
        return int(round(value))


@dataclass
class Project:
    path: Path
    root: Path
    raw: dict[str, Any]
    timebase: Timebase

    @property
    def project_id(self) -> str:
        return str(self.raw.get("project_id", "exhibit_project"))

    @property
    def fingerprint(self) -> str:
        return stable_json_hash(self.raw)

    def resolve(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.root / path)

    def clip(self, clip_id: str) -> dict[str, Any]:
        for clip in self.raw["clips"]:
            if clip["id"] == clip_id:
                return clip
        raise KeyError(f"unknown clip: {clip_id}")

    def terminal(self, terminal_id: str) -> dict[str, Any]:
        try:
            return self.raw["terminals"][terminal_id]
        except KeyError as exc:
            raise KeyError(f"unknown terminal: {terminal_id}") from exc


def load_project(path: str | Path) -> Project:
    project_path = Path(path).resolve()
    raw = read_json(project_path)
    tb = raw["timebase"]
    timebase = Timebase(
        tick_hz=int(tb["tick_hz"]),
        target_fps_num=int(tb["target_fps"][0]),
        target_fps_den=int(tb["target_fps"][1]),
        audio_rate=int(tb["audio_rate"]),
        sync_tolerance_ms=float(raw.get("sync_tolerance_ms", 20.0)),
    )
    if timebase.tick_hz % timebase.target_fps_num:
        raise ValueError("integer timebase must be divisible by target frame rate")
    _validate_project(raw)
    return Project(project_path, project_path.parent, raw, timebase)


def _validate_project(raw: dict[str, Any]) -> None:
    required = ["timebase", "stages", "clips", "audio", "terminals"]
    missing = [key for key in required if key not in raw]
    if missing:
        raise ValueError(f"project missing keys: {missing}")

    clip_ids = [clip["id"] for clip in raw["clips"]]
    if len(clip_ids) != len(set(clip_ids)):
        raise ValueError("duplicate clip id")

    stage_ids = [stage["id"] for stage in raw["stages"]]
    if len(stage_ids) != len(set(stage_ids)):
        raise ValueError("duplicate stage id")

    ordered = sorted(raw["stages"], key=lambda item: float(item["start_s"]))
    previous_end = 0.0
    for stage in ordered:
        start = float(stage["start_s"])
        end = float(stage["end_s"])
        if end <= start:
            raise ValueError(f"invalid stage interval: {stage['id']}")
        if abs(start - previous_end) > 1e-9:
            raise ValueError(f"stage timeline is not contiguous at {stage['id']}")
        previous_end = end
        if stage["clip_id"] not in clip_ids:
            raise ValueError(f"unknown clip {stage['clip_id']} in {stage['id']}")
        marker_offset = float(stage.get("marker_offset_s", 1.0))
        if marker_offset < 0 or marker_offset >= end - start:
            raise ValueError(f"marker outside stage {stage['id']}")

    for terminal_id, terminal in raw["terminals"].items():
        for key in ("width", "height", "channels", "audio_rate", "budget_kbps"):
            if key not in terminal:
                raise ValueError(f"terminal {terminal_id} missing {key}")
        if terminal["width"] % 2 or terminal["height"] % 2:
            raise ValueError(f"terminal {terminal_id} dimensions must be even for yuv420p")

