"""Page bundle ingestion, schema validation and decode error handling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, UnidentifiedImageError

from .errors import DecodeError, SchemaError

REQUIRED_TOP_FIELDS = ("page_id", "width", "height", "labels", "ground_truth")


def _require(
    record: dict[str, Any],
    key: str,
    page_id: str,
    *,
    expected_type: type | tuple[type, ...] | None = None,
) -> Any:
    if key not in record:
        raise SchemaError(
            f"missing required field {key!r}", page_id=page_id, field_path=key
        )
    value = record[key]
    if expected_type is not None and not isinstance(value, expected_type):
        raise SchemaError(
            f"field {key!r} has invalid type {type(value).__name__}",
            page_id=page_id,
            field_path=key,
        )
    return value


def validate_page_record(record: Any, *, fallback_page_id: str = "UNKNOWN") -> dict[str, Any]:
    """Validate a page ``page.json`` record; raise ``E_SCHEMA`` with path."""
    if not isinstance(record, dict):
        raise SchemaError(
            "page label document must be a JSON object",
            page_id=fallback_page_id,
            field_path="$",
        )

    page_id = record.get("page_id", fallback_page_id)
    if not isinstance(page_id, str) or not page_id:
        raise SchemaError(
            "page_id must be a non-empty string",
            page_id=fallback_page_id,
            field_path="page_id",
        )

    for key in ("width", "height"):
        value = _require(record, key, page_id, expected_type=int)
        if isinstance(value, bool) or value <= 0:
            raise SchemaError(
                f"{key} must be a positive integer", page_id=page_id, field_path=key
            )

    labels = _require(record, "labels", page_id, expected_type=dict)
    for label in ("seal", "signature"):
        if label not in labels:
            raise SchemaError(
                f"missing label {label!r}",
                page_id=page_id,
                field_path=f"labels.{label}",
            )
        if not isinstance(labels[label], (int, bool)) or isinstance(labels[label], bool):
            if not isinstance(labels[label], (int, bool)):
                raise SchemaError(
                    f"labels.{label} must be 0/1",
                    page_id=page_id,
                    field_path=f"labels.{label}",
                )

    ground_truth = _require(record, "ground_truth", page_id, expected_type=dict)
    for region in ("seal", "signature"):
        if region not in ground_truth:
            raise SchemaError(
                f"missing ground_truth.{region}",
                page_id=page_id,
                field_path=f"ground_truth.{region}",
            )
        region_value = ground_truth[region]
        if region_value is None:
            continue
        if not isinstance(region_value, dict):
            raise SchemaError(
                f"ground_truth.{region} must be an object or null",
                page_id=page_id,
                field_path=f"ground_truth.{region}",
            )
        box = region_value.get("box")
        if not isinstance(box, list) or len(box) != 4 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in box
        ):
            raise SchemaError(
                f"ground_truth.{region}.box must be 4 numbers",
                page_id=page_id,
                field_path=f"ground_truth.{region}.box",
            )
        x0, y0, x1, y1 = (float(v) for v in box)
        if x1 <= x0 or y1 <= y0:
            raise SchemaError(
                f"ground_truth.{region}.box is degenerate",
                page_id=page_id,
                field_path=f"ground_truth.{region}.box",
            )

    if "template_version" not in record:
        raise SchemaError(
            "missing template_version", page_id=page_id, field_path="template_version"
        )
    return record


def load_label_file(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DecodeError(
            f"cannot read label file {path}: {exc}", field_path=str(path)
        ) from exc
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DecodeError(
            f"corrupt label JSON in {path}: {exc}", field_path=str(path)
        ) from exc
    page_id = record.get("page_id", path.parent.name) if isinstance(record, dict) else path.parent.name
    return validate_page_record(record, fallback_page_id=page_id)


def load_image_file(path: str | Path, *, page_id: str | None = None) -> Image.Image:
    path = Path(path)
    try:
        image = Image.open(path)
        image.load()
        return image.convert("L")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise DecodeError(
            f"cannot decode image {path}: {exc}",
            page_id=page_id,
            field_path=f"{path.name}",
        ) from exc


def load_page_bundle(page_dir: str | Path) -> tuple[Image.Image, dict[str, Any], np.ndarray]:
    """Load and validate a ``pages/<page_id>`` bundle.

    Returns ``(grayscale PIL image, validated meta, uint8 numpy array)``.
    Raises :class:`DecodeError` for corrupt artifacts and
    :class:`SchemaError` for missing/invalid fields.
    """
    page_dir = Path(page_dir)
    meta_path = page_dir / "page.json"
    image_path = page_dir / "page.png"

    meta = load_label_file(meta_path)
    page_id = meta["page_id"]
    image = load_image_file(image_path, page_id=page_id)

    if image.size != (int(meta["width"]), int(meta["height"])):
        raise SchemaError(
            f"image size {image.size} does not match declared "
            f"({meta['width']}, {meta['height']})",
            page_id=page_id,
            field_path="width",
        )
    array = np.asarray(image, dtype=np.uint8)
    return image, meta, array
