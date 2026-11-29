"""Input discovery, robust tabular loading, WAV decoding, and archive helpers."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import wave
from pathlib import Path
from typing import Any, Iterable

import numpy as np


class WavReadError(ValueError):
    """A WAV cannot satisfy the mono 16-bit PCM contract."""


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def find_manifest(batch_dir: Path) -> tuple[Path | None, dict[str, Any]]:
    for name in ("manifest.json", "batch.json"):
        path = batch_dir / name
        if path.is_file():
            payload = read_json(path)
            if not isinstance(payload, dict):
                raise ValueError(f"{path.name} 根节点必须是 JSON 对象")
            return path, payload
    return None, {}


def find_table(
    batch_dir: Path,
    manifest: dict[str, Any],
    manifest_keys: Iterable[str],
    candidates: Iterable[str],
) -> Path | None:
    for key in manifest_keys:
        value = manifest.get(key)
        if isinstance(value, str) and value.strip():
            path = (batch_dir / value).resolve()
            if path.is_file():
                return path
    for name in candidates:
        path = batch_dir / name
        if path.is_file():
            return path
    return None


def load_records(path: Path | None, root_key: str) -> list[dict[str, Any]]:
    if path is None:
        return []
    if path.suffix.casefold() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    payload = read_json(path)
    if isinstance(payload, dict):
        aliases = {
            "notes": ("notes", "annotations", "items", "records"),
            "pairs": ("pairs", "pairings", "comparisons", "items", "records"),
        }.get(root_key, (root_key, "items", "records"))
        payload = next(
            (payload[key] for key in aliases if key in payload),
            [],
        )
    if not isinstance(payload, list):
        raise ValueError(f"{path.name} 必须包含数组 {root_key}")
    records: list[dict[str, Any]] = []
    for item in payload:
        if isinstance(item, dict):
            records.append(dict(item))
    if len(records) != len(payload):
        raise ValueError(f"{path.name} 的 {root_key} 只能包含对象")
    return records


def first_present(record: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in record and record[key] is not None and str(record[key]).strip() != "":
            return record[key]
    return None


def parse_int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("布尔值不是合法整数")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError("必须是整数")
        return int(value)
    text = str(value).strip()
    number = float(text)
    if not math.isfinite(number) or not number.is_integer():
        raise ValueError("必须是整数")
    return int(number)


def parse_float(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("布尔值不是合法数值")
    number = float(str(value).strip())
    if not math.isfinite(number):
        raise ValueError("必须是有限数值")
    return number


def estimate_pitch_hz(record: dict[str, Any]) -> tuple[float | None, str | None]:
    value = first_present(record, ("pitch_hz", "frequency_hz", "frequency", "pitch"))
    if value is not None:
        return parse_float(value), None
    midi = first_present(record, ("midi_note", "midi"))
    if midi is not None:
        note_number = parse_float(midi)
        return 440.0 * (2.0 ** ((note_number - 69.0) / 12.0)), None
    return None, "缺少 pitch_hz 或 midi_note"


def normalize_variant(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().casefold()
    mapping = {
        "before": "before",
        "pre": "before",
        "original": "before",
        "a": "before",
        "改良前": "before",
        "改前": "before",
        "before_improvement": "before",
        "after": "after",
        "post": "after",
        "modified": "after",
        "b": "after",
        "改良后": "after",
        "改后": "after",
        "after_improvement": "after",
    }
    return mapping.get(text, text)


def resolve_audio_path(batch_dir: Path, audio_dir: Path, value: Any) -> Path:
    text = str(value).strip()
    candidate = Path(text)
    if candidate.is_absolute():
        return candidate.resolve()
    direct = (batch_dir / candidate).resolve()
    if direct.is_file():
        return direct
    return (audio_dir / candidate).resolve()


def read_mono_pcm16(
    path: Path, expected_sample_rate: int, expected_channels: int
) -> tuple[np.ndarray, dict[str, Any]]:
    """Decode a PCM WAV while enforcing the batch's formal audio contract."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frame_count = handle.getnframes()
            compression = handle.getcomptype()
            raw = handle.readframes(frame_count)
    except (OSError, wave.Error) as exc:
        raise WavReadError(f"无法读取 WAV: {exc}") from exc

    if compression != "NONE":
        raise WavReadError(f"不支持的 WAV 压缩格式: {compression}")
    if sample_rate != expected_sample_rate:
        raise WavReadError(
            f"采样率 {sample_rate} Hz 与批次要求 {expected_sample_rate} Hz 不一致"
        )
    if channels != expected_channels:
        raise WavReadError(
            f"声道数 {channels} 与批次要求 {expected_channels} 不一致"
        )
    if channels != 1:
        raise WavReadError(f"当前分析器仅接受单声道，实际为 {channels} 声道")
    if sample_width != 2:
        raise WavReadError(f"要求 16-bit PCM，实际采样位宽为 {sample_width * 8}-bit")

    samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if samples.size != frame_count:
        raise WavReadError("WAV 帧数与解码采样数不一致")
    metadata = {
        "sample_rate": sample_rate,
        "channels": channels,
        "sample_width_bits": sample_width * 8,
        "frame_count": frame_count,
        "duration_s": frame_count / sample_rate if sample_rate else 0.0,
    }
    return samples, metadata


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
