from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image

from .errors import PipelineError


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_array(values: np.ndarray) -> str:
    array = np.ascontiguousarray(values)
    digest = hashlib.sha256()
    digest.update(str(array.dtype).encode("ascii"))
    digest.update(str(array.shape).encode("ascii"))
    digest.update(array.tobytes())
    return digest.hexdigest()


def read_json(path: str | Path, field: str = "json") -> Any:
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError as exc:
        raise PipelineError("FILE_MISSING", field, f"File does not exist: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PipelineError(
            "JSON_FORMAT_INVALID",
            field,
            f"Invalid JSON at line {exc.lineno}, column {exc.colno}",
            {"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    except OSError as exc:
        raise PipelineError("FILE_READ_FAILED", field, str(exc), {"path": str(path)}) from exc


def write_json(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=str(destination.parent)
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(temporary, destination)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_gray_image(path: str | Path, field: str) -> dict[str, Any]:
    source = Path(path)
    if not source.exists():
        raise PipelineError("IMAGE_MISSING", field, f"Image does not exist: {source}")
    try:
        with Image.open(source) as image:
            mode = image.mode
            image.load()
            raw = np.array(image)
    except OSError as exc:
        raise PipelineError(
            "IMAGE_READ_FAILED", field, str(exc), {"path": str(source)}
        ) from exc

    if raw.ndim != 2:
        raise PipelineError(
            "IMAGE_CHANNEL_UNSUPPORTED",
            field,
            "Expected a single-channel grayscale image",
            {"shape": list(raw.shape), "mode": mode},
        )
    if not np.issubdtype(raw.dtype, np.integer):
        raise PipelineError(
            "IMAGE_DTYPE_UNSUPPORTED",
            field,
            "Expected an integer grayscale image",
            {"dtype": str(raw.dtype), "mode": mode},
        )

    raw_i64 = raw.astype(np.int64)
    file_bit_depth = _infer_file_bit_depth(mode, raw_i64)
    declared_scale = 65535.0 if file_bit_depth == 16 else 255.0
    normalized = np.clip(raw_i64.astype(np.float64) / declared_scale, 0.0, 1.0)
    return {
        "array": normalized,
        "raw": raw_i64,
        "mode": mode,
        "dtype": str(raw.dtype),
        "file_bit_depth": file_bit_depth,
        "min_code": int(raw_i64.min()),
        "max_code": int(raw_i64.max()),
        "shape": [int(raw.shape[0]), int(raw.shape[1])],
        "path": str(source),
        "sha256": sha256_file(source),
    }


def _infer_file_bit_depth(mode: str, raw: np.ndarray) -> int | None:
    if mode in {"L", "P"}:
        return 8
    if mode in {"I;16", "I;16B", "I;16L", "I;16N"}:
        return 16
    if mode == "I":
        # Pillow uses mode I for some 16-bit PNG files and for 32-bit TIFF.
        # The observed range disambiguates the supported cases.
        if raw.min() >= 0 and raw.max() <= 65535:
            return 16
        return None
    if raw.min() >= 0 and raw.max() <= 255:
        return 8
    if raw.min() >= 0 and raw.max() <= 65535:
        return 16
    return None


def save_gray_image(path: str | Path, values: np.ndarray, bit_depth: int) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(values, 0.0, 1.0)
    if bit_depth == 8:
        data = np.rint(clipped * 255.0).astype(np.uint8)
        image = Image.fromarray(data, mode="L")
    elif bit_depth == 16:
        data = np.rint(clipped * 65535.0).astype(np.uint16)
        image = Image.fromarray(data)
    else:
        raise ValueError(f"Unsupported bit depth: {bit_depth}")
    image.save(destination, format="PNG")


def save_centered_residual(path: str | Path, residual: np.ndarray, bit_depth: int = 8) -> None:
    """Save a signed residual with zero mapped to mid-gray."""
    amplitude = max(float(np.max(np.abs(residual))), 1e-12)
    centered = 0.5 + 0.5 * residual / amplitude
    save_gray_image(path, centered, bit_depth)


def normalize_kernel(kernel: np.ndarray) -> np.ndarray:
    values = np.maximum(np.asarray(kernel, dtype=np.float64), 0.0)
    total = float(values.sum())
    if not math.isfinite(total) or total <= 0.0:
        raise ValueError("Kernel has no positive finite energy")
    return values / total


def odd_size(value: int) -> int:
    return value if value % 2 == 1 else value + 1


def circular_angle_difference(a: np.ndarray | Iterable[float], b: np.ndarray | Iterable[float] | float) -> np.ndarray:
    av = np.asarray(a, dtype=np.float64)
    bv = np.asarray(b, dtype=np.float64)
    return np.abs((av - bv + 90.0) % 180.0 - 90.0)


def angular_range(angles: Iterable[float]) -> float:
    values = np.asarray([value for value in angles if np.isfinite(value)], dtype=np.float64)
    if values.size < 2:
        return 0.0
    doubled = np.deg2rad(2.0 * values)
    mean_angle = 0.5 * math.degrees(math.atan2(float(np.sin(doubled).mean()), float(np.cos(doubled).mean())))
    return float(np.max(circular_angle_difference(values, mean_angle)))


def pi_to_json(value: float) -> float | None:
    if not math.isfinite(value):
        return None
    return float(value)


def ensure_odd_kernel(kernel: np.ndarray, target_shape: tuple[int, int]) -> np.ndarray:
    output = np.zeros(target_shape, dtype=np.float64)
    h, w = kernel.shape
    th, tw = target_shape
    y0 = (th - h) // 2
    x0 = (tw - w) // 2
    source_y0 = max(0, -y0)
    source_x0 = max(0, -x0)
    target_y0 = max(0, y0)
    target_x0 = max(0, x0)
    copy_h = min(h - source_y0, th - target_y0)
    copy_w = min(w - source_x0, tw - target_x0)
    if copy_h > 0 and copy_w > 0:
        output[target_y0 : target_y0 + copy_h, target_x0 : target_x0 + copy_w] = kernel[
            source_y0 : source_y0 + copy_h, source_x0 : source_x0 + copy_w
        ]
    return output


def load_kernel_file(path: str | Path, field: str) -> np.ndarray:
    source = Path(path)
    if not source.exists():
        raise PipelineError("KERNEL_TRUTH_MISSING", field, f"Kernel truth does not exist: {source}")
    suffix = source.suffix.lower()
    try:
        if suffix == ".npy":
            values = np.load(source, allow_pickle=False)
        elif suffix == ".json":
            payload = read_json(source, field)
            if isinstance(payload, dict):
                payload = payload.get("kernel", payload.get("values", payload.get("data")))
            values = np.asarray(payload, dtype=np.float64)
        elif suffix in {".png", ".tif", ".tiff"}:
            loaded = read_gray_image(source, field)
            values = loaded["array"]
        else:
            raise PipelineError(
                "KERNEL_TRUTH_FORMAT_UNSUPPORTED",
                field,
                f"Unsupported kernel file extension: {suffix}",
            )
    except PipelineError:
        raise
    except Exception as exc:
        raise PipelineError(
            "KERNEL_TRUTH_INVALID",
            field,
            f"Could not read kernel truth: {exc}",
            {"path": str(source)},
        ) from exc

    values = np.asarray(values, dtype=np.float64)
    if values.ndim != 2 or min(values.shape) < 3:
        raise PipelineError(
            "KERNEL_TRUTH_INVALID",
            field,
            "Kernel truth must be a 2-D array of at least 3 x 3",
            {"shape": list(values.shape)},
        )
    if not np.all(np.isfinite(values)) or float(values.max()) < 0.0:
        raise PipelineError(
            "KERNEL_TRUTH_INVALID",
            field,
            "Kernel truth must contain finite non-negative values",
        )
    if float(values.sum()) <= 0.0:
        raise PipelineError(
            "KERNEL_TRUTH_INVALID", field, "Kernel truth has zero total energy"
        )
    return normalize_kernel(values)


def json_safe_number(value: float) -> float | None:
    return float(value) if math.isfinite(float(value)) else None


def json_ready(value: Any) -> Any:
    """Recursively convert NumPy scalars/arrays into JSON-safe containers."""
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    if isinstance(value, np.ndarray):
        return [json_ready(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value
