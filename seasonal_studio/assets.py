from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .features import list_frame_files
from .models import AssetAnnotation, AssetStatus
from .utils import coerce_float, coerce_int, normalize_species, read_json


def _first(record: dict[str, Any], names: tuple[str, ...], default: Any = None) -> Any:
    for name in names:
        if name in record and record[name] is not None:
            return record[name]
    return default


def _resolve(root: Path, value: Any) -> Path | None:
    if value is None or str(value).strip() == "":
        return None
    path = Path(str(value))
    return path if path.is_absolute() else (root / path)


def _species(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        values = [part for part in value.replace(";", ",").split(",")]
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        values = []
    return tuple(
        sorted(
            {
                normalize_species(str(item))
                for item in values
                if str(item).strip()
            }
        )
    )


def load_annotations(assets_dir: Path) -> tuple[list[AssetAnnotation], list[dict[str, Any]]]:
    assets_dir = assets_dir.resolve()
    annotations_path = assets_dir / "annotations.json"
    if annotations_path.is_file():
        payload = read_json(annotations_path)
        if isinstance(payload, dict):
            records = payload.get("assets", payload.get("items", []))
        else:
            records = payload
    else:
        candidates = sorted(assets_dir.glob("*/annotation.json"))
        candidates += sorted(assets_dir.glob("*/annotations.json"))
        if not candidates:
            raise FileNotFoundError(f"missing annotation file: {annotations_path}")
        records = []
        for path in candidates:
            payload = read_json(path)
            if isinstance(payload, dict) and any(
                key in payload for key in ("asset_id", "id", "mp4", "frames")
            ):
                payload.setdefault("asset_id", path.parent.name)
                records.append(payload)
            elif isinstance(payload, dict):
                for item in payload.get("assets", payload.get("items", [])):
                    if isinstance(item, dict):
                        item.setdefault("asset_id", path.parent.name)
                        records.append(item)
    if not isinstance(records, list):
        raise ValueError("annotations.json must contain an assets list")

    annotations: list[AssetAnnotation] = []
    issues: list[dict[str, Any]] = []
    seen_asset_ids: set[str] = set()
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            issues.append(
                {
                    "code": "E_INVALID_ANNOTATION",
                    "asset_id": f"index:{index}",
                    "message": "annotation entry is not an object",
                }
            )
            continue
        asset_id = str(_first(record, ("asset_id", "id", "slug"), f"asset-{index:04d}"))
        if asset_id in seen_asset_ids:
            issues.append(
                {
                    "code": "E_INVALID_ANNOTATION",
                    "asset_id": asset_id,
                    "message": "duplicate asset_id; later annotation ignored",
                }
            )
            continue
        seen_asset_ids.add(asset_id)
        mp4_value = _first(record, ("mp4", "mp4_path", "video", "source_mp4"))
        frames_value = _first(record, ("frames", "frames_dir", "frame_dir"))
        if mp4_value is None:
            mp4_value = f"{asset_id}/source.mp4"
        if frames_value is None:
            frames_value = f"{asset_id}/frames"
        capture_date = str(_first(record, ("capture_date", "date", "shot_date"), ""))
        time_slot = str(_first(record, ("time_slot", "time", "period"), "unknown"))
        tier = str(
            _first(
                record,
                ("annotated_tier", "season_tier", "tier", "season"),
                "",
            )
        )
        quality = coerce_float(_first(record, ("quality", "quality_score", "score")))
        species = _species(_first(record, ("species", "plant_species", "plants"), []))
        missing = []
        if not capture_date:
            missing.append("capture_date")
        if not tier:
            missing.append("annotated_tier")
        if quality is None:
            missing.append("quality")
        if not species:
            missing.append("species")
        if missing:
            issues.append(
                {
                    "code": "E_INVALID_ANNOTATION",
                    "asset_id": asset_id,
                    "message": "missing required fields: " + ", ".join(missing),
                }
            )
            continue
        annotation = AssetAnnotation(
            asset_id=asset_id,
            mp4_path=_resolve(assets_dir, mp4_value),
            frames_dir=_resolve(assets_dir, frames_value),
            location=str(_first(record, ("location", "site"), "")),
            capture_date=capture_date,
            time_slot=time_slot,
            species=species,
            annotated_tier=tier,
            quality=float(quality),
            bitrate_kbps=coerce_int(
                _first(record, ("bitrate_kbps", "bitrate", "target_bitrate_kbps"))
            ),
            fps=coerce_float(_first(record, ("fps", "frame_rate"))),
            width=coerce_int(_first(record, ("width", "pixel_width"))),
            height=coerce_int(_first(record, ("height", "pixel_height"))),
            frame_count=coerce_int(_first(record, ("frame_count", "frames_count"))),
            notes=str(_first(record, ("notes", "note"), "")),
        )
        annotations.append(annotation)
    return annotations, issues


def inspect_asset(annotation: AssetAnnotation) -> AssetStatus:
    status = AssetStatus(annotation=annotation)
    if annotation.mp4_path is None or not annotation.mp4_path.is_file():
        status.fail("E_MISSING_MP4", f"MP4 missing: {annotation.mp4_path}")
    frames = list_frame_files(annotation.frames_dir) if annotation.frames_dir else []
    status.frame_files = frames
    if not frames:
        status.fail("E_MISSING_FRAMES", f"frame sequence is missing or empty: {annotation.frames_dir}")
    if annotation.bitrate_kbps is None or annotation.bitrate_kbps <= 0:
        status.fail("E_MISSING_BITRATE", "bitrate_kbps is missing or invalid")
    return status


def load_annotation_file(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)
