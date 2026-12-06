from __future__ import annotations

import csv
import hashlib
import json
import math
import wave
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


REPO_ROOT = Path(__file__).resolve().parent.parent


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: str | Path, payload: Any, *, sort_keys: bool = False) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(to_native(payload), handle, ensure_ascii=False, indent=2, sort_keys=sort_keys)
        handle.write("\n")
    return target


def read_csv(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(
    path: str | Path,
    rows: Sequence[dict[str, Any]],
    fieldnames: Sequence[str] | None = None,
) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    if not rows and fieldnames is None:
        fieldnames = []
    elif fieldnames is None:
        fieldnames = list(rows[0].keys())
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(to_native(row))
    return target


def to_native(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): to_native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_native(item) for item in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def write_wav(path: str | Path, audio: np.ndarray, sample_rate: int) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    signal = np.asarray(audio, dtype=np.float64)
    if signal.ndim == 1:
        channels = 1
        interleaved = signal
    elif signal.ndim == 2:
        channels = signal.shape[1]
        interleaved = signal.ravel()
    else:
        raise ValueError("audio must be 1D or 2D array")
    if not np.all(np.isfinite(interleaved)):
        raise ValueError("audio contains non-finite samples")
    clipped = np.clip(interleaved, -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(int(sample_rate))
        writer.writeframes(pcm.tobytes())
    return target


def read_wav(path: str | Path) -> tuple[np.ndarray, int, int]:
    with wave.open(str(path), "rb") as reader:
        sample_rate = reader.getframerate()
        channels = reader.getnchannels()
        sample_width = reader.getsampwidth()
        frame_count = reader.getnframes()
        raw = reader.readframes(frame_count)
    if sample_width != 2:
        raise ValueError(f"unsupported sample width {sample_width} in {path}")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels)
    return data, int(sample_rate), int(channels)


def moving_average(values: np.ndarray, window: int) -> np.ndarray:
    if window <= 1:
        return np.asarray(values, dtype=float)
    window = int(window)
    kernel = np.ones(window, dtype=float) / window
    padded = np.pad(values, (window // 2, window - 1 - window // 2), mode="edge")
    return np.convolve(padded, kernel, mode="valid")[: len(values)]


def median_filter_1d(values: np.ndarray, window: int = 3) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    if window <= 1:
        return values.copy()
    radius = window // 2
    padded = np.pad(values, radius, mode="edge")
    output = np.empty_like(values)
    for index in range(len(values)):
        output[index] = np.median(padded[index : index + window])
    return output


def wrap_phase(value: np.ndarray | float, period: float) -> np.ndarray | float:
    return (np.asarray(value, dtype=float) + period / 2.0) % period - period / 2.0


def circular_median_phase(times: np.ndarray, period: float) -> float:
    phases = np.asarray(times, dtype=float) % period
    angles = 2.0 * np.pi * phases / period
    mean_angle = math.atan2(float(np.mean(np.sin(angles))), float(np.mean(np.cos(angles))))
    phase = (mean_angle * period / (2.0 * np.pi)) % period
    candidates = list(phases) + [phase]
    best_phase = phase
    best_score = float("inf")
    for candidate in candidates:
        residuals = wrap_phase(times - candidate, period)
        score = float(np.median(np.abs(residuals)))
        if score < best_score:
            best_score = score
            best_phase = float(candidate)
    return best_phase % period


def parabolic_peak(values: np.ndarray, index: int) -> tuple[float, float]:
    """Return interpolated peak offset in samples and refined value."""
    if index <= 0 or index >= len(values) - 1:
        return 0.0, float(values[index])
    left = float(values[index - 1])
    center = float(values[index])
    right = float(values[index + 1])
    denominator = left - 2.0 * center + right
    if abs(denominator) < 1e-12:
        return 0.0, center
    offset = 0.5 * (left - right) / denominator
    offset = float(np.clip(offset, -1.0, 1.0))
    refined = center - 0.25 * (left - right) * offset
    return offset, refined


def next_power_of_two(value: int) -> int:
    return 1 << max(0, int(value) - 1).bit_length()


def safe_float(value: Any, default: float | None = None) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(result):
        return default
    return result


def format_float(value: float | None, digits: int = 6) -> Any:
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    return round(value, digits)


def flatten_dict(payload: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in payload.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            result.update(flatten_dict(value, path))
        elif isinstance(value, (list, tuple)):
            result[path] = json.dumps(to_native(value), ensure_ascii=False, sort_keys=True)
        else:
            result[path] = to_native(value)
    return result
