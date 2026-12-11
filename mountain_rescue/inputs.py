from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
DEFAULT_FOV = 90.0
DEFAULT_PITCH_MIN = -15.0
DEFAULT_PITCH_MAX = 35.0


def _first(raw: dict[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if name in raw and raw[name] is not None:
            return raw[name]
    return default


def _number(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def wrap_deg(angle: float) -> float:
    return angle % 360.0


def angle_delta(target: float, center: float) -> float:
    """Signed shortest angular difference target-center in degrees."""
    return (target - center + 180.0) % 360.0 - 180.0


@dataclass(slots=True)
class Point:
    lat: float
    lon: float
    elevation_m: float = 0.0


@dataclass(slots=True)
class FrameSpec:
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    horizontal_fov_deg: float = DEFAULT_FOV
    declared: bool = False


@dataclass(slots=True)
class TerrainSegment:
    segment_id: str
    azimuth_start_deg: float
    azimuth_end_deg: float
    heights_m: list[float]
    slope_aspects: list[str]
    pitch_min_deg: float = DEFAULT_PITCH_MIN
    pitch_max_deg: float = DEFAULT_PITCH_MAX
    version: str = "unknown"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def span_deg(self) -> float:
        end = self.azimuth_end_deg
        start = self.azimuth_start_deg
        if end <= start:
            end += 360.0
        return end - start

    @property
    def center_deg(self) -> float:
        return wrap_deg(self.azimuth_start_deg + self.span_deg / 2.0)


@dataclass(slots=True)
class Landmark:
    landmark_id: str
    name: str
    lat: float | None
    lon: float | None
    elevation_m: float | None
    visibility: str
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def valid_coordinates(self) -> bool:
        return (
            self.lat is not None
            and self.lon is not None
            and math.isfinite(self.lat)
            and math.isfinite(self.lon)
            and -90.0 <= self.lat <= 90.0
            and -180.0 <= self.lon <= 180.0
        )


@dataclass(slots=True)
class Direction:
    direction_id: str
    reported_index: int
    azimuth_deg: float
    raw_azimuth: float
    pitch_deg: float
    pitch_band: str
    environment_text: str
    captured_at: str
    crs: str
    frame: FrameSpec
    landmark_visibility: dict[str, str]
    raw: dict[str, Any] = field(default_factory=dict)
    sequence_issue: dict[str, Any] | None = None


@dataclass(slots=True)
class Task:
    task_id: str
    rescue_summary: str
    rescue_point: Point
    observer: Point
    terrain_segments: list[TerrainSegment]
    terrain_version: str
    landmarks: list[Landmark]
    landmarks_version: str
    directions: list[Direction]
    crs: str = "WGS84"
    raw: dict[str, Any] = field(default_factory=dict)


def _parse_point(raw: Any, default_elevation: float = 0.0) -> Point:
    if not isinstance(raw, dict):
        return Point(0.0, 0.0, default_elevation)
    lat = _number(_first(raw, ("lat", "latitude", "lat_deg")), 0.0) or 0.0
    lon = _number(_first(raw, ("lon", "lng", "longitude", "lon_deg")), 0.0) or 0.0
    elev = _number(
        _first(raw, ("elevation_m", "elevation", "altitude_m", "altitude", "elev_m")),
        default_elevation,
    )
    return Point(lat, lon, elev or 0.0)


def _parse_frame(raw_direction: dict[str, Any]) -> FrameSpec:
    raw = raw_direction.get("frame") or raw_direction.get("frame_declaration")
    declared = isinstance(raw, dict)
    if not isinstance(raw, dict):
        raw = raw_direction
    width = int(
        _number(
            _first(raw, ("width_px", "width", "frame_width_px", "image_width_px")),
            DEFAULT_WIDTH,
        )
        or DEFAULT_WIDTH
    )
    height = int(
        _number(
            _first(raw, ("height_px", "height", "frame_height_px", "image_height_px")),
            DEFAULT_HEIGHT,
        )
        or DEFAULT_HEIGHT
    )
    fov = _number(
        _first(
            raw,
            (
                "horizontal_fov_deg",
                "hfov_deg",
                "fov_deg",
                "field_of_view_deg",
            ),
        ),
        DEFAULT_FOV,
    )
    width = max(64, min(width, 8192))
    height = max(64, min(height, 8192))
    fov = max(5.0, min(fov or DEFAULT_FOV, 180.0))
    return FrameSpec(width, height, fov, declared)


def _parse_pitch(raw_direction: dict[str, Any]) -> tuple[float, str]:
    band = _text(
        _first(raw_direction, ("pitch_band", "pitch_level", "tilt_band", "pitch档")),
        "",
    ).strip()
    value = _number(
        _first(
            raw_direction,
            (
                "pitch_deg",
                "pitch",
                "elevation_angle_deg",
                "tilt_deg",
                "pitch_degrees",
            ),
        )
    )
    if value is not None:
        return value, band
    lowered = band.lower()
    if lowered in {"low", "down", "低", "下俯"}:
        return -10.0, band
    if lowered in {"high", "up", "高", "上仰"}:
        return 20.0, band
    return 0.0, band


def _parse_terrain_segment(raw: dict[str, Any], index: int, version: str) -> TerrainSegment:
    start = _number(
        _first(raw, ("azimuth_start_deg", "start_azimuth_deg", "az_start", "start_deg")),
        0.0,
    )
    end = _number(
        _first(raw, ("azimuth_end_deg", "end_azimuth_deg", "az_end", "end_deg")),
        (start or 0.0) + 1.0,
    )
    heights_raw = _first(
        raw,
        (
            "heights_m",
            "heights",
            "elevation_profile_m",
            "elevation_profile",
            "terrain_heights",
        ),
        [],
    )
    aspects_raw = _first(
        raw, ("slope_aspects", "aspects", "slope_aspect", "aspect"), []
    )
    if not isinstance(heights_raw, list):
        heights_raw = [heights_raw]
    if not isinstance(aspects_raw, list):
        aspects_raw = [aspects_raw] * max(1, len(heights_raw))
    heights: list[float] = []
    for value in heights_raw:
        number = _number(value, 0.0)
        heights.append(float(number or 0.0))
    if len(heights) < 2:
        heights = [heights[0] if heights else 0.0, heights[0] if heights else 0.0]
    aspects = [_text(value, "") for value in aspects_raw]
    if len(aspects) < len(heights):
        aspects.extend([""] * (len(heights) - len(aspects)))
    pitch_min = _number(
        _first(raw, ("pitch_min_deg", "pitch_coverage_min_deg", "min_pitch_deg")),
        DEFAULT_PITCH_MIN,
    )
    pitch_max = _number(
        _first(raw, ("pitch_max_deg", "pitch_coverage_max_deg", "max_pitch_deg")),
        DEFAULT_PITCH_MAX,
    )
    segment_id = _text(
        _first(raw, ("segment_id", "id", "terrain_segment_id")),
        f"T{index:03d}",
    )
    return TerrainSegment(
        segment_id=segment_id,
        azimuth_start_deg=wrap_deg(start or 0.0),
        azimuth_end_deg=wrap_deg(end or 0.0),
        heights_m=heights,
        slope_aspects=aspects,
        pitch_min_deg=pitch_min if pitch_min is not None else DEFAULT_PITCH_MIN,
        pitch_max_deg=pitch_max if pitch_max is not None else DEFAULT_PITCH_MAX,
        version=version,
        raw=raw,
    )


def _parse_landmark(raw: dict[str, Any], index: int) -> Landmark:
    lat = _number(_first(raw, ("lat", "latitude", "lat_deg")))
    lon = _number(_first(raw, ("lon", "lng", "longitude", "lon_deg")))
    elevation = _number(
        _first(raw, ("elevation_m", "elevation", "altitude_m", "altitude", "elev_m"))
    )
    landmark_id = _text(
        _first(raw, ("landmark_id", "id", "identifier")), f"L{index + 1:03d}"
    )
    visibility = _text(
        _first(
            raw,
            (
                "visibility",
                "visibility_description",
                "visibility_desc",
                "visible_description",
            ),
        ),
        "",
    ).strip()
    return Landmark(
        landmark_id=landmark_id,
        name=_text(_first(raw, ("name", "label")), landmark_id),
        lat=lat,
        lon=lon,
        elevation_m=elevation,
        visibility=visibility,
        raw=raw,
    )


def _parse_direction(raw: dict[str, Any], index: int) -> Direction:
    raw_azimuth = _number(
        _first(
            raw,
            (
                "azimuth_deg",
                "azimuth",
                "heading_deg",
                "heading",
                "bearing_deg",
            ),
        ),
        0.0,
    )
    raw_azimuth = raw_azimuth or 0.0
    pitch, band = _parse_pitch(raw)
    visibility_raw = _first(
        raw,
        (
            "landmark_visibility",
            "visible_landmarks",
            "visible_landmark_ids",
            "landmark_ids",
        ),
        {},
    )
    if visibility_raw is None:
        visibility_raw = {}
    visibility: dict[str, str] = {}
    if isinstance(visibility_raw, dict):
        visibility = {
            _text(key): _text(value).strip() for key, value in visibility_raw.items()
        }
    elif isinstance(visibility_raw, list):
        for item in visibility_raw:
            if isinstance(item, dict):
                key = _text(_first(item, ("landmark_id", "id"), ""))
                value = _text(_first(item, ("visibility", "description"), ""))
                if key:
                    visibility[key] = value
            else:
                key = _text(item)
                if key:
                    visibility[key] = ""
    return Direction(
        direction_id=_text(
            _first(raw, ("direction_id", "id", "frame_id")), f"D{index + 1:03d}"
        ),
        reported_index=index,
        azimuth_deg=wrap_deg(raw_azimuth),
        raw_azimuth=raw_azimuth,
        pitch_deg=pitch,
        pitch_band=band,
        environment_text=_text(
            _first(
                raw,
                (
                    "environment_text",
                    "environment_description",
                    "description",
                    "text",
                ),
            ),
            "",
        ),
        captured_at=_text(
            _first(raw, ("captured_at", "capture_time", "timestamp", "time")), ""
        ),
        crs=_text(_first(raw, ("crs", "coordinate_system", "srs")), "WGS84"),
        frame=_parse_frame(raw),
        landmark_visibility=visibility,
        raw=raw,
    )


def _parse_task(raw: dict[str, Any], index: int) -> Task:
    task_id = _text(_first(raw, ("task_id", "id", "mission_id")), f"M{index + 1:03d}")
    rescue_raw = raw.get("rescue") or raw.get("sos") or {}
    rescue_summary = _text(
        _first(
            rescue_raw if isinstance(rescue_raw, dict) else {},
            ("summary", "content", "text", "description"),
        )
        or _first(raw, ("rescue_summary", "sos_summary", "summary"), ""),
        "",
    )
    rescue_point_raw = (
        _first(rescue_raw if isinstance(rescue_raw, dict) else {}, ("point", "position", "coordinate"))
        or raw.get("rescue_point")
        or raw.get("sos_point")
        or {}
    )
    rescue_point = _parse_point(rescue_point_raw)
    observer_raw = raw.get("observer") or raw.get("camera") or raw.get("viewpoint") or rescue_point_raw
    observer = _parse_point(observer_raw, rescue_point.elevation_m)

    terrain_raw = raw.get("terrain") or raw.get("terrain_summary") or {}
    if not isinstance(terrain_raw, dict):
        terrain_raw = {}
    terrain_version = _text(
        _first(terrain_raw, ("version", "terrain_version", "dataset_version"))
        or _first(raw, ("terrain_version",), "terrain-unknown"),
        "terrain-unknown",
    )
    segments_raw = (
        _first(terrain_raw, ("segments", "sections", "azimuth_segments", "profiles"), [])
        or raw.get("terrain_segments")
        or []
    )
    if not isinstance(segments_raw, list):
        segments_raw = [segments_raw]
    segments = [
        _parse_terrain_segment(segment, segment_index, terrain_version)
        for segment_index, segment in enumerate(segments_raw)
        if isinstance(segment, dict)
    ]
    segment_version = _first(terrain_raw, ("segment_version", "version"), None)
    if segment_version:
        for segment in segments:
            segment.version = _text(segment_version)

    landmarks_raw = raw.get("landmarks") or raw.get("landmark_list") or {}
    landmarks_version = "landmarks-unknown"
    if isinstance(landmarks_raw, dict):
        landmarks_version = _text(
            _first(landmarks_raw, ("version", "landmark_version", "dataset_version")),
            "landmarks-unknown",
        )
        landmark_items = (
            _first(landmarks_raw, ("items", "landmarks", "list"), [])
            or []
        )
    else:
        landmark_items = landmarks_raw
    if not isinstance(landmark_items, list):
        landmark_items = [landmark_items]
    landmarks = [
        _parse_landmark(item, landmark_index)
        for landmark_index, item in enumerate(landmark_items)
        if isinstance(item, dict)
    ]

    directions_raw = raw.get("directions") or raw.get("headings") or raw.get("frames") or []
    if not isinstance(directions_raw, list):
        directions_raw = [directions_raw]
    directions = [
        _parse_direction(item, direction_index)
        for direction_index, item in enumerate(directions_raw)
        if isinstance(item, dict)
    ]
    _mark_sequence_issues(directions)

    return Task(
        task_id=task_id,
        rescue_summary=rescue_summary,
        rescue_point=rescue_point,
        observer=observer,
        terrain_segments=segments,
        terrain_version=terrain_version,
        landmarks=landmarks,
        landmarks_version=landmarks_version,
        directions=directions,
        crs=_text(_first(raw, ("crs", "coordinate_system", "srs")), "WGS84"),
        raw=raw,
    )


def _mark_sequence_issues(directions: list[Direction]) -> None:
    seen: dict[float, int] = {}
    previous_azimuth: float | None = None
    previous_index: int | None = None
    for direction in directions:
        key = round(direction.azimuth_deg, 6)
        if key in seen:
            direction.sequence_issue = {
                "kind": "duplicate_azimuth",
                "reported_index": direction.reported_index,
                "first_reported_index": seen[key],
                "azimuth_deg": direction.azimuth_deg,
            }
        elif previous_azimuth is not None and direction.azimuth_deg < previous_azimuth:
            direction.sequence_issue = {
                "kind": "out_of_order",
                "reported_index": direction.reported_index,
                "previous_reported_index": previous_index,
                "azimuth_deg": direction.azimuth_deg,
                "previous_azimuth_deg": previous_azimuth,
            }
        else:
            seen[key] = direction.reported_index
        previous_azimuth = direction.azimuth_deg
        previous_index = direction.reported_index


def _extract_tasks(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        result: list[dict[str, Any]] = []
        for item in document:
            result.extend(_extract_tasks(item))
        return result
    if not isinstance(document, dict):
        return []
    if isinstance(document.get("tasks"), list):
        result = []
        for item in document["tasks"]:
            result.extend(_extract_tasks(item))
        return result
    if "task" in document and isinstance(document["task"], dict):
        return _extract_tasks(document["task"])
    return [document]


def load_tasks(path: str | Path) -> list[Task]:
    source = Path(path)
    files: list[Path]
    if source.is_dir():
        files = sorted(
            item
            for item in source.iterdir()
            if item.is_file() and item.suffix.lower() in {".json", ".geojson"}
        )
    else:
        files = [source]
    raw_tasks: list[dict[str, Any]] = []
    for file_path in files:
        with file_path.open("r", encoding="utf-8") as handle:
            raw_tasks.extend(_extract_tasks(json.load(handle)))
    tasks = [_parse_task(raw, index) for index, raw in enumerate(raw_tasks)]
    if not tasks:
        raise ValueError(f"no tasks found in {source}")
    return tasks


def task_warnings(task: Task) -> list[str]:
    warnings: list[str] = []
    if not 3 <= len(task.directions) <= 36:
        warnings.append(
            f"task {task.task_id}: direction count {len(task.directions)} outside 8..36"
        )
    if len(task.directions) < 8:
        warnings.append(f"task {task.task_id}: fewer than 8 directions")
    if not task.terrain_segments:
        warnings.append(f"task {task.task_id}: no terrain segments")
    if not task.landmarks:
        warnings.append(f"task {task.task_id}: no landmarks")
    return warnings
