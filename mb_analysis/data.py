from __future__ import annotations

import hashlib
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import DataError
from .expr import ExpressionSpec, normalize_dtype


SAMPLE_EXPRESSIONS: list[dict[str, Any]] = [
    {
        "id": "E_FILTER_KNEE",
        "category": "partially_foldable",
        "text": "(marker.head_conf >= 0.8) and (joint.knee_angle >= 20.0) and (joint.knee_angle <= 80.0)",
    },
    {
        "id": "E_KNEE_VELOCITY",
        "category": "constant_subtree",
        "text": "joint.knee_angular_velocity * (0.017453292519943295 * 60.0) + joint.knee_angle * (0.1 + 0.2)",
    },
    {
        "id": "E_STEP_FREQUENCY",
        "category": "partially_foldable",
        "text": "abs(joint.hip_angular_velocity) * (60.0 / 360.0)",
    },
    {
        "id": "E_CONST_ONLY",
        "category": "constant_only",
        "text": "(2.0 + 3.0) * 4.0 / 2.0",
    },
    {
        "id": "E_NO_CONSTANT",
        "category": "no_constant",
        "text": "abs(joint.knee_angular_velocity) + abs(joint.hip_angular_velocity)",
    },
    {
        "id": "E_MARKER_HEIGHT",
        "category": "partially_foldable",
        "text": "marker.head_z * (1000.0 + 0.0) + (video.frame_index * 0.0)",
    },
]


@dataclass
class Column:
    dtype: str
    values: np.ndarray
    mask: np.ndarray

    @property
    def null_count(self) -> int:
        return int(np.count_nonzero(self.mask))

    def digest_value(self) -> list[Any]:
        result: list[Any] = []
        for index, value in enumerate(self.values):
            if bool(self.mask[index]):
                result.append(None)
            elif self.dtype == "bool":
                result.append(bool(value))
            elif self.dtype == "int64":
                result.append(int(value))
            else:
                result.append(float(value))
        return result


@dataclass
class Batch:
    batch_id: str
    frame_start: int
    frame_end: int
    device_id: str
    columns: dict[str, Column]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def row_count(self) -> int:
        if not self.columns:
            return 0
        return len(next(iter(self.columns.values())).values)

    @property
    def schema(self) -> dict[str, str]:
        return {name: column.dtype for name, column in self.columns.items()}

    def digest_payload(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "frame_start": self.frame_start,
            "frame_end": self.frame_end,
            "device_id": self.device_id,
            "row_count": self.row_count,
            "metadata": self.metadata,
            "columns": {
                name: {
                    "dtype": column.dtype,
                    "values": column.digest_value(),
                }
                for name, column in sorted(self.columns.items())
            },
        }


@dataclass
class Dataset:
    expressions: list[ExpressionSpec]
    batches: list[Batch]
    seed: int | None
    schema_version: int
    expression_digest: str
    batches_digest: str
    snapshot_id: str
    embedded_digest: str | None = None
    digest_matches_embedded: bool = True


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _expression_digest_payload(expressions: list[ExpressionSpec]) -> list[dict[str, Any]]:
    return [
        {
            "id": expression.expression_id,
            "text": expression.text,
            "category": expression.category,
        }
        for expression in sorted(expressions, key=lambda item: item.expression_id)
    ]


def compute_digests(
    expressions: list[ExpressionSpec],
    batches: list[Batch],
) -> tuple[str, str, str]:
    expression_payload = _expression_digest_payload(expressions)
    batch_payload = [
        batch.digest_payload() for batch in sorted(batches, key=lambda item: item.batch_id)
    ]
    expression_digest = sha256_text(canonical_json(expression_payload))
    batches_digest = sha256_text(canonical_json(batch_payload))
    snapshot_id = sha256_text(
        canonical_json(
            {
                "expressions": expression_payload,
                "batches": batch_payload,
            }
        )
    )
    return expression_digest, batches_digest, snapshot_id


def _normalize_expressions(raw: Any) -> list[ExpressionSpec]:
    if isinstance(raw, dict):
        items = [
            {"id": expression_id, "text": text}
            for expression_id, text in raw.items()
        ]
    elif isinstance(raw, list):
        items = raw
    else:
        raise DataError("expressions must be a list or an object mapping ids to text")
    expressions: list[ExpressionSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if isinstance(item, str):
            expression_id = f"E{index + 1:04d}"
            text = item
            category = None
        elif isinstance(item, dict):
            expression_id = item.get("id", item.get("expression_id"))
            text = item.get("text", item.get("expression"))
            category = item.get("category")
        else:
            raise DataError(f"invalid expression entry at index {index}")
        if not isinstance(expression_id, str) or not expression_id:
            raise DataError(f"expression at index {index} has no valid id")
        if not isinstance(text, str) or not text.strip():
            raise DataError(f"expression {expression_id!r} has no valid text")
        if expression_id in seen:
            raise DataError(f"duplicate expression id {expression_id!r}")
        seen.add(expression_id)
        expressions.append(
            ExpressionSpec(
                expression_id=expression_id,
                text=text,
                category=str(category) if category is not None else None,
            )
        )
    if not expressions:
        raise DataError("expression set is empty")
    return expressions


def _infer_dtype(values: list[Any]) -> str:
    non_null = [value for value in values if value is not None]
    if not non_null:
        return "float64"
    if all(isinstance(value, (bool, np.bool_)) for value in non_null):
        return "bool"
    if all(isinstance(value, (int, np.integer)) and not isinstance(value, bool) for value in non_null):
        return "int64"
    if all(isinstance(value, (int, float, np.integer, np.floating)) for value in non_null):
        return "float64"
    raise DataError("column values must be numeric or boolean")


def _normalize_column(name: str, raw: Any, row_count: int | None) -> Column:
    explicit_mask: list[Any] | None = None
    if isinstance(raw, dict):
        if "values" not in raw:
            raise DataError(f"column {name!r} has no values")
        values_raw = raw["values"]
        dtype = normalize_dtype(raw.get("dtype") or _infer_dtype(list(values_raw)))
        if "mask" in raw:
            explicit_mask = list(raw["mask"])
    elif isinstance(raw, list):
        values_raw = raw
        dtype = _infer_dtype(values_raw)
    else:
        raise DataError(f"column {name!r} must be a values list or column object")
    values_list = list(values_raw)
    if row_count is not None and len(values_list) != row_count:
        raise DataError(
            f"column {name!r} has {len(values_list)} rows, expected {row_count}"
        )
    mask = np.zeros(len(values_list), dtype=bool)
    if explicit_mask is not None:
        if len(explicit_mask) != len(values_list):
            raise DataError(f"column {name!r} mask length does not match values")
        mask = np.asarray([bool(item) for item in explicit_mask], dtype=bool)
    for index, value in enumerate(values_list):
        if value is None:
            mask[index] = True
            continue
        if dtype == "float64" and isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
            mask[index] = True
        if dtype == "bool" and not isinstance(value, (bool, np.bool_)):
            raise DataError(f"column {name!r} contains a non-boolean value")
        if dtype == "int64" and (
            not isinstance(value, (int, np.integer)) or isinstance(value, bool)
        ):
            raise DataError(f"column {name!r} contains a non-integer value")
    if dtype == "float64":
        values = np.asarray([
            0.0 if mask[index] else float(value) for index, value in enumerate(values_list)
        ], dtype=np.float64)
    elif dtype == "int64":
        values = np.asarray([
            0 if mask[index] else int(value) for index, value in enumerate(values_list)
        ], dtype=np.int64)
    else:
        values = np.asarray([
            False if mask[index] else bool(value) for index, value in enumerate(values_list)
        ], dtype=bool)
    return Column(dtype=dtype, values=values, mask=mask)


def _normalize_batches(raw: Any) -> list[Batch]:
    if not isinstance(raw, list) or not raw:
        raise DataError("batches must be a non-empty list")
    batches: list[Batch] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise DataError(f"batch at index {index} must be an object")
        batch_id = item.get("batch_id", item.get("id"))
        if not isinstance(batch_id, str) or not batch_id:
            raise DataError(f"batch at index {index} has no valid batch_id")
        if batch_id in seen:
            raise DataError(f"duplicate batch id {batch_id!r}")
        seen.add(batch_id)
        video = item.get("video", {})
        if video is None:
            video = {}
        if not isinstance(video, dict):
            raise DataError(f"batch {batch_id!r} video metadata must be an object")
        frame_range = item.get("frame_range", video.get("frame_range", [None, None]))
        if not isinstance(frame_range, (list, tuple)) or len(frame_range) != 2:
            raise DataError(f"batch {batch_id!r} frame_range must contain two values")
        frame_start = item.get(
            "frame_start",
            video.get("frame_start", frame_range[0]),
        )
        frame_end = item.get(
            "frame_end",
            video.get("frame_end", frame_range[1]),
        )
        device_id = item.get(
            "device_id",
            video.get("device_id", "UNKNOWN"),
        )
        columns_raw = item.get("columns")
        if columns_raw is None and isinstance(item.get("blocks"), dict):
            columns_raw = {}
            for block_name, block in item["blocks"].items():
                block_columns = block.get("columns", block) if isinstance(block, dict) else {}
                for column_name, column in block_columns.items():
                    columns_raw[f"{block_name}.{column_name}"] = column
        if not isinstance(columns_raw, dict) or not columns_raw:
            raise DataError(f"batch {batch_id!r} has no columns")
        row_count: int | None = None
        first_column = next(iter(columns_raw.values()))
        if isinstance(first_column, dict) and "values" in first_column:
            row_count = len(first_column["values"])
        elif isinstance(first_column, list):
            row_count = len(first_column)
        columns = {
            name: _normalize_column(name, column, row_count)
            for name, column in columns_raw.items()
        }
        actual_rows = len(next(iter(columns.values())).values)
        for name, column in columns.items():
            if len(column.values) != actual_rows:
                raise DataError(f"column {name!r} in batch {batch_id!r} has inconsistent length")
        metadata = dict(item.get("metadata", {}))
        known_keys = {
            "batch_id",
            "id",
            "columns",
            "blocks",
            "video",
            "frame_start",
            "frame_end",
            "device_id",
            "frame_range",
            "row_count",
            "metadata",
        }
        for key, value in item.items():
            if key not in known_keys:
                metadata[key] = value
        if frame_start is None or frame_end is None:
            raise DataError(f"batch {batch_id!r} has no frame range")
        try:
            normalized_frame_start = int(frame_start)
            normalized_frame_end = int(frame_end)
        except (TypeError, ValueError) as exc:
            raise DataError(f"batch {batch_id!r} has a non-integer frame range") from exc
        batches.append(
            Batch(
                batch_id=batch_id,
                frame_start=normalized_frame_start,
                frame_end=normalized_frame_end,
                device_id=str(device_id),
                columns=columns,
                metadata=metadata,
            )
        )
    return batches


def dataset_from_payload(raw: dict[str, Any]) -> Dataset:
    if not isinstance(raw, dict):
        raise DataError("dataset root must be an object")
    expressions = _normalize_expressions(raw.get("expressions"))
    batches = _normalize_batches(raw.get("batches"))
    expression_digest, batches_digest, snapshot_id = compute_digests(expressions, batches)
    embedded = raw.get("digest", raw.get("snapshot_id"))
    seed = raw.get("seed")
    schema_version = raw.get("schema_version", 1)
    return Dataset(
        expressions=expressions,
        batches=batches,
        seed=int(seed) if seed is not None else None,
        schema_version=int(schema_version),
        expression_digest=expression_digest,
        batches_digest=batches_digest,
        snapshot_id=snapshot_id,
        embedded_digest=str(embedded) if embedded is not None else None,
        digest_matches_embedded=embedded is None or str(embedded) == snapshot_id,
    )


def load_dataset(
    path: str | Path,
    *,
    expressions_path: str | Path | None = None,
) -> Dataset:
    data_path = Path(path)
    try:
        raw = json.loads(data_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DataError(f"dataset file not found: {data_path}") from exc
    except json.JSONDecodeError as exc:
        raise DataError(f"invalid dataset JSON at line {exc.lineno}, column {exc.colno}") from exc
    if expressions_path is not None:
        try:
            raw["expressions"] = json.loads(
                Path(expressions_path).read_text(encoding="utf-8")
            )
        except FileNotFoundError as exc:
            raise DataError(f"expression file not found: {expressions_path}") from exc
        except json.JSONDecodeError as exc:
            raise DataError(
                f"invalid expression JSON at line {exc.lineno}, column {exc.colno}"
            ) from exc
    return dataset_from_payload(raw)


def _rounded_float(value: float) -> float:
    return round(float(value), 9)


def _nullable(values: np.ndarray, null_indices: set[int]) -> list[Any]:
    result: list[Any] = []
    for index, value in enumerate(values):
        if index in null_indices:
            result.append(None)
        else:
            result.append(_rounded_float(float(value)))
    return result


def _generate_batch(seed: int, batch_index: int, frames: int) -> dict[str, Any]:
    start = batch_index * frames
    t = np.arange(frames, dtype=np.float64) + float(start)
    phase = (2.0 * np.pi * t / max(frames, 1)) + batch_index * 0.37
    seed_words = struct.unpack(
        "<8I",
        hashlib.sha256(str(seed).encode("ascii")).digest(),
    )

    def rng_for(field_index: int) -> np.random.Generator:
        return np.random.default_rng([*seed_words, batch_index, field_index])

    head_rng = rng_for(1)
    knee_rng = rng_for(2)
    joint_rng = rng_for(3)
    video_rng = rng_for(4)

    head_x = 1200.0 + 24.0 * np.sin(phase) + head_rng.normal(0.0, 0.25, frames)
    head_y = 420.0 + 18.0 * np.cos(phase * 0.5) + head_rng.normal(0.0, 0.25, frames)
    head_z = 1680.0 + 16.0 * np.cos(phase * 0.8) + head_rng.normal(0.0, 0.3, frames)
    knee_x = 1180.0 + 20.0 * np.sin(phase + 0.2) + knee_rng.normal(0.0, 0.3, frames)
    knee_y = 380.0 + 16.0 * np.cos(phase * 0.7) + knee_rng.normal(0.0, 0.3, frames)
    knee_z = 920.0 + 14.0 * np.sin(phase * 1.2) + knee_rng.normal(0.0, 0.3, frames)
    head_conf = np.clip(
        0.82 + 0.14 * np.sin(phase * 1.7) + head_rng.normal(0.0, 0.035, frames),
        0.0,
        1.0,
    )
    knee_conf = np.clip(
        0.80 + 0.16 * np.cos(phase * 1.3) + knee_rng.normal(0.0, 0.04, frames),
        0.0,
        1.0,
    )
    knee_angle = 50.0 + 24.0 * np.sin(phase) + joint_rng.normal(0.0, 0.8, frames)
    knee_velocity = 45.0 * np.cos(phase) + joint_rng.normal(0.0, 1.1, frames)
    hip_angle = 38.0 + 18.0 * np.cos(phase + 0.15) + joint_rng.normal(0.0, 0.7, frames)
    hip_velocity = 40.0 * np.sin(phase + 0.1) + joint_rng.normal(0.0, 1.0, frames)
    ankle_angle = 18.0 + 9.0 * np.sin(phase * 1.1) + joint_rng.normal(0.0, 0.4, frames)
    exposure = 4.0 + 0.25 * np.sin(phase * 0.2) + video_rng.normal(0.0, 0.01, frames)
    frame_index = np.arange(start, start + frames, dtype=np.int64)
    sync_ok = (frame_index % 17) != 0

    head_z_nulls = {index for index in range(frames) if (index + batch_index) % 19 == 0}
    knee_x_nulls = {index for index in range(frames) if (index + 2 * batch_index) % 23 == 0}
    columns = {
        "marker.head_x": {"dtype": "float64", "values": _nullable(head_x, set())},
        "marker.head_y": {"dtype": "float64", "values": _nullable(head_y, set())},
        "marker.head_z": {"dtype": "float64", "values": _nullable(head_z, head_z_nulls)},
        "marker.head_conf": {"dtype": "float64", "values": _nullable(head_conf, set())},
        "marker.knee_x": {"dtype": "float64", "values": _nullable(knee_x, knee_x_nulls)},
        "marker.knee_y": {"dtype": "float64", "values": _nullable(knee_y, set())},
        "marker.knee_z": {"dtype": "float64", "values": _nullable(knee_z, set())},
        "marker.knee_conf": {"dtype": "float64", "values": _nullable(knee_conf, set())},
        "joint.knee_angle": {"dtype": "float64", "values": _nullable(knee_angle, set())},
        "joint.knee_angular_velocity": {"dtype": "float64", "values": _nullable(knee_velocity, set())},
        "joint.hip_angle": {"dtype": "float64", "values": _nullable(hip_angle, set())},
        "joint.hip_angular_velocity": {"dtype": "float64", "values": _nullable(hip_velocity, set())},
        "joint.ankle_angle": {"dtype": "float64", "values": _nullable(ankle_angle, set())},
        "video.frame_index": {"dtype": "int64", "values": frame_index.tolist()},
        "video.exposure_ms": {"dtype": "float64", "values": _nullable(exposure, set())},
        "video.sync_ok": {"dtype": "bool", "values": sync_ok.tolist()},
    }
    return {
        "batch_id": f"batch_{batch_index + 1:04d}",
        "frame_start": start,
        "frame_end": start + frames - 1,
        "device_id": f"CAM-{batch_index % 3 + 1:02d}",
        "video": {
            "frame_start": start,
            "frame_end": start + frames - 1,
            "device_id": f"CAM-{batch_index % 3 + 1:02d}",
        },
        "columns": columns,
    }


def generate_dataset(
    *,
    seed: int,
    batches: int,
    frames: int,
    expressions: list[dict[str, Any]] | None = None,
) -> Dataset:
    if batches < 1:
        raise DataError("batches must be at least 1")
    if frames < 1:
        raise DataError("frames must be at least 1")
    raw = {
        "schema_version": 1,
        "seed": seed,
        "expressions": expressions if expressions is not None else SAMPLE_EXPRESSIONS,
        "batches": [_generate_batch(seed, index, frames) for index in range(batches)],
    }
    dataset = dataset_from_payload(raw)
    dataset.embedded_digest = dataset.snapshot_id
    dataset.digest_matches_embedded = True
    return dataset


def dataset_to_payload(dataset: Dataset, *, include_digest: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": dataset.schema_version,
        "seed": dataset.seed,
        "expressions": _expression_digest_payload(dataset.expressions),
        "batches": [batch.digest_payload() for batch in dataset.batches],
    }
    if include_digest:
        payload["digest"] = dataset.snapshot_id
    return payload


def write_dataset(dataset: Dataset, path: str | Path) -> str:
    content = json.dumps(
        dataset_to_payload(dataset),
        sort_keys=True,
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def write_manifest(
    dataset: Dataset,
    dataset_path: str | Path,
    manifest_path: str | Path,
    *,
    file_digest: str | None = None,
    seed: int | None = None,
    batches: int | None = None,
    frames: int | None = None,
) -> None:
    payload = {
        "snapshot_id": dataset.snapshot_id,
        "version_id": dataset.snapshot_id,
        "digest": dataset.snapshot_id,
        "expression_digest": dataset.expression_digest,
        "batches_digest": dataset.batches_digest,
        "dataset_file": str(dataset_path),
        "dataset_file_sha256": file_digest,
        "seed": seed if seed is not None else dataset.seed,
        "batch_count": len(dataset.batches),
        "expression_count": len(dataset.expressions),
        "frames_per_batch": frames,
        "requested_batches": batches,
    }
    output_path = Path(manifest_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
