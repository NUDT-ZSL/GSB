"""In-memory representation of a studio packaging project.

The project description is plain JSON-friendly data produced by the
deterministic sample generator (or hand-authored).  Dataclasses give the
rendering kernel typed, immutable-ish inputs while ``to_dict``/``from_dict``
keep checkpoints and reports straightforward to serialize.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass(frozen=True)
class Segment:
    type: str
    to: tuple[float, float]
    control1: tuple[float, float] | None = None
    control2: tuple[float, float] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Segment":
        return cls(
            type=data["type"],
            to=tuple(data["to"]),
            control1=tuple(data["control1"]) if data.get("control1") else None,
            control2=tuple(data["control2"]) if data.get("control2") else None,
        )


@dataclass(frozen=True)
class Contour:
    role: str  # "outer" or "hole"
    orientation_hint: str  # "cw" or "ccw"; validated at rasterization time
    segments: tuple[Segment, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Contour":
        return cls(
            role=data["role"],
            orientation_hint=data.get("orientation_hint", "cw"),
            segments=tuple(Segment.from_dict(s) for s in data["segments"]),
        )


@dataclass(frozen=True)
class PathElement:
    id: str
    kind: str  # "card" or "bar"
    z: int
    fill: tuple[int, int, int, int]
    fill_rule: str  # "nonzero" or "evenodd"
    contours: tuple[Contour, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PathElement":
        return cls(
            id=data["id"],
            kind=data["kind"],
            z=data["z"],
            fill=tuple(data["fill"]),
            fill_rule=data.get("fill_rule", "nonzero"),
            contours=tuple(Contour.from_dict(c) for c in data["contours"]),
        )


@dataclass(frozen=True)
class TextSpec:
    id: str
    lang: str
    text: str
    font_size: int
    origin: tuple[float, float]
    color: tuple[int, int, int, int]
    bar_id: str
    direction: str = "ltr"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TextSpec":
        return cls(
            id=data["id"],
            lang=data["lang"],
            text=data["text"],
            font_size=int(data["font_size"]),
            origin=tuple(data["origin"]),
            color=tuple(data["color"]),
            bar_id=data["bar_id"],
            direction=data.get("direction", "ltr"),
        )


@dataclass(frozen=True)
class Octave:
    index: int
    frequency: float
    amplitude: float
    noise: str  # "gradient" or "value"
    region: tuple[float, float, float, float] | None  # x, y, w, h or None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Octave":
        region = data.get("region")
        return cls(
            index=int(data["index"]),
            frequency=float(data["frequency"]),
            amplitude=float(data["amplitude"]),
            noise=data.get("noise", "gradient"),
            region=tuple(region) if region else None,
        )


@dataclass(frozen=True)
class Skin:
    version: int
    pattern_seed: int
    palette: dict[str, tuple[int, ...]]
    gradient: dict[str, float]
    octaves: tuple[Octave, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Skin":
        palette = {name: tuple(channels) for name, channels
                   in data["palette"].items()}
        return cls(
            version=int(data["version"]),
            pattern_seed=int(data["pattern_seed"]),
            palette=palette,
            gradient=dict(data["gradient"]),
            octaves=tuple(Octave.from_dict(o) for o in data["octaves"]),
        )


@dataclass(frozen=True)
class FrameSpec:
    width: int
    height: int
    frame_count: int
    tile_w: int
    tile_h: int
    safe_area: tuple[int, int, int, int]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FrameSpec":
        return cls(
            width=int(data["width"]),
            height=int(data["height"]),
            frame_count=int(data["frame_count"]),
            tile_w=int(data["tile_w"]),
            tile_h=int(data["tile_h"]),
            safe_area=tuple(data["safe_area"]),
        )


@dataclass(frozen=True)
class Revision:
    id: str
    kind: str  # "skin" or "path"
    baseline: int
    frame: int
    target: dict[str, Any] = field(default_factory=dict)
    element_id: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Revision":
        return cls(
            id=data["id"],
            kind=data["kind"],
            baseline=int(data["baseline"]),
            frame=int(data.get("frame", 0)),
            target=dict(data.get("target", {})),
            element_id=data.get("element_id"),
        )


@dataclass
class Project:
    name: str
    master_seed: int
    frame: FrameSpec
    skin: Skin
    paths: tuple[PathElement, ...]
    texts: tuple[TextSpec, ...]
    revisions: tuple[Revision, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        return cls(
            name=data["name"],
            master_seed=int(data["master_seed"]),
            frame=FrameSpec.from_dict(data["frame"]),
            skin=Skin.from_dict(data["skin"]),
            paths=tuple(PathElement.from_dict(p) for p in data["paths"]),
            texts=tuple(TextSpec.from_dict(t) for t in data["texts"]),
            revisions=tuple(Revision.from_dict(r)
                            for r in data.get("revisions", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def element(self, element_id: str) -> PathElement | None:
        for path in self.paths:
            if path.id == element_id:
                return path
        return None

    def tile_grid(self) -> tuple[int, int]:
        cols = (self.frame.width + self.frame.tile_w - 1) // self.frame.tile_w
        rows = (self.frame.height + self.frame.tile_h - 1) // self.frame.tile_h
        return cols, rows
