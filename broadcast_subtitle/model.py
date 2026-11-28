from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


@dataclass(frozen=True)
class Canvas:
    width: int = 1280
    height: int = 720

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("canvas dimensions must be positive")

    def to_dict(self) -> dict[str, int]:
        return {"width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Canvas":
        return cls(
            width=_require_int(data.get("width", 1280), "canvas.width"),
            height=_require_int(data.get("height", 720), "canvas.height"),
        )


@dataclass(frozen=True)
class Style:
    id: str
    font_family: str
    font_size: int
    line_height: float
    safe_area: tuple[int, int, int, int]
    alignment: str = "start"
    text_color: tuple[int, int, int, int] = (255, 255, 255, 255)
    outline_color: tuple[int, int, int, int] = (0, 0, 0, 230)
    outline_width: int = 2
    font_path: str | None = None
    direction: str = "auto"

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("style.id must not be empty")
        if self.font_size <= 0:
            raise ValueError("style.font_size must be positive")
        if self.line_height <= 0:
            raise ValueError("style.line_height must be positive")
        if len(self.safe_area) != 4 or self.safe_area[2] <= 0 or self.safe_area[3] <= 0:
            raise ValueError("style.safe_area must be [x, y, width, height] with positive size")
        if self.alignment not in {"start", "end", "left", "right", "center"}:
            raise ValueError(f"unsupported alignment: {self.alignment}")
        if self.direction not in {"auto", "ltr", "rtl", "start", "end"}:
            raise ValueError(f"unsupported direction: {self.direction}")
        object.__setattr__(self, "line_height", float(self.line_height))
        for name in ("text_color", "outline_color"):
            value = getattr(self, name)
            if len(value) != 4 or any(not 0 <= component <= 255 for component in value):
                raise ValueError(f"style.{name} must contain four 0..255 values")
        if self.outline_width < 0:
            raise ValueError("style.outline_width must not be negative")

    @property
    def content_width(self) -> int:
        return self.safe_area[2]

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "font_family": self.font_family,
            "font_size": self.font_size,
            "line_height": self.line_height,
            "safe_area": list(self.safe_area),
            "alignment": self.alignment,
            "text_color": list(self.text_color),
            "outline_color": list(self.outline_color),
            "outline_width": self.outline_width,
            "direction": self.direction,
        }
        if self.font_path is not None:
            result["font_path"] = self.font_path
        return result

    @classmethod
    def from_dict(cls, style_id: str, data: dict[str, Any]) -> "Style":
        def color(name: str, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
            raw = data.get(name, default)
            if not isinstance(raw, (list, tuple)) or len(raw) != 4:
                raise ValueError(f"style.{name} must have four components")
            return tuple(int(component) for component in raw)  # type: ignore[return-value]

        safe = data.get("safe_area")
        if not isinstance(safe, (list, tuple)) or len(safe) != 4:
            raise ValueError("style.safe_area must have four components")
        return cls(
            id=style_id,
            font_family=str(data.get("font_family", "DejaVu Sans")),
            font_size=_require_int(data.get("font_size", 40), "style.font_size"),
            line_height=float(data.get("line_height", 56)),
            safe_area=tuple(int(component) for component in safe),  # type: ignore[arg-type]
            alignment=str(data.get("alignment", "start")),
            text_color=color("text_color", (255, 255, 255, 255)),
            outline_color=color("outline_color", (0, 0, 0, 230)),
            outline_width=int(data.get("outline_width", 2)),
            font_path=data.get("font_path"),
            direction=str(data.get("direction", "auto")),
        )


@dataclass(frozen=True)
class Scene:
    id: str
    start_ms: int
    end_ms: int
    title: str

    def __post_init__(self) -> None:
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError(f"invalid scene interval for {self.id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "title": self.title,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Scene":
        return cls(
            id=str(data["id"]),
            start_ms=_require_int(data["start_ms"], "scene.start_ms"),
            end_ms=_require_int(data["end_ms"], "scene.end_ms"),
            title=str(data.get("title", "")),
        )


@dataclass(frozen=True)
class Voiceover:
    id: str
    start_ms: int
    end_ms: int
    scene_id: str
    speaker: str = ""

    def __post_init__(self) -> None:
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError(f"invalid voiceover interval for {self.id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "scene_id": self.scene_id,
            "speaker": self.speaker,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Voiceover":
        return cls(
            id=str(data["id"]),
            start_ms=_require_int(data["start_ms"], "voiceover.start_ms"),
            end_ms=_require_int(data["end_ms"], "voiceover.end_ms"),
            scene_id=str(data["scene_id"]),
            speaker=str(data.get("speaker", "")),
        )


@dataclass(frozen=True)
class SfxPoint:
    id: str
    time_ms: int
    name: str

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "time_ms": self.time_ms, "name": self.name}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SfxPoint":
        return cls(
            id=str(data["id"]),
            time_ms=_require_int(data["time_ms"], "sfx.time_ms"),
            name=str(data.get("name", "")),
        )


@dataclass(frozen=True)
class InsertSlot:
    id: str
    start_ms: int
    duration_ms: int
    label: str = ""
    active: bool = True

    def __post_init__(self) -> None:
        if self.start_ms < 0:
            raise ValueError(f"invalid insert start for {self.id}")
        if self.duration_ms <= 0:
            raise ValueError(f"invalid insert duration for {self.id}")

    @property
    def end_ms(self) -> int:
        return self.start_ms + self.duration_ms

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "start_ms": self.start_ms,
            "duration_ms": self.duration_ms,
            "label": self.label,
            "active": self.active,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InsertSlot":
        return cls(
            id=str(data["id"]),
            start_ms=_require_int(data["start_ms"], "insert.start_ms"),
            duration_ms=_require_int(data["duration_ms"], "insert.duration_ms"),
            label=str(data.get("label", "")),
            active=bool(data.get("active", True)),
        )


@dataclass(frozen=True)
class Subtitle:
    id: str
    start_ms: int
    end_ms: int
    text: str
    style_id: str
    language: str
    speaker: str = ""
    voiceover_id: str | None = None

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("subtitle.id must not be empty")
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError(f"invalid subtitle interval for {self.id}")
        if not self.text:
            raise ValueError(f"subtitle {self.id} has empty text")
        if not self.style_id:
            raise ValueError(f"subtitle {self.id} has no style")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def shifted(self, delta_ms: int) -> "Subtitle":
        return Subtitle(
            id=self.id,
            start_ms=max(0, self.start_ms + delta_ms),
            end_ms=max(0, self.end_ms + delta_ms),
            text=self.text,
            style_id=self.style_id,
            language=self.language,
            speaker=self.speaker,
            voiceover_id=self.voiceover_id,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "text": self.text,
            "style_id": self.style_id,
            "speaker": self.speaker,
        }
        if self.voiceover_id is not None:
            data["voiceover_id"] = self.voiceover_id
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any], language: str) -> "Subtitle":
        return cls(
            id=str(data["id"]),
            start_ms=_require_int(data["start_ms"], "subtitle.start_ms"),
            end_ms=_require_int(data["end_ms"], "subtitle.end_ms"),
            text=str(data["text"]),
            style_id=str(data["style_id"]),
            language=language,
            speaker=str(data.get("speaker", "")),
            voiceover_id=data.get("voiceover_id"),
        )


@dataclass(frozen=True)
class VersionTrack:
    language: str
    label: str
    subtitles: tuple[Subtitle, ...]

    def __post_init__(self) -> None:
        ids = [subtitle.id for subtitle in self.subtitles]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate subtitle ids in version {self.language}")

    def by_id(self) -> dict[str, Subtitle]:
        return {subtitle.id: subtitle for subtitle in self.subtitles}

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "subtitles": [subtitle.to_dict() for subtitle in self.subtitles],
        }

    @classmethod
    def from_dict(cls, language: str, data: dict[str, Any]) -> "VersionTrack":
        return cls(
            language=language,
            label=str(data.get("label", language)),
            subtitles=tuple(
                Subtitle.from_dict(item, language) for item in data.get("subtitles", [])
            ),
        )


@dataclass
class Project:
    name: str
    seed: int
    duration_ms: int
    canvas: Canvas
    scenes: tuple[Scene, ...]
    voiceovers: tuple[Voiceover, ...]
    sfx_points: tuple[SfxPoint, ...]
    inserts: tuple[InsertSlot, ...]
    styles: dict[str, Style]
    versions: dict[str, VersionTrack]
    active_version: str
    changes: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.duration_ms <= 0:
            raise ValueError("project.duration_ms must be positive")
        if self.active_version not in self.versions:
            raise ValueError(f"unknown active version: {self.active_version}")
        for language, track in self.versions.items():
            for subtitle in track.subtitles:
                if subtitle.style_id not in self.styles:
                    raise ValueError(
                        f"subtitle {subtitle.id} in version {language} refers to "
                        f"unknown style {subtitle.style_id}"
                    )
        insert_ids = [insert.id for insert in self.inserts]
        if len(insert_ids) != len(set(insert_ids)):
            raise ValueError("duplicate insert slot ids")
        active_inserts = [insert for insert in self.inserts if insert.active]
        ordered = sorted(active_inserts, key=lambda item: (item.start_ms, item.id))
        for previous, current in zip(ordered, ordered[1:]):
            if current.start_ms < previous.end_ms:
                raise ValueError(
                    f"insert slots {previous.id} and {current.id} overlap"
                )

    def subtitles(self, language: str | None = None) -> tuple[Subtitle, ...]:
        track = self.versions[language or self.active_version]
        return track.subtitles

    def style_for(self, subtitle: Subtitle) -> Style:
        return self.styles[subtitle.style_id]

    def active_inserts(self) -> tuple[InsertSlot, ...]:
        return tuple(
            sorted(
                (insert for insert in self.inserts if insert.active),
                key=lambda item: (item.start_ms, item.id),
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "seed": self.seed,
            "duration_ms": self.duration_ms,
            "canvas": self.canvas.to_dict(),
            "timeline": {
                "scenes": [scene.to_dict() for scene in self.scenes],
                "voiceovers": [voiceover.to_dict() for voiceover in self.voiceovers],
                "sfx_points": [point.to_dict() for point in self.sfx_points],
                "inserts": [insert.to_dict() for insert in self.inserts],
            },
            "styles": {
                style_id: style.to_dict() for style_id, style in sorted(self.styles.items())
            },
            "versions": {
                language: track.to_dict()
                for language, track in sorted(self.versions.items())
            },
            "schedule": {"active_version": self.active_version},
            "changes": list(self.changes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        timeline = data.get("timeline", {})
        styles = {
            str(style_id): Style.from_dict(str(style_id), style)
            for style_id, style in data.get("styles", {}).items()
        }
        versions = {
            str(language): VersionTrack.from_dict(str(language), track)
            for language, track in data.get("versions", {}).items()
        }
        return cls(
            name=str(data.get("name", "broadcast")),
            seed=_require_int(data.get("seed", 0), "project.seed"),
            duration_ms=_require_int(data.get("duration_ms", 0), "project.duration_ms"),
            canvas=Canvas.from_dict(data.get("canvas", {})),
            scenes=tuple(Scene.from_dict(item) for item in timeline.get("scenes", [])),
            voiceovers=tuple(
                Voiceover.from_dict(item) for item in timeline.get("voiceovers", [])
            ),
            sfx_points=tuple(
                SfxPoint.from_dict(item) for item in timeline.get("sfx_points", [])
            ),
            inserts=tuple(
                InsertSlot.from_dict(item) for item in timeline.get("inserts", [])
            ),
            styles=styles,
            versions=versions,
            active_version=str(
                data.get("schedule", {}).get(
                    "active_version", next(iter(versions), "ar")
                )
            ),
            changes=tuple(data.get("changes", [])),
            schema_version=_require_int(data.get("schema_version", 1), "schema_version"),
        )


def load_project(path: str | Path) -> Project:
    with Path(path).open("r", encoding="utf-8") as handle:
        return Project.from_dict(json.load(handle))


def save_project(project: Project, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(project.to_dict(), handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def format_timecode(milliseconds: int, show_hours: bool = True) -> str:
    milliseconds = max(0, int(milliseconds))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    if show_hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def iter_all_subtitles(project: Project) -> Iterable[Subtitle]:
    for language in sorted(project.versions):
        yield from project.versions[language].subtitles
