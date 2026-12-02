from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable


def round_ms(value: float | int) -> int:
    """Round to the nearest integer millisecond without banker's rounding."""
    if value < 0:
        return -int(math.floor(-float(value) + 0.5))
    return int(math.floor(float(value) + 0.5))


def clean_number(value: float, digits: int = 6) -> float:
    result = round(float(value), digits)
    return 0.0 if result == 0 else result


def json_default(value: Any) -> Any:
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def dumps_canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=json_default,
    )


def write_json(path: str | Path, value: Any, *, canonical: bool = False) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if canonical:
        text = dumps_canonical(value)
    else:
        text = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
            default=json_default,
        )
    target.write_text(text + "\n", encoding="utf-8")


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(dumps_canonical(row))
            handle.write("\n")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def sha256_file(path: str | Path, *, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def dataset_fingerprint(manifest_path: str | Path, file_paths: Iterable[str | Path]) -> str:
    digest = hashlib.sha256()
    digest.update(sha256_file(manifest_path).encode("ascii"))
    content_hashes = sorted(
        sha256_file(path)
        for path in file_paths
        if Path(path).exists() and not Path(path).samefile(manifest_path)
    )
    for content_hash in content_hashes:
        digest.update(b"\0")
        digest.update(content_hash.encode("ascii"))
    return digest.hexdigest()


def files_fingerprint(file_paths: Iterable[str | Path]) -> str:
    digest = hashlib.sha256()
    content_hashes = sorted(
        sha256_file(path)
        for path in file_paths
        if Path(path).exists()
    )
    for content_hash in content_hashes:
        digest.update(content_hash.encode("ascii"))
        digest.update(b"\0")
    return digest.hexdigest()


def safe_relpath(root: str | Path, path: str | Path) -> str:
    return os.path.relpath(Path(path), Path(root)).replace(os.sep, "/")


def robust_scale(values: Any, *, floor: float = 1e-12):
    import numpy as np

    values = np.asarray(values, dtype=np.float64)
    median = float(np.median(values)) if values.size else 0.0
    mad = float(np.median(np.abs(values - median))) if values.size else 0.0
    return max(1.4826 * mad, floor)


def normalize_robust(values: Any) -> Any:
    import numpy as np

    values = np.asarray(values, dtype=np.float64)
    scale = robust_scale(values)
    normalized = (values - np.median(values)) / scale
    return np.maximum(normalized, 0.0)

