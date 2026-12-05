"""Deterministic report writers and replay hashing helpers."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np


def _canonical(value: Any, ndigits: int = 12) -> Any:
    if isinstance(value, dict):
        return {str(k): _canonical(v, ndigits) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonical(v, ndigits) for v in value]
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.ndarray,)):
        return _canonical(value.tolist(), ndigits)
    if isinstance(value, float):
        if not np.isfinite(value):
            return None
        if value == 0.0:
            return 0.0
        # Round to ``ndigits`` significant figures (not decimal places) so that
        # very small dark-facet values keep their precision and byte output is
        # still stable across runs.
        digits = ndigits - int(math.floor(math.log10(abs(value)))) - 1
        rounded = round(value, digits)
        if rounded == 0.0:
            return 0.0
        return rounded
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def dump_json(path: str | Path, obj: Any, ndigits: int = 12) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_canonical(obj, ndigits), ensure_ascii=False, indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")
    return path


def write_csv(path: str | Path, header: list[str], rows: list[list[Any]],
              float_fmt: str = "%.10g") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            out = []
            for cell in row:
                if isinstance(cell, (np.floating, float)):
                    out.append(float_fmt % float(cell))
                elif isinstance(cell, (np.integer,)):
                    out.append(int(cell))
                else:
                    out.append(cell)
            writer.writerow(out)
    return path


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


REPORT_SUFFIXES = {".json", ".csv", ".txt", ".jsonl"}


def hash_report_tree(report_dir: str | Path) -> dict[str, str]:
    """Relative-path -> sha256 for every report file (sorted, deterministic)."""
    root = Path(report_dir)
    hashes: dict[str, str] = {}
    if not root.exists():
        return hashes
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in REPORT_SUFFIXES):
        hashes = {**hashes, str(path.relative_to(root)): sha256_file(path)}
    return dict(sorted(hashes.items()))


def write_text(path: str | Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8", newline="\n")
    return path
