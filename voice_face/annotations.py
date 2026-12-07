"""Phoneme boundary loading and energy-weighted mapping to frame slots."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError, E_ANNOTATION, E_INPUT
from .util import file_sha256, load_json


@dataclass(frozen=True)
class PhonemeInterval:
    index: int
    phoneme: str
    start_sec: float
    end_sec: float


@dataclass(frozen=True)
class FramePhonemeMap:
    intervals: tuple[PhonemeInterval, ...]
    primary_names: tuple[str, ...]
    primary_interval_indices: tuple[int, ...]
    weights_by_name: tuple[dict[str, float], ...]
    interval_frames: dict[int, tuple[int, ...]]
    boundary_frames: tuple[int, ...]
    unlabeled_frames: tuple[int, ...]
    source_path: str
    source_sha256: str

    def to_summary(self) -> dict[str, Any]:
        return {
            "source_sha256": self.source_sha256,
            "interval_count": len(self.intervals),
            "boundary_frame_count": len(self.boundary_frames),
            "unlabeled_frame_count": len(self.unlabeled_frames),
        }


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _number(
    value: Any, label: str, source: Path, index: int
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise BusinessError(
            E_ANNOTATION,
            f"音素标注 {source.name} 第 {index} 条的 {label} 不是数值",
            component=f"intervals[{index}].{label}",
        )
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise BusinessError(
            E_ANNOTATION,
            f"音素标注 {source.name} 第 {index} 条的 {label} 不是数值",
            component=f"intervals[{index}].{label}",
        ) from None
    if not math.isfinite(number):
        raise BusinessError(
            E_ANNOTATION,
            f"音素标注 {source.name} 第 {index} 条的 {label} 不是有限数值",
            component=f"intervals[{index}].{label}",
        )
    return number


def _parse_intervals_json(source: Path) -> list[tuple[str, float, float]]:
    if not source.is_file():
        raise BusinessError(E_INPUT, f"音素标注文件不存在: {source}")
    try:
        root_value = load_json(source)
    except (OSError, ValueError) as exc:
        raise BusinessError(
            E_ANNOTATION, f"音素标注 JSON 无法解析: {exc}"
        ) from None
    if isinstance(root_value, list):
        raw_intervals = root_value
    elif isinstance(root_value, dict):
        raw_intervals = _first_present(
            root_value,
            "phoneme_intervals",
            "phone_intervals",
            "intervals",
            "phonemes",
            "phones",
            "segments",
        )
        if raw_intervals is None and isinstance(root_value.get("boundaries"), list):
            boundaries = root_value["boundaries"]
            labels = root_value.get("labels")
            if isinstance(labels, list) and len(labels) == len(boundaries) - 1:
                raw_intervals = [
                    {
                        "phoneme": labels[index],
                        "start": boundaries[index],
                        "end": boundaries[index + 1],
                    }
                    for index in range(len(labels))
                ]
            else:
                raw_intervals = boundaries
        if raw_intervals is None:
            raise BusinessError(
                E_ANNOTATION,
                "音素标注 JSON 缺少 phoneme_intervals / intervals",
            )
    else:
        raise BusinessError(
            E_ANNOTATION, "音素标注 JSON 根节点必须为数组或对象"
        )
    if isinstance(raw_intervals, dict):
        raw_intervals = [
            {
                "phoneme": phoneme,
                "start": value[0] if isinstance(value, (list, tuple)) else value.get("start"),
                "end": value[1] if isinstance(value, (list, tuple)) else value.get("end"),
            }
            for phoneme, value in raw_intervals.items()
            if isinstance(value, (list, tuple, dict))
        ]
    if not isinstance(raw_intervals, (list, tuple)) or not raw_intervals:
        raise BusinessError(E_ANNOTATION, "音素标注区间为空")
    parsed: list[tuple[str, float, float]] = []
    for index, item in enumerate(raw_intervals):
        if not isinstance(item, dict):
            raise BusinessError(
                E_ANNOTATION,
                f"第 {index} 条音素标注必须为对象",
                component=f"intervals[{index}]",
            )
        phoneme_raw = _first_present(
            item, "phoneme", "label", "symbol", "ipa", "phone", "name"
        )
        if phoneme_raw is None or not str(phoneme_raw).strip():
            raise BusinessError(
                E_ANNOTATION,
                f"第 {index} 条音素标注缺少音素名",
                component=f"intervals[{index}].phoneme",
            )
        start_raw = _first_present(item, "start", "start_sec", "start_time", "from")
        end_raw = _first_present(item, "end", "end_sec", "end_time", "to")
        if start_raw is None or end_raw is None:
            raise BusinessError(
                E_ANNOTATION,
                f"第 {index} 条音素标注缺少起止时间",
                component=f"intervals[{index}]",
            )
        start = _number(start_raw, "start", source, index)
        end = _number(end_raw, "end", source, index)
        parsed.append((str(phoneme_raw).strip().upper(), start, end))
    return parsed


def _parse_intervals_csv(source: Path) -> list[tuple[str, float, float]]:
    if not source.is_file():
        raise BusinessError(E_INPUT, f"音素标注文件不存在: {source}")
    try:
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, csv.Error, UnicodeError) as exc:
        raise BusinessError(
            E_ANNOTATION, f"音素标注 CSV 无法解析: {exc}"
        ) from None
    if not rows:
        raise BusinessError(E_ANNOTATION, "音素标注区间为空")
    parsed: list[tuple[str, float, float]] = []
    normalized_rows = [{str(key).strip().lower(): value for key, value in row.items()} for row in rows]
    for index, row in enumerate(normalized_rows):
        phoneme_raw = _first_present(
            row, "phoneme", "label", "symbol", "ipa", "phone", "name"
        )
        start_raw = _first_present(row, "start", "start_sec", "start_time", "from")
        end_raw = _first_present(row, "end", "end_sec", "end_time", "to")
        if not phoneme_raw or start_raw is None or end_raw is None:
            raise BusinessError(
                E_ANNOTATION,
                f"音素标注 CSV 第 {index + 2} 行缺少 phoneme/start/end",
                component=f"row[{index + 2}]",
            )
        parsed.append(
            (
                str(phoneme_raw).strip().upper(),
                _number(start_raw, "start", source, index),
                _number(end_raw, "end", source, index),
            )
        )
    return parsed


def load_phoneme_intervals(
    path: str | Path, duration_sec: float
) -> tuple[list[PhonemeInterval], str]:
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".json":
        parsed = _parse_intervals_json(source)
    elif suffix in {".csv", ".tsv"}:
        parsed = _parse_intervals_csv(source)
    else:
        raise BusinessError(
            E_ANNOTATION, f"不支持的音素标注格式: {source.suffix}"
        )

    if duration_sec <= 0:
        raise BusinessError(E_ANNOTATION, "语音时长无效，无法映射音素边界")
    ordered = sorted(parsed, key=lambda item: (item[1], item[2]))
    intervals: list[PhonemeInterval] = []
    previous_end = -math.inf
    for index, (phoneme, start, end) in enumerate(ordered):
        if start < 0:
            raise BusinessError(
                E_ANNOTATION,
                f"音素 {phoneme} 的起始时间不能为负数: {start:g}",
                component=f"intervals[{index}].start",
            )
        if end <= start:
            raise BusinessError(
                E_ANNOTATION,
                f"音素 {phoneme} 的结束时间必须大于起始时间",
                component=f"intervals[{index}]",
            )
        if start > duration_sec:
            raise BusinessError(
                E_ANNOTATION,
                f"音素 {phoneme} 的区间超出语音时长",
                component=f"intervals[{index}]",
            )
        if start < previous_end - 1e-9:
            raise BusinessError(
                E_ANNOTATION,
                f"音素 {phoneme} 的区间与前一音素重叠",
                component=f"intervals[{index}]",
            )
        clipped_end = min(end, duration_sec)
        if clipped_end <= start:
            continue
        intervals.append(
            PhonemeInterval(
                index=len(intervals),
                phoneme=phoneme,
                start_sec=float(start),
                end_sec=float(clipped_end),
            )
        )
        previous_end = end
    if not intervals:
        raise BusinessError(E_ANNOTATION, "音素标注没有落在语音范围内的区间")
    return intervals, file_sha256(source)


def map_intervals_to_frames(
    intervals: list[PhonemeInterval],
    samples: np.ndarray,
    sample_rate: int,
    hop_samples: int,
    frame_count: int,
    source_path: str | Path,
    source_sha256: str,
) -> FramePhonemeMap:
    """Map intervals onto hop-sized frame slots.

    A frame crossed by a boundary receives one weight per overlapping phoneme.
    Weights are proportional to the short-time energy inside each phoneme's
    portion. If both portions are silent, duration is used as a fallback.
    """

    samples_per_frame = hop_samples
    if frame_count <= 0:
        raise BusinessError(E_ANNOTATION, "帧数为零，无法映射音素边界")
    frame_entries: list[list[tuple[PhonemeInterval, float, float]]] = [
        [] for _ in range(frame_count)
    ]
    interval_frames: dict[int, list[int]] = {item.index: [] for item in intervals}

    for interval in intervals:
        start_sample = max(0, int(math.floor(interval.start_sec * sample_rate)))
        end_sample = min(
            samples.size, int(math.ceil(interval.end_sec * sample_rate))
        )
        if end_sample <= start_sample:
            continue
        first_frame = min(frame_count - 1, start_sample // samples_per_frame)
        last_frame = min(frame_count - 1, (end_sample - 1) // samples_per_frame)
        for frame_index in range(first_frame, last_frame + 1):
            frame_start = frame_index * samples_per_frame
            frame_end = min(frame_start + samples_per_frame, samples.size)
            overlap_start = max(start_sample, frame_start)
            overlap_end = min(end_sample, frame_end)
            if overlap_end <= overlap_start:
                continue
            portion = samples[overlap_start:overlap_end]
            energy_value = float(np.sum(np.square(portion)))
            duration = (overlap_end - overlap_start) / sample_rate
            frame_entries[frame_index].append(
                (interval, energy_value, duration)
            )
            interval_frames[interval.index].append(frame_index)

    primary_names: list[str] = []
    primary_indices: list[int] = []
    weights_by_name: list[dict[str, float]] = []
    boundary_frames: list[int] = []
    unlabeled_frames: list[int] = []

    for frame_index, entries in enumerate(frame_entries):
        if not entries:
            primary_names.append("SIL")
            primary_indices.append(-1)
            weights_by_name.append({"SIL": 1.0})
            unlabeled_frames.append(frame_index)
            continue
        total_energy = sum(item[1] for item in entries)
        if total_energy > 0:
            raw_weights = [item[1] for item in entries]
        else:
            raw_weights = [item[2] for item in entries]
        total_weight = sum(raw_weights)
        if total_weight <= 0:
            raw_weights = [1.0 for _ in entries]
            total_weight = float(len(entries))
        normalized = [float(weight / total_weight) for weight in raw_weights]

        by_name: dict[str, float] = {}
        for (interval, _, _), weight in zip(entries, normalized):
            by_name[interval.phoneme] = by_name.get(interval.phoneme, 0.0) + weight
        weights_by_name.append(by_name)
        primary_position = int(np.argmax(normalized))
        primary_names.append(entries[primary_position][0].phoneme)
        primary_indices.append(entries[primary_position][0].index)
        if len(entries) > 1:
            boundary_frames.append(frame_index)

    return FramePhonemeMap(
        intervals=tuple(intervals),
        primary_names=tuple(primary_names),
        primary_interval_indices=tuple(primary_indices),
        weights_by_name=tuple(weights_by_name),
        interval_frames={
            index: tuple(sorted(set(frames)))
            for index, frames in interval_frames.items()
        },
        boundary_frames=tuple(boundary_frames),
        unlabeled_frames=tuple(unlabeled_frames),
        source_path=str(source_path),
        source_sha256=source_sha256,
    )
