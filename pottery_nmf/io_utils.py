"""Deterministic CSV and JSON helpers."""

from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np


def ensure_dir(path: str | Path) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def read_csv_rows(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    csv_path = Path(path)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"CSV has no header: {csv_path}")
        fieldnames = [name.strip() for name in reader.fieldnames]
        reader.fieldnames = fieldnames
        rows: list[dict[str, str]] = []
        for row in reader:
            rows.append(
                {
                    str(key).strip(): (value.strip() if isinstance(value, str) else value)
                    for key, value in row.items()
                }
            )
    return fieldnames, rows


def parse_float(value: Any) -> float:
    if value is None:
        return math.nan
    if isinstance(value, (float, int, np.floating, np.integer)):
        return float(value)
    text = str(value).strip()
    if text == "" or text.lower() in {"na", "n/a", "nan", "none", "null", "."}:
        return math.nan
    return float(text)


def write_csv(
    path: str | Path,
    fieldnames: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(fieldnames),
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _format_csv_value(row.get(key, "")) for key in fieldnames})


def _format_csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (bool, np.bool_)):
        return "true" if bool(value) else "false"
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            return ""
        if number == 0.0:
            return "0"
        return format(number, ".12g")
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return value


def write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    text = json.dumps(
        _json_safe(payload),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    target.write_text(text + "\n", encoding="utf-8")


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            return None
        return number
    return value


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_npy(path: str | Path, array: np.ndarray) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("wb") as handle:
        np.save(handle, np.asarray(array), allow_pickle=False)


def write_matrix_csv(
    path: str | Path,
    matrix: np.ndarray,
    row_ids: Sequence[str],
    column_names: Sequence[str],
    index_name: str,
) -> None:
    array = np.asarray(matrix)
    if array.shape != (len(row_ids), len(column_names)):
        raise ValueError(
            f"matrix shape {array.shape} does not match rows={len(row_ids)} "
            f"columns={len(column_names)}"
        )
    fields = [index_name, *column_names]
    rows = [
        {
            index_name: row_id,
            **{column: array[row_index, column_index] for column_index, column in enumerate(column_names)},
        }
        for row_index, row_id in enumerate(row_ids)
    ]
    write_csv(path, fields, rows)


def sha256_file(path: str | Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def atomic_replace_directory(staging: Path, destination: Path) -> None:
    """Replace destination with staging after a completed write."""

    ensure_dir(destination.parent)
    if destination.exists():
        backup = destination.with_name(f".{destination.name}.old-{os.getpid()}")
        if backup.exists():
            import shutil

            shutil.rmtree(backup)
        os.replace(destination, backup)
        try:
            os.replace(staging, destination)
        except Exception:
            os.replace(backup, destination)
            raise
        import shutil

        shutil.rmtree(backup)
    else:
        os.replace(staging, destination)
