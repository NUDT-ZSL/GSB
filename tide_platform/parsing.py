"""Robust TSV and vector parsing for the observation corpus."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import multiprocessing
import os
import re
from pathlib import Path
from typing import Iterable

import numpy as np

from .constants import Observation, TRUE_FLAGS, make_identity

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "sample_id": (
        "样本编号",
        "样本号",
        "样本ID",
        "sample_id",
        "sample",
        "sampleid",
        "id",
        "记录编号",
    ),
    "station_id": (
        "站位编号",
        "站位号",
        "站点ID",
        "station_id",
        "station",
        "stationid",
        "站点编号",
        "站位",
    ),
    "depth_band": (
        "深度档",
        "深度档位",
        "深度带",
        "depth_band",
        "depth",
        "depthband",
        "深度",
    ),
    "declared_length": (
        "波长采样点数",
        "length",
        "n_points",
        "point_count",
        "sequence_length",
        "采样点数",
    ),
    "values": (
        "整数量化潮位值",
        "整数量化潮位值数组",
        "潮位观测序列",
        "潮位数组",
        "tide_values",
        "values",
        "quantized_values",
        "sequence",
        "潮位值",
    ),
    "mask": (
        "有效位置掩码",
        "valid_mask",
        "mask",
        "valid_positions",
        "有效位置标记",
        "有效掩码",
    ),
    "tail_padding": (
        "尾部补位点位长度",
        "tail_padding",
        "padding",
        "pad_length",
        "补位长度",
    ),
    "arrival_seq": (
        "到达序号",
        "arrival_seq",
        "arrival",
        "arrival_order",
        "sequence_no",
        "到达顺序",
    ),
    "sample_weight": (
        "样本计权",
        "sample_weight",
        "weight",
        "record_weight",
        "计权",
    ),
    "duplicate_flag": (
        "重复送检标记",
        "duplicate_flag",
        "duplicate",
        "retransmit",
        "重传标记",
    ),
    "void_flag": (
        "作废标记",
        "void_flag",
        "void",
        "invalid_flag",
        "作废",
    ),
}

ALIAS_TO_FIELD = {
    alias.casefold().strip(): field
    for field, aliases in HEADER_ALIASES.items()
    for alias in aliases
}

_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def _canonical_header(value: str) -> str:
    return value.replace("\ufeff", "").strip().casefold()


def _choose_header_map(fieldnames: Iterable[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in fieldnames or ():
        key = _canonical_header(raw)
        field = ALIAS_TO_FIELD.get(key)
        if field and field not in result:
            result[field] = raw
    return result


def parse_flag(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value) != 0
    if isinstance(value, float) and math.isfinite(value):
        return value != 0.0
    token = str(value).strip().casefold()
    if not token:
        return False
    return token in TRUE_FLAGS


def parse_vector(text: object, *, as_bool: bool = False) -> np.ndarray:
    """Parse a JSON/Python list, bit string, or delimited numeric vector."""

    if text is None:
        return np.zeros(0, dtype=bool if as_bool else np.int32)
    if isinstance(text, np.ndarray):
        array = text
    elif isinstance(text, (list, tuple)):
        array = np.asarray(text)
    else:
        raw = str(text).strip()
        if not raw:
            return np.zeros(0, dtype=bool if as_bool else np.int32)

        parsed: np.ndarray | None = None
        if raw.startswith("[") or raw.startswith("("):
            try:
                parsed = np.asarray(json.loads(raw))
            except (ValueError, TypeError, json.JSONDecodeError):
                parsed = None

        if parsed is None and re.fullmatch(r"[01]+", raw):
            parsed = np.fromiter((c == "1" for c in raw), dtype=bool, count=len(raw))

        if parsed is None:
            cleaned = raw.strip().strip("[](){}")
            counts = {
                ",": cleaned.count(","),
                ";": cleaned.count(";"),
                "|": cleaned.count("|"),
                "\t": cleaned.count("\t"),
            }
            separator = max(counts, key=counts.get) if max(counts.values()) else None
            if separator is None:
                # numpy's fromstring understands arbitrary whitespace.
                parsed = np.fromstring(cleaned, dtype=np.float64, sep=" ")
            else:
                normalized = cleaned.replace(separator, " ")
                parsed = np.fromstring(normalized, dtype=np.float64, sep=" ")
            if parsed.size == 0 and _NUMBER_RE.search(cleaned):
                parsed = np.fromstring(cleaned, dtype=np.float64, sep=",")

        array = np.asarray(parsed)

    if as_bool:
        if array.dtype == bool:
            return array.astype(bool, copy=False)
        if np.issubdtype(array.dtype, np.number):
            return np.nan_to_num(array, nan=0.0) != 0
        vectorized = np.vectorize(parse_flag, otypes=[bool])
        return vectorized(array)
    return np.asarray(array, dtype=np.int32)


def _content_hash(values: np.ndarray, mask: np.ndarray, padding: int, weight: float) -> str:
    digest = hashlib.blake2b(digest_size=16)
    digest.update(np.ascontiguousarray(values, dtype=np.int32).tobytes())
    digest.update(np.ascontiguousarray(mask, dtype=np.uint8).tobytes())
    digest.update(str(padding).encode("ascii"))
    digest.update(float(weight).hex().encode("ascii"))
    return digest.hexdigest()


def _row_value(row: dict[str, str], header_map: dict[str, str], field: str) -> str:
    column = header_map.get(field)
    if column is None:
        return ""
    return row.get(column, "") or ""


def _parse_int(value: object, fallback: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return fallback


def _parse_float(value: object, fallback: float = 1.0) -> float:
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError):
        return fallback
    return result if math.isfinite(result) else fallback


def _compact_values(values: np.ndarray) -> np.ndarray:
    if values.size == 0:
        return values
    minimum = int(values.min())
    maximum = int(values.max())
    for dtype in (np.int8, np.int16):
        limits = np.iinfo(dtype)
        if limits.min <= minimum and maximum <= limits.max:
            return values.astype(dtype)
    return values


def _row_to_observation(
    row: dict[str, str], header_map: dict[str, str], row_number: int
) -> Observation | None:
    sample_id = _row_value(row, header_map, "sample_id").strip()
    station_id = _row_value(row, header_map, "station_id").strip()
    depth_band = _row_value(row, header_map, "depth_band").strip()
    if not sample_id or not station_id:
        return None

    values = parse_vector(_row_value(row, header_map, "values"), as_bool=False)
    mask = parse_vector(_row_value(row, header_map, "mask"), as_bool=True)
    declared_length = _parse_int(
        _row_value(row, header_map, "declared_length"), fallback=int(values.size)
    )
    if declared_length > 0 and values.size > declared_length:
        values = values[:declared_length]
        mask = mask[:declared_length]
    elif declared_length > values.size:
        pad = declared_length - values.size
        values = np.pad(values, (0, pad), constant_values=0)
        mask = np.pad(mask, (0, pad), constant_values=False)

    if mask.size < values.size:
        mask = np.pad(mask, (0, values.size - mask.size), constant_values=False)
    elif mask.size > values.size:
        mask = mask[: values.size]
    values = _compact_values(values)

    tail_padding = _parse_int(_row_value(row, header_map, "tail_padding"), fallback=0)
    tail_padding = min(max(tail_padding, 0), int(values.size))
    arrival_seq = _parse_int(
        _row_value(row, header_map, "arrival_seq"), fallback=row_number
    )
    sample_weight = _parse_float(
        _row_value(row, header_map, "sample_weight"), fallback=1.0
    )
    sample_weight = max(0.0, sample_weight)
    duplicate_flag = parse_flag(_row_value(row, header_map, "duplicate_flag"))
    void_flag = parse_flag(_row_value(row, header_map, "void_flag"))

    content_hash = _content_hash(values, mask, tail_padding, sample_weight)
    return Observation(
        sample_id=sample_id,
        station_id=station_id,
        depth_band=depth_band,
        values=values,
        mask=np.packbits(mask),
        mask_packed=True,
        tail_padding=tail_padding,
        arrival_seq=arrival_seq,
        sample_weight=sample_weight,
        duplicate_flag=duplicate_flag,
        void_flag=void_flag,
        declared_length=declared_length,
        content_hash=content_hash,
        identity=make_identity(sample_id, station_id, depth_band),
    )


def _validate_header(fieldnames: Iterable[str] | None, path: Path) -> dict[str, str]:
    header_map = _choose_header_map(fieldnames)
    required = {"sample_id", "station_id", "values", "mask"}
    missing = required - header_map.keys()
    if missing:
        raise ValueError(
            f"{path} is missing required columns: {', '.join(sorted(missing))}; "
            f"detected header={fieldnames!r}"
        )
    return header_map


def iter_observations(path: str | Path) -> Iterable[Observation]:
    path = Path(path)
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        _validate_header(reader.fieldnames, path)
        header_map = _choose_header_map(reader.fieldnames)
        for row_number, row in enumerate(reader, start=1):
            observation = _row_to_observation(row, header_map, row_number)
            if observation is not None:
                yield observation


def _chunk_boundaries(path: Path, workers: int) -> list[tuple[int, int]]:
    size = path.stat().st_size
    boundaries = [0]
    with path.open("rb") as handle:
        for index in range(1, workers):
            handle.seek(size * index // workers)
            handle.readline()
            position = handle.tell()
            if position <= boundaries[-1]:
                position = boundaries[-1]
            if position < size:
                boundaries.append(position)
    boundaries.append(size)
    return [
        (start, end)
        for start, end in zip(boundaries, boundaries[1:])
        if end > start
    ]


def _parse_chunk(
    args: tuple[str, int, int, tuple[str, ...]]
) -> list[Observation]:
    path_text, start, end, fieldnames = args
    path = Path(path_text)
    header_map = _validate_header(fieldnames, path)
    observations: list[Observation] = []
    with path.open("rb") as handle:
        handle.seek(start)
        row_number = 0
        while handle.tell() < end:
            line = handle.readline()
            if not line:
                break
            row_number += 1
            if start == 0 and row_number == 1:
                continue
            row = next(
                csv.reader(
                    io.StringIO(line.decode("utf-8-sig")),
                    delimiter="\t",
                )
            )
            values = dict(zip(fieldnames, row))
            observation = _row_to_observation(values, header_map, row_number)
            if observation is not None:
                observations.append(observation)
    return observations


def _read_header(path: Path) -> tuple[str, ...]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        fieldnames = next(reader)
    _validate_header(fieldnames, path)
    return tuple(fieldnames)


def load_observations(
    path: str | Path, *, workers: int | None = None
) -> list[Observation]:
    path = Path(path)
    if workers is None:
        workers = 0
    if workers <= 0:
        cpu = os.cpu_count() or 1
        workers = min(12, cpu) if path.stat().st_size >= 24 * 1024 * 1024 else 1
    if workers <= 1:
        return list(iter_observations(path))

    fieldnames = _read_header(path)
    chunks = _chunk_boundaries(path, workers)
    args = [(str(path), start, end, fieldnames) for start, end in chunks]
    context = multiprocessing.get_context("fork")
    with context.Pool(processes=min(workers, len(args))) as pool:
        chunks_result = pool.map(_parse_chunk, args)
    return [
        observation
        for chunk_result in chunks_result
        for observation in chunk_result
    ]
