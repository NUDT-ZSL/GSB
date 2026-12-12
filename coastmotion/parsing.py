from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable

from .model import Camera, ControlPoint, MotionSpec, SequenceSpec, SketchSpec


class InputError(ValueError):
    """Raised when a local input bundle cannot be interpreted."""


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
_MANIFEST_NAMES = ("batch.json", "manifest.json", "input.json", "sequences.json")


def _as_number(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("，", ",")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    if not match:
        return default
    return float(match.group(0))


def _as_int(value: Any, default: int | None = None) -> int | None:
    number = _as_number(value, None)
    if number is None:
        return default
    return int(round(number))


def _first(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def _resolve_path(value: Any, base: Path | None) -> Path | None:
    if value in (None, ""):
        return None
    path = Path(str(value)).expanduser()
    if not path.is_absolute() and base is not None:
        path = base / path
    return path


def _normalise_sea_side(value: Any) -> str:
    text = str(value or "top").strip().lower()
    aliases = {
        "上": "top",
        "上方": "top",
        "海在上": "top",
        "下": "bottom",
        "下方": "bottom",
        "海在下": "bottom",
        "左": "left",
        "左侧": "left",
        "海在左": "left",
        "右": "right",
        "右侧": "right",
        "海在右": "right",
        "north": "top",
        "south": "bottom",
        "west": "left",
        "east": "right",
    }
    return aliases.get(text, text if text in {"top", "bottom", "left", "right"} else "top")


_DIRECTION_PATTERNS: list[tuple[str, str]] = [
    ("right_up", r"向右上|右上方|右上|up[\s_-]*right|right[\s_-]*up"),
    ("right_down", r"向右下|右下方|右下|down[\s_-]*right|right[\s_-]*down"),
    ("left_up", r"向左上|左上方|左上|up[\s_-]*left|left[\s_-]*up"),
    ("left_down", r"向左下|左下方|左下|down[\s_-]*left|left[\s_-]*down"),
    ("right", r"向右|右移|右平移|右侧|右摇|pan[\s_-]*right|move[\s_-]*right|\bright\b"),
    ("left", r"向左|左移|左平移|左侧|左摇|pan[\s_-]*left|move[\s_-]*left|\bleft\b"),
    ("up", r"向上|上移|上平移|上摇|pan[\s_-]*up|tilt[\s_-]*up|\bup\b"),
    ("down", r"向下|下移|下平移|下摇|pan[\s_-]*down|tilt[\s_-]*down|\bdown\b"),
]


def _looks_chinese_int(text: str) -> int | None:
    match = re.search(r"([零一二两三四五六七八九十百]+)\s*帧", text)
    if not match:
        return None
    raw = match.group(1)
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    total = 0
    current = 0
    for char in raw:
        if char in digits:
            current = digits[char]
        elif char == "十":
            total += (current or 1) * 10
            current = 0
        elif char == "百":
            total += (current or 1) * 100
            current = 0
        else:
            return None
    return total + current


def parse_motion(text: str, overrides: dict[str, Any] | None = None, camera: Camera | None = None) -> MotionSpec:
    """Parse a Chinese/English camera-motion sentence.

    Explicit structured overrides win over the sentence when both are present.
    The parser is deliberately permissive: prose can mix duration, fps, frame
    count, pan amount and pitch in any order.
    """

    overrides = dict(overrides or {})
    text = str(text or overrides.get("text", "") or "")
    notes: list[str] = []

    direction = str(_first(overrides, "direction", "pan_direction", "move_direction", default="")).strip().lower()
    if not direction:
        for candidate, pattern in _DIRECTION_PATTERNS:
            if re.search(pattern, text, flags=re.IGNORECASE):
                direction = candidate
                break
    if not direction:
        direction = "right"
        notes.append("运镜方向未明示，按向右平移处理")
    direction = {
        "右": "right",
        "左": "left",
        "上": "up",
        "下": "down",
        "右上": "right_up",
        "右下": "right_down",
        "左上": "left_up",
        "左下": "left_down",
    }.get(direction, direction)

    frames = _as_int(_first(overrides, "frames", "frame_count", "num_frames", "n_frames", default=None))
    if frames is None:
        frames = _looks_chinese_int(text)
    if frames is None:
        match = re.search(r"(\d{1,4})\s*(?:帧|frames?|frm)", text, flags=re.IGNORECASE)
        if match:
            frames = int(match.group(1))
    if frames is None:
        frames = 90
        notes.append("帧数未明示，采用 90 帧")

    fps = _as_number(_first(overrides, "fps", "frame_rate", "frame_rate_fps", default=None))
    if fps is None:
        match = re.search(r"(\d+(?:\.\d+)?)\s*(?:fps|帧/秒|帧每秒|frames?/s|hz)", text, flags=re.IGNORECASE)
        if match:
            fps = float(match.group(1))
    if fps is None:
        match = re.search(r"帧率\s*[:：=]?\s*(\d+(?:\.\d+)?)", text)
        if match:
            fps = float(match.group(1))
    if fps is None:
        fps = 30.0
        notes.append("帧率未明示，采用 30 fps")

    duration = _as_number(_first(overrides, "duration_s", "duration", "seconds", default=None))
    if duration is None:
        match = re.search(r"(\d+(?:\.\d+)?)\s*(?:秒|s\b|sec\b|seconds?)", text, flags=re.IGNORECASE)
        if match:
            duration = float(match.group(1))
    if duration is not None and _first(overrides, "frames", "frame_count", "num_frames", "n_frames", default=None) is None:
        text_frames = _looks_chinese_int(text)
        if text_frames is None and not re.search(r"(\d{1,4})\s*(?:帧|frames?|frm)", text, flags=re.IGNORECASE):
            frames = max(1, int(round(duration * fps)))

    amount = _as_number(
        _first(
            overrides,
            "translation_px",
            "pan_px",
            "translation",
            "distance_px",
            "shift_px",
            "move_px",
            default=None,
        )
    )
    unit = str(_first(overrides, "translation_unit", "unit", default="")).strip().lower()
    if amount is None:
        match = re.search(
            r"(?:平移|推移|移动|摇摄|pan(?:ning)?|move|shift|translate)[^\d+\-]{0,12}([-+]?\d+(?:\.\d+)?)\s*(像素|px|pixels?|米|m|meters?)?",
            text,
            flags=re.IGNORECASE,
        )
        if not match:
            match = re.search(
                r"([-+]?\d+(?:\.\d+)?)\s*(像素|px|pixels?|米|m|meters?)[^\n。；;]{0,12}(?:平移|推移|移动|pan|move|shift)",
                text,
                flags=re.IGNORECASE,
            )
        if match:
            amount = float(match.group(1))
            unit = (match.group(2) or "").lower()
    if amount is None:
        match = re.search(
            r"(?:向右|向左|向上|向下|右|左|上|下|right|left|up|down)[^\d+\-]{0,8}([-+]?\d+(?:\.\d+)?)\s*(像素|px|pixels?|米|m|meters?)",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            amount = float(match.group(1))
            unit = (match.group(2) or "").lower()
    if amount is None:
        amount = 0.0
        notes.append("推移幅度未明示，按 0 像素处理")
    if not unit:
        if re.search(r"像素|\bpx\b|pixels?", text, flags=re.IGNORECASE):
            unit = "px"
        elif re.search(r"米|\bm\b|meters?", text, flags=re.IGNORECASE):
            unit = "m"
        else:
            unit = "px"
    if unit in {"米", "m", "meter", "meters"}:
        gsd = camera.gsd_m_per_px if camera else None
        if gsd and gsd > 0:
            amount = amount / gsd
            notes.append(f"推移按 GSD={gsd:g} m/px 换算为像素")
        else:
            notes.append("推移单位为米但缺少 GSD，按 1 米=1 像素解释")
            unit = "m_as_px"

    pitch_start = _as_number(_first(overrides, "pitch_start_deg", "start_pitch_deg", "pitch_start", default=None))
    pitch_end = _as_number(_first(overrides, "pitch_end_deg", "end_pitch_deg", "pitch_end", default=None))
    pitch_delta = _as_number(_first(overrides, "pitch_delta_deg", "pitch_delta", "d_pitch_deg", default=None))
    if pitch_delta is None:
        match = re.search(
            r"(上仰|下俯|上抬|下压|仰|俯|pitch[\s_-]*(?:up|down))[^\d+\-]{0,8}([-+]?\d+(?:\.\d+)?)\s*(?:度|°|deg)?",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            label, raw = match.group(1).lower(), float(match.group(2))
            sign = -1 if ("下" in label or "俯" in label or "down" in label) else 1
            pitch_delta = abs(raw) * sign
        else:
            match = re.search(r"俯仰[^\d+\-]{0,8}([-+]?\d+(?:\.\d+)?)\s*(?:度|°|deg)", text, flags=re.IGNORECASE)
            if match:
                pitch_delta = float(match.group(1))
    if pitch_start is None:
        pitch_start = camera.pitch_deg if camera else 0.0
    if pitch_end is None:
        if pitch_delta is not None:
            pitch_end = pitch_start + pitch_delta
        else:
            pitch_end = pitch_start
    pitch_px = _as_number(_first(overrides, "pitch_px", "vertical_shift_px", default=None))
    if pitch_px is None and pitch_end != pitch_start:
        focal = (camera.focal_px if camera else None) or 1000.0
        pitch_px = math.tan(math.radians(pitch_end - pitch_start)) * float(focal)
    if pitch_px is None:
        pitch_px = 0.0

    if frames < 1:
        raise InputError("帧数必须为正整数")
    if fps <= 0:
        raise InputError("帧率必须为正数")

    return MotionSpec(
        text=text,
        direction=direction,
        pan_px=float(amount),
        frames=int(frames),
        fps=float(fps),
        pitch_start_deg=float(pitch_start),
        pitch_end_deg=float(pitch_end),
        pitch_px=float(pitch_px),
        duration_s=duration,
        translation_unit=unit,
        parse_notes=notes,
    )


def _parse_camera(raw: Any, image_size: tuple[int, int] | None = None) -> Camera:
    if isinstance(raw, str):
        raw = {"text": raw}
    raw = dict(raw or {})
    nested = _first(raw, "frame", "viewport", "image_size", default={})
    nested = nested if isinstance(nested, dict) else {}
    width = _as_int(
        _first(
            raw,
            "width_px",
            "width",
            "frame_width_px",
            "frame_width",
            default=_first(nested, "width_px", "width", "frame_width_px", "frame_width", default=None),
        )
    )
    height = _as_int(
        _first(
            raw,
            "height_px",
            "height",
            "frame_height_px",
            "frame_height",
            default=_first(nested, "height_px", "height", "frame_height_px", "frame_height", default=None),
        )
    )
    if width is None and image_size:
        width = image_size[0]
    if height is None and image_size:
        height = image_size[1]
    if not width or not height:
        raise InputError("拍摄视点/画幅参数缺少 width_px 或 height_px")
    position = _first(raw, "position", "viewpoint", "camera_position", default=None)
    if isinstance(position, dict):
        position = (
            _as_number(_first(position, "x", "lon", default=0.0), 0.0),
            _as_number(_first(position, "y", "lat", default=0.0), 0.0),
            _as_number(_first(position, "z", "altitude_m", "height_m", default=0.0), 0.0),
        )
    elif isinstance(position, (list, tuple)) and len(position) >= 2:
        position = tuple(float(value) for value in position[:3])  # type: ignore[assignment]
        if len(position) == 2:
            position = (position[0], position[1], 0.0)  # type: ignore[assignment]
    else:
        position = None
    fov = _as_number(
        _first(
            raw,
            "fov_deg",
            "horizontal_fov_deg",
            "fov",
            default=_first(nested, "fov_deg", "horizontal_fov_deg", "fov", default=None),
        )
    )
    focal = _as_number(
        _first(
            raw,
            "focal_px",
            "focal_length_px",
            "fx",
            default=_first(nested, "focal_px", "focal_length_px", "fx", default=None),
        )
    )
    if focal is None and fov:
        focal = width / (2.0 * math.tan(math.radians(fov) / 2.0))
    gsd = _as_number(_first(raw, "gsd_m_per_px", "ground_sample_distance_m", "gsd", default=None))
    return Camera(
        width=int(width),
        height=int(height),
        sea_side=_normalise_sea_side(_first(raw, "sea_side", "water_side", "ocean_side", default="top")),
        focal_px=focal,
        gsd_m_per_px=gsd,
        heading_deg=float(_as_number(_first(raw, "heading_deg", "yaw_deg", "heading", default=0.0), 0.0) or 0.0),
        pitch_deg=float(_as_number(_first(raw, "pitch_deg", "pitch", default=0.0), 0.0) or 0.0),
        position=position,
        fov_deg=fov,
    )


def _parse_control_rows(rows: Iterable[Any]) -> list[ControlPoint]:
    points: list[ControlPoint] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if isinstance(row, dict):
            point_id = str(_first(row, "id", "point_id", "control_point_id", "cp_id", "name", default=f"S{index + 1:02d}"))
            x = _as_number(_first(row, "x", "u", "col", "px", "x_px", "col_px", default=None))
            y = _as_number(_first(row, "y", "v", "row", "py", "y_px", "row_px", default=None))
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            if len(row) >= 3 and isinstance(row[0], str):
                point_id, x, y = str(row[0]), _as_number(row[1]), _as_number(row[2])
            else:
                point_id, x, y = f"S{index + 1:02d}", _as_number(row[0]), _as_number(row[1])
        else:
            continue
        if x is None or y is None:
            continue
        base_id = point_id
        suffix = 2
        while point_id in seen:
            point_id = f"{base_id}_{suffix}"
            suffix += 1
        seen.add(point_id)
        points.append(ControlPoint(point_id=point_id, x=float(x), y=float(y)))
    return points


def load_control_points(value: Any, base: Path | None) -> list[ControlPoint]:
    if value in (None, ""):
        raise InputError("缺少岸线控制点标注")
    if isinstance(value, (list, tuple)):
        points = _parse_control_rows(value)
    elif isinstance(value, dict):
        if _first(value, "points", "control_points", "shoreline", default=None) is not None:
            points = _parse_control_rows(_first(value, "points", "control_points", "shoreline"))
        else:
            rows = []
            for key, item in value.items():
                if isinstance(item, dict):
                    item = dict(item)
                    item.setdefault("id", key)
                    rows.append(item)
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    rows.append([key, item[0], item[1]])
            points = _parse_control_rows(rows)
    else:
        path = _resolve_path(value, base)
        if path is None or not path.exists():
            raise InputError(f"岸线控制点文件不存在: {value!r}")
        if path.suffix.lower() == ".json":
            with path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            return load_control_points(payload, path.parent)
        rows: list[list[str]] = []
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            sample = handle.read(2048)
            handle.seek(0)
            delimiter = "," if "," in sample else ("\t" if "\t" in sample else None)
            if delimiter:
                reader = csv.reader(handle, delimiter=delimiter)
                for row in reader:
                    if not row or row[0].strip().startswith("#"):
                        continue
                    if row[0].strip().lower() in {"id", "point_id", "control_point_id"}:
                        continue
                    rows.append(row)
            else:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    rows.append(re.split(r"\s+", line))
        points = _parse_control_rows(rows)
    if len(points) < 2:
        raise InputError("岸线控制点至少需要 2 个有效点")
    return points


def _parse_sketch(raw: Any, base: Path | None) -> SketchSpec | None:
    if raw in (None, "", {}):
        return None
    if isinstance(raw, str):
        path = _resolve_path(raw, base)
        return SketchSpec(path=path, raw={"image": str(raw)})
    if not isinstance(raw, dict):
        return None
    path = _resolve_path(_first(raw, "image", "path", "sketch", default=None), base)
    bbox_raw = _first(raw, "bbox", "world_bbox", "extension_bbox", default=None)
    bbox = None
    if isinstance(bbox_raw, (list, tuple)) and len(bbox_raw) >= 4:
        bbox = tuple(float(value) for value in bbox_raw[:4])  # type: ignore[assignment]
    legend_raw = _first(raw, "legend", "palette", default={}) or {}
    legend: dict[str, str] = {}
    if isinstance(legend_raw, dict):
        for key, value in legend_raw.items():
            key_text = str(key).strip()
            value_text = str(value).strip()
            if re.fullmatch(r"#[0-9a-fA-F]{6}", value_text) and not re.fullmatch(r"#[0-9a-fA-F]{6}", key_text):
                legend[value_text.lower()] = key_text
            else:
                legend[key_text.lower()] = value_text
    elif isinstance(legend_raw, list):
        for item in legend_raw:
            if isinstance(item, dict):
                colour = _first(item, "color", "colour", "hex", default="")
                label = _first(item, "class", "label", "name", default="")
                if colour and label:
                    legend[str(colour).lower()] = str(label)
    extension_points = _parse_control_rows(
        _first(raw, "shoreline_extension", "extension_shoreline", "world_shoreline", default=[]) or []
    )
    regions = list(_first(raw, "regions", "class_regions", default=[]) or [])
    return SketchSpec(
        path=path,
        bbox=bbox,
        legend=legend,
        shoreline_extension=extension_points,
        regions=regions,
        raw=raw,
    )


def _sequence_from_dict(raw: dict[str, Any], base: Path | None, index: int) -> SequenceSpec:
    image_value = _first(raw, "image", "image_path", "observation_image", "photo", "frame_path", default=None)
    image_path = _resolve_path(image_value, base)
    if image_path is None:
        raise InputError(f"第 {index + 1} 条序列缺少岸段观察图像路径")
    if not image_path.exists():
        raise InputError(f"岸段观察图像不存在: {image_path}")

    from PIL import Image

    with Image.open(image_path) as image:
        image_size = image.size

    camera_raw = _first(raw, "camera", "view", "viewport", "frame_params", default={})
    if isinstance(camera_raw, dict):
        camera_raw = dict(camera_raw)
        for key in ("frame", "viewport", "image_size", "frame_size"):
            value = raw.get(key)
            if isinstance(value, dict):
                camera_raw.setdefault(key, value)
    camera = _parse_camera(camera_raw, image_size)
    motion_raw = _first(raw, "motion", "camera_motion", "movement", "text_motion", default=None)
    if isinstance(motion_raw, dict):
        text = str(_first(motion_raw, "text", "description", "prompt", default="") or "")
        motion = parse_motion(text, motion_raw, camera)
    else:
        text = str(motion_raw or _first(raw, "motion_text", "description", "narrative", default="") or "")
        motion = parse_motion(text, {}, camera)

    control_value = _first(
        raw,
        "shoreline_control_points",
        "control_points",
        "shoreline",
        "shoreline_points",
        "control_point_annotation",
        default=None,
    )
    control_points = load_control_points(control_value, base)
    sketch = _parse_sketch(_first(raw, "extrapolation_sketch", "sketch", "ground_truth_sketch", default=None), base)

    segment_id = str(_first(raw, "segment_id", "segment", "coast_segment_id", default="SEG-UNSPECIFIED"))
    year_value = _first(raw, "year", "survey_year", "annual_year", default="unknown")
    try:
        year: int | str = int(year_value)
    except (TypeError, ValueError):
        year = str(year_value)
    sequence_id = str(
        _first(
            raw,
            "sequence_id",
            "id",
            "task_id",
            "clip_id",
            default=f"{segment_id}-{year}-{index + 1:03d}",
        )
    )
    return SequenceSpec(
        sequence_id=sequence_id,
        segment_id=segment_id,
        year=year,
        image_path=image_path,
        camera=camera,
        motion=motion,
        control_points=control_points,
        sketch=sketch,
        title=str(_first(raw, "title", "name", default="") or ""),
        output_format=_first(raw, "output_format", "frame_format", default=None),
        source_manifest=base,
        metadata=dict(raw),
    )


def _discover_directory(path: Path) -> list[SequenceSpec]:
    for name in _MANIFEST_NAMES:
        candidate = path / name
        if candidate.exists():
            return load_sequences(candidate)

    ignored_names = {"sketch", "sketches", "mask", "masks", "truth", "label", "labels", "annotation"}
    search_dirs = [path]
    for child in sorted(path.iterdir()):
        if child.is_dir() and child.name.lower() not in ignored_names:
            search_dirs.append(child)
    images: list[Path] = []
    for directory in search_dirs:
        for item in directory.iterdir():
            if item.suffix.lower() not in _IMAGE_SUFFIXES:
                continue
            stem = item.stem.lower()
            if any(token in stem for token in ("sketch", "mask", "truth", "annotation")):
                continue
            images.append(item)
    images = sorted(set(images))

    sequences: list[SequenceSpec] = []
    for index, image_path in enumerate(images):
        stem = image_path.stem
        sidecar_candidates = [
            image_path.with_suffix(".json"),
            image_path.parent / f"{stem}.json",
            path / f"{stem}.json",
            path / f"{stem}.camera.json",
        ]
        payload: dict[str, Any] = {}
        base = image_path.parent
        for sidecar in sidecar_candidates:
            if sidecar.exists():
                with sidecar.open("r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict):
                    payload.update(loaded)
                    base = sidecar.parent
                break
        if not payload:
            payload = {
                "sequence_id": stem,
                "segment_id": stem,
                "year": "unknown",
                "image": str(image_path),
                "camera": {},
                "motion": "",
                "shoreline_control_points": None,
            }
        else:
            payload.setdefault("image", str(image_path))
            payload.setdefault("segment_id", stem)
            payload.setdefault("year", "unknown")
        camera_text_candidates = [image_path.parent / f"{stem}.camera.txt", path / f"{stem}.camera.txt"]
        camera_text = next((candidate for candidate in camera_text_candidates if candidate.exists()), None)
        if camera_text is not None:
            parsed_camera: dict[str, Any] = {}
            for line in camera_text.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, value = (part.strip() for part in line.split("=", 1))
                elif ":" in line:
                    key, value = (part.strip() for part in line.split(":", 1))
                else:
                    continue
                parsed_camera[key] = value
            if parsed_camera:
                existing = payload.get("camera") if isinstance(payload.get("camera"), dict) else {}
                payload["camera"] = {**parsed_camera, **existing}
        motion_candidates = [image_path.parent / f"{stem}.motion.txt", path / f"{stem}.motion.txt"]
        motion_file = next((candidate for candidate in motion_candidates if candidate.exists()), None)
        if motion_file is not None and not payload.get("motion"):
            payload["motion"] = motion_file.read_text(encoding="utf-8").strip()
        shoreline_candidates = [
            image_path.parent / f"{stem}.shoreline.csv",
            image_path.parent / f"{stem}.shoreline.json",
            path / f"{stem}.shoreline.csv",
            path / f"{stem}.shoreline.json",
        ]
        shoreline_file = next((candidate for candidate in shoreline_candidates if candidate.exists()), None)
        if shoreline_file is not None and not payload.get("shoreline_control_points"):
            payload["shoreline_control_points"] = str(shoreline_file)
        sketch_candidates = [
            image_path.parent / f"{stem}.sketch.png",
            image_path.parent / "sketches" / f"{stem}_sketch.png",
            path / "sketches" / f"{stem}_sketch.png",
            path / f"{stem}.sketch.png",
        ]
        sketch_file = next((candidate for candidate in sketch_candidates if candidate.exists()), None)
        if sketch_file is not None and not payload.get("extrapolation_sketch"):
            payload["extrapolation_sketch"] = {"image": str(sketch_file)}
        sequences.append(_sequence_from_dict(payload, base, index))
    if not sequences:
        raise InputError(f"目录中没有可用的岸段观察图像: {path}")
    return sequences


def load_sequences(input_path: str | Path) -> list[SequenceSpec]:
    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise InputError(f"输入路径不存在: {path}")
    if path.is_dir():
        return _discover_directory(path)
    if path.suffix.lower() == ".json":
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        base = path.parent
        if isinstance(payload, dict):
            rows = _first(payload, "sequences", "tasks", "runs", "items", "clips", default=None)
            if rows is None and "image" in payload:
                rows = [payload]
            if rows is None:
                raise InputError("批处理 JSON 缺少 sequences/tasks 列表")
        elif isinstance(payload, list):
            rows = payload
        else:
            raise InputError("批处理 JSON 顶层须为对象或数组")
        if not isinstance(rows, list):
            raise InputError("sequences/tasks 须为数组")
        return [_sequence_from_dict(dict(row), base, index) for index, row in enumerate(rows)]
    if path.suffix.lower() in _IMAGE_SUFFIXES:
        return _discover_directory(path.parent)
    raise InputError(f"不支持的输入类型: {path.suffix}")
