from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Camera:
    """Description of the observation viewport.

    ``sea_side`` is the side of the shoreline occupied by water.  It accepts
    ``top``, ``bottom``, ``left`` or ``right`` (Chinese aliases are normalised
    by the parser).
    """

    width: int
    height: int
    sea_side: str = "top"
    focal_px: float | None = None
    gsd_m_per_px: float | None = None
    heading_deg: float = 0.0
    pitch_deg: float = 0.0
    position: tuple[float, float, float] | None = None
    fov_deg: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "width_px": self.width,
            "height_px": self.height,
            "sea_side": self.sea_side,
            "focal_px": self.focal_px,
            "gsd_m_per_px": self.gsd_m_per_px,
            "heading_deg": self.heading_deg,
            "pitch_deg": self.pitch_deg,
            "position": list(self.position) if self.position else None,
            "fov_deg": self.fov_deg,
        }


@dataclass
class MotionSpec:
    text: str
    direction: str = "right"
    pan_px: float = 0.0
    frames: int = 90
    fps: float = 30.0
    pitch_start_deg: float = 0.0
    pitch_end_deg: float = 0.0
    pitch_px: float = 0.0
    duration_s: float | None = None
    translation_unit: str = "px"
    parse_notes: list[str] = field(default_factory=list)

    @property
    def pan_vector(self) -> tuple[float, float]:
        direction = self.direction
        if direction in {"right", "右", "向右", "east"}:
            return (self.pan_px, 0.0)
        if direction in {"left", "左", "向左", "west"}:
            return (-self.pan_px, 0.0)
        if direction in {"up", "上", "向上", "north"}:
            return (0.0, -self.pan_px)
        if direction in {"down", "下", "向下", "south"}:
            return (0.0, self.pan_px)
        if direction in {"right_up", "up_right", "右上", "向右上"}:
            value = self.pan_px / (2.0**0.5)
            return (value, -value)
        if direction in {"right_down", "down_right", "右下", "向右下"}:
            value = self.pan_px / (2.0**0.5)
            return (value, value)
        if direction in {"left_up", "up_left", "左上", "向左上"}:
            value = self.pan_px / (2.0**0.5)
            return (-value, -value)
        if direction in {"left_down", "down_left", "左下", "向左下"}:
            value = self.pan_px / (2.0**0.5)
            return (-value, value)
        return (self.pan_px, 0.0)

    @property
    def pitch_sign(self) -> int:
        delta = self.pitch_end_deg - self.pitch_start_deg
        if delta > 1e-9:
            return 1
        if delta < -1e-9:
            return -1
        return 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "direction": self.direction,
            "pan_px": self.pan_px,
            "frames": self.frames,
            "fps": self.fps,
            "pitch_start_deg": self.pitch_start_deg,
            "pitch_end_deg": self.pitch_end_deg,
            "pitch_px": self.pitch_px,
            "duration_s": self.duration_s,
            "translation_unit": self.translation_unit,
            "parse_notes": list(self.parse_notes),
        }


@dataclass
class ControlPoint:
    point_id: str
    x: float
    y: float

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.point_id, "x": float(self.x), "y": float(self.y)}


@dataclass
class SketchSpec:
    path: Path | None = None
    bbox: tuple[float, float, float, float] | None = None
    legend: dict[str, str] = field(default_factory=dict)
    shoreline_extension: list[ControlPoint] = field(default_factory=list)
    regions: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class SequenceSpec:
    sequence_id: str
    segment_id: str
    year: int | str
    image_path: Path
    camera: Camera
    motion: MotionSpec
    control_points: list[ControlPoint]
    sketch: SketchSpec | None = None
    title: str = ""
    output_format: str | None = None
    source_manifest: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "sequence_id": self.sequence_id,
            "segment_id": self.segment_id,
            "year": self.year,
            "image_path": str(self.image_path),
            "camera": self.camera.as_dict(),
            "motion": self.motion.as_dict(),
            "control_points": [point.as_dict() for point in self.control_points],
            "sketch": (
                {
                    "path": str(self.sketch.path) if self.sketch.path else None,
                    "bbox": list(self.sketch.bbox) if self.sketch.bbox else None,
                    "legend": self.sketch.legend,
                }
                if self.sketch
                else None
            ),
            "title": self.title,
            "output_format": self.output_format,
        }
