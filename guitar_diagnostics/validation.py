"""Strict input validation for recordings and template/round consistency."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .audio import AudioFormatError, read_pcm16_wav


@dataclass
class ValidationIssue:
    code: str
    field: str
    location: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "field": self.field,
            "location": self.location,
            "message": self.message,
        }


class RecordingInputError(ValueError):
    def __init__(self, issues: list[ValidationIssue]):
        self.issues = issues
        super().__init__("; ".join(issue.message for issue in issues))


def load_and_validate_recording(
    wav_path: Path,
    metadata_path: Path,
    templates: dict[str, Any],
    rounds: dict[str, Any],
) -> tuple[Any, dict[str, Any]]:
    issues: list[ValidationIssue] = []
    if not wav_path.exists():
        issues.append(
            ValidationIssue(
                "MISSING_WAV", "wav", str(wav_path), f"录音不存在: {wav_path}"
            )
        )
    if not metadata_path.exists():
        issues.append(
            ValidationIssue(
                "MISSING_METADATA",
                "metadata",
                str(metadata_path),
                f"录音元数据不存在: {metadata_path}",
            )
        )
    if issues:
        raise RecordingInputError(issues)
    try:
        recording = read_pcm16_wav(wav_path)
    except AudioFormatError as exc:
        raise RecordingInputError(
            [
                ValidationIssue(
                    "AUDIO_FORMAT_INVALID", "wav", str(wav_path), str(exc)
                )
            ]
        ) from exc

    try:
        with metadata_path.open("r", encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RecordingInputError(
            [
                ValidationIssue(
                    "METADATA_INVALID",
                    "metadata",
                    f"{metadata_path}:1",
                    f"元数据 JSON 无法解析: {exc}",
                )
            ]
        ) from exc
    if not isinstance(metadata, dict):
        raise RecordingInputError(
            [
                ValidationIssue(
                    "METADATA_INVALID",
                    "metadata",
                    str(metadata_path),
                    "元数据根节点必须是对象",
                )
            ]
        )

    n_samples = int(recording.frame_count)
    nyquist = recording.sample_rate / 2.0
    expected_sr = int(templates.get("sample_rate", 0))
    round_sr = int(rounds.get("sample_rate", 0))
    meta_sr = metadata.get("sample_rate")
    if meta_sr != recording.sample_rate or recording.sample_rate != expected_sr:
        issues.append(
            ValidationIssue(
                "SAMPLE_RATE_MISMATCH",
                "sample_rate",
                str(metadata_path),
                (
                    "采样率与生成参数不符: "
                    f"wav={recording.sample_rate}, metadata={meta_sr}, "
                    f"templates={expected_sr}, rounds={round_sr}"
                ),
            )
        )
    if recording.channels != int(metadata.get("channels", 0)):
        issues.append(
            ValidationIssue(
                "CHANNEL_MISMATCH",
                "channels",
                str(metadata_path),
                f"声道声明不符: wav={recording.channels}, metadata={metadata.get('channels')}",
            )
        )
    if int(metadata.get("total_samples", -1)) != n_samples:
        issues.append(
            ValidationIssue(
                "LENGTH_MISMATCH",
                "total_samples",
                str(metadata_path),
                f"总采样点声明 {metadata.get('total_samples')}，实际 {n_samples}",
            )
        )

    for required in ("recording_id", "luthier_id", "round_id", "position"):
        if not metadata.get(required):
            issues.append(
                ValidationIssue(
                    "MISSING_FIELD",
                    required,
                    str(metadata_path),
                    f"缺少必填字段 {required}",
                )
            )
    if metadata.get("position") not in {"occluded", "near_panel"}:
        issues.append(
            ValidationIssue(
                "INVALID_POSITION",
                "position",
                str(metadata_path),
                f"position 非法: {metadata.get('position')!r}",
            )
        )
    if metadata.get("recording_id") != wav_path.stem:
        issues.append(
            ValidationIssue(
                "RECORDING_ID_MISMATCH",
                "recording_id",
                str(metadata_path),
                f"元数据 recording_id={metadata.get('recording_id')!r} 与文件名不符",
            )
        )
    round_records = {
        str(item["recording_id"]): item for item in rounds.get("recordings", [])
    }
    round_keys = {
        (str(item["luthier_id"]), str(item["round_id"]))
        for item in rounds.get("recordings", [])
    }
    if (str(metadata.get("luthier_id")), str(metadata.get("round_id"))) not in round_keys:
        issues.append(
            ValidationIssue(
                "ROUND_NOT_FOUND",
                "luthier_id/round_id",
                str(metadata_path),
                "录音轮次不在本地轮次配置中",
            )
        )
    expected_recording = round_records.get(str(metadata.get("recording_id")))
    if expected_recording is None:
        issues.append(
            ValidationIssue(
                "RECORDING_NOT_IN_ROUNDS",
                "recording_id",
                str(metadata_path),
                "录音不在本地轮次配置中",
            )
        )
    elif (
        expected_recording.get("position") != metadata.get("position")
        or expected_recording.get("luthier_id") != metadata.get("luthier_id")
        or expected_recording.get("round_id") != metadata.get("round_id")
    ):
        issues.append(
            ValidationIssue(
                "ROUND_METADATA_MISMATCH",
                "luthier_id/round_id/position",
                str(metadata_path),
                "元数据中的制琴师、轮次或录音位置与轮次配置不符",
            )
        )

    phones = metadata.get("phones")
    if not isinstance(phones, list) or not phones:
        issues.append(
            ValidationIssue(
                "MISSING_PHONES",
                "phones",
                str(metadata_path),
                "phone 真值列表为空或缺失",
            )
        )
        phones = []
    pair_index = {
        str(pair["pair_id"]): pair for pair in templates.get("pairs", [])
    }
    all_template_ids = set(templates.get("templates", {}))
    for phone_number, phone in enumerate(phones):
        prefix = f"phones[{phone_number}]"
        if not isinstance(phone, dict):
            issues.append(
                ValidationIssue(
                    "INVALID_PHONE",
                    prefix,
                    f"{metadata_path}:{prefix}",
                    "phone 必须是对象",
                )
            )
            continue
        template_id = phone.get("template_id")
        if phone.get("intended_side") not in ("A", "B"):
            issues.append(
                ValidationIssue(
                    "INVALID_INTENDED_SIDE",
                    f"{prefix}.intended_side",
                    f"{metadata_path}:{prefix}.intended_side",
                    f"phone {phone_number} intended_side 必须为 A/B",
                )
            )
        if not isinstance(template_id, str) or not template_id.strip():
            issues.append(
                ValidationIssue(
                    "MISSING_TEMPLATE_ID",
                    f"{prefix}.template_id",
                    f"{metadata_path}:{prefix}.template_id",
                    f"phone {phone_number} 模板编号缺失",
                )
            )
        elif template_id not in all_template_ids:
            issues.append(
                ValidationIssue(
                    "UNKNOWN_TEMPLATE_ID",
                    f"{prefix}.template_id",
                    f"{metadata_path}:{prefix}.template_id",
                    f"模板编号不存在: {template_id}",
                )
            )
        pair = pair_index.get(str(phone.get("pair_id")))
        if pair is None:
            issues.append(
                ValidationIssue(
                    "UNKNOWN_PAIR_ID",
                    f"{prefix}.pair_id",
                    f"{metadata_path}:{prefix}.pair_id",
                    f"音素对不存在: {phone.get('pair_id')!r}",
                )
            )
        elif template_id:
            pair_ids = {
                pair["side_a"]["template_id"],
                pair["side_b"]["template_id"],
            }
            if template_id not in pair_ids:
                issues.append(
                    ValidationIssue(
                        "TEMPLATE_PAIR_MISMATCH",
                        f"{prefix}.template_id",
                        f"{metadata_path}:{prefix}.template_id",
                        f"模板 {template_id} 不属于音素对 {pair['pair_id']}",
                    )
                )
        formants = phone.get("formants_hz")
        try:
            formant_array = np.asarray(formants, dtype=np.float64)
            valid_formants = formant_array.shape == (3, 3) and np.all(
                np.isfinite(formant_array)
            )
        except (TypeError, ValueError):
            valid_formants = False
            formant_array = np.empty((0, 0))
        if not valid_formants:
            issues.append(
                ValidationIssue(
                    "INVALID_FORMANTS",
                    f"{prefix}.formants_hz",
                    f"{metadata_path}:{prefix}.formants_hz",
                    "formants_hz 必须是 3x3 有限数值",
                )
            )
        elif np.any(formant_array <= 20.0) or np.any(formant_array >= nyquist):
            issues.append(
                ValidationIssue(
                    "FORMANT_OUT_OF_RANGE",
                    f"{prefix}.formants_hz",
                    f"{metadata_path}:{prefix}.formants_hz",
                    f"共振峰必须位于 20..{nyquist:g} Hz",
                )
            )
        f0 = phone.get("f0_hz")
        try:
            f0_array = np.asarray(f0, dtype=np.float64)
            valid_f0 = f0_array.shape == (2,) and np.all(np.isfinite(f0_array))
        except (TypeError, ValueError):
            f0_array = np.asarray([])
            valid_f0 = False
        if not valid_f0 or np.any(f0_array <= 20.0) or np.any(f0_array >= nyquist):
            issues.append(
                ValidationIssue(
                    "F0_OUT_OF_RANGE",
                    f"{prefix}.f0_hz",
                    f"{metadata_path}:{prefix}.f0_hz",
                    "f0_hz 必须是两个位于可听范围的有限数值",
                )
            )
        start = _as_int(phone.get("true_start_sample"))
        end = _as_int(phone.get("true_end_sample"))
        if (
            start is None
            or end is None
            or start < 0
            or end > n_samples
            or end <= start
        ):
            issues.append(
                ValidationIssue(
                    "BOUNDARY_OUT_OF_BOUNDS",
                    f"{prefix}.true_start_sample/true_end_sample",
                    f"{metadata_path}:{prefix}",
                    f"音素真实边界 [{start}, {end}) 越界，录音采样点范围 0..{n_samples}",
                )
            )

    if phones:
        starts = [_as_int(phone.get("true_start_sample")) for phone in phones]
        ends = [_as_int(phone.get("true_end_sample")) for phone in phones]
        if all(value is not None for value in starts + ends):
            if any(
                int(end) <= int(start)
                for start, end in zip(starts, ends, strict=True)
            ):
                issues.append(
                    ValidationIssue(
                        "NON_MONOTONIC_PHONE_BOUNDARY",
                        "phones.true_start_sample/true_end_sample",
                        str(metadata_path),
                        "phone 内部起止不单调或质量为零",
                    )
                )
            if any(
                int(starts[index + 1]) < int(ends[index])
                for index in range(len(starts) - 1)
            ):
                issues.append(
                    ValidationIssue(
                        "OVERLAPPING_PHONE_BOUNDARIES",
                        "phones.true_start_sample",
                        str(metadata_path),
                        "相邻 phone 的边界重叠",
                    )
                )

    _validate_true_boundaries(metadata, phones, n_samples, metadata_path, issues)
    _validate_interpolation(metadata, n_samples, metadata_path, issues, phones)

    target_sequence = metadata.get("target_sequence")
    if not isinstance(target_sequence, list) or len(target_sequence) != len(phones):
        issues.append(
            ValidationIssue(
                "TARGET_SEQUENCE_MISMATCH",
                "target_sequence",
                str(metadata_path),
                "target_sequence 与 phones 数量不一致",
            )
        )
    else:
        for sequence_number, phone in enumerate(target_sequence):
            if not phone.get("template_id"):
                issues.append(
                    ValidationIssue(
                        "MISSING_TEMPLATE_ID",
                        f"target_sequence[{sequence_number}].template_id",
                        f"{metadata_path}:target_sequence[{sequence_number}]",
                        "目标音素序列中的模板编号缺失",
                    )
                )
        if expected_recording is not None:
            expected_sequence = expected_recording.get("target_sequence", [])
            if len(expected_sequence) != len(target_sequence):
                issues.append(
                    ValidationIssue(
                        "TARGET_SEQUENCE_CONFIG_MISMATCH",
                        "target_sequence",
                        str(metadata_path),
                        "目标音素序列长度与轮次配置不符",
                    )
                )
            else:
                for sequence_number, (actual, expected) in enumerate(
                    zip(target_sequence, expected_sequence, strict=True)
                ):
                    checks = (
                        ("phoneme", actual.get("phoneme"), expected.get("phoneme")),
                        ("pair_id", actual.get("pair_id"), expected.get("pair_id")),
                        (
                            "intended_side",
                            actual.get("intended_side"),
                            expected.get("intended_side"),
                        ),
                        (
                            "produced_side",
                            actual.get("produced_side"),
                            expected.get("produced_side"),
                        ),
                        (
                            "template_id",
                            actual.get("template_id"),
                            expected.get("template_id"),
                        ),
                        (
                            "duration_sec",
                            actual.get("duration_sec"),
                            expected.get("duration_sec"),
                        ),
                        ("f0_hz", actual.get("f0_hz"), expected.get("f0_hz")),
                        (
                            "formants_hz",
                            actual.get("formants_hz"),
                            expected.get("formants_hz"),
                        ),
                    )
                    for field_name, actual_value, expected_value in checks:
                        if actual_value != expected_value:
                            issues.append(
                                ValidationIssue(
                                    "TARGET_CONFIG_MISMATCH",
                                    f"target_sequence[{sequence_number}].{field_name}",
                                    f"{metadata_path}:target_sequence[{sequence_number}]",
                                    (
                                        "目标音素序列与生成参数不符: "
                                        f"{field_name}={actual_value!r}, "
                                        f"期望 {expected_value!r}"
                                    ),
                                )
                            )

    if issues:
        raise RecordingInputError(issues)
    return recording, metadata


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _validate_true_boundaries(
    metadata: dict[str, Any],
    phones: list[dict[str, Any]],
    n_samples: int,
    metadata_path: Path,
    issues: list[ValidationIssue],
) -> None:
    boundaries = metadata.get("true_boundaries")
    if not isinstance(boundaries, list):
        issues.append(
            ValidationIssue(
                "MISSING_TRUE_BOUNDARIES",
                "true_boundaries",
                str(metadata_path),
                "true_boundaries 缺失",
            )
        )
        return
    converted: list[int] = []
    for index, value in enumerate(boundaries):
        integer = _as_int(value)
        if integer is None:
            issues.append(
                ValidationIssue(
                    "INVALID_BOUNDARY",
                    f"true_boundaries[{index}]",
                    f"{metadata_path}:true_boundaries[{index}]",
                    f"边界不是整数: {value!r}",
                )
            )
            return
        converted.append(integer)
    if len(converted) != len(phones) + 1:
        issues.append(
            ValidationIssue(
                "TRUE_BOUNDARY_LENGTH",
                "true_boundaries",
                str(metadata_path),
                f"true_boundaries 长度 {len(converted)}，应为 {len(phones) + 1}",
            )
        )
    if any(converted[index] <= converted[index - 1] for index in range(1, len(converted))):
        issues.append(
            ValidationIssue(
                "NON_MONOTONIC_TRUE_BOUNDARY",
                "true_boundaries",
                str(metadata_path),
                "true_boundaries 不是严格递增",
            )
        )
    if converted and (converted[0] < 0 or converted[-1] > n_samples):
        issues.append(
            ValidationIssue(
                "TRUE_BOUNDARY_OUT_OF_RANGE",
                "true_boundaries",
                str(metadata_path),
                f"true_boundaries 越界: 首={converted[0]}, 尾={converted[-1]}, 范围 0..{n_samples}",
            )
        )
    if len(converted) == len(phones) + 1 and phones:
        for phone_number, phone in enumerate(phones):
            phone_start = _as_int(phone.get("true_start_sample"))
            if phone_start is not None and converted[phone_number] != phone_start:
                issues.append(
                    ValidationIssue(
                        "TRUE_BOUNDARY_MISMATCH",
                        f"true_boundaries[{phone_number}]",
                        f"{metadata_path}:true_boundaries[{phone_number}]",
                        (
                            f"边界 {converted[phone_number]} 与 phone "
                            f"{phone_number} 的 true_start_sample {phone_start} 不符"
                        ),
                    )
                )
        last_end = _as_int(phones[-1].get("true_end_sample"))
        if last_end is not None and converted[-1] != last_end:
            issues.append(
                ValidationIssue(
                    "TRUE_BOUNDARY_MISMATCH",
                    f"true_boundaries[{len(converted) - 1}]",
                    f"{metadata_path}:true_boundaries[{len(converted) - 1}]",
                    (
                        f"末端边界 {converted[-1]} 与最后一个 phone 的 "
                        f"true_end_sample {last_end} 不符"
                    ),
                )
            )


def _validate_interpolation(
    metadata: dict[str, Any],
    n_samples: int,
    metadata_path: Path,
    issues: list[ValidationIssue],
    phones: list[dict[str, Any]],
) -> None:
    render_trace = metadata.get("render_trace")
    if not isinstance(render_trace, dict):
        issues.append(
            ValidationIssue(
                "MISSING_RENDER_TRACE",
                "render_trace",
                str(metadata_path),
                "render_trace 缺失，无法核验插值边界",
            )
        )
        return
    entries = render_trace.get("formant_interpolation")
    if not isinstance(entries, list) or len(entries) != len(phones):
        issues.append(
            ValidationIssue(
                "INTERPOLATION_TRACE_MISMATCH",
                "render_trace.formant_interpolation",
                f"{metadata_path}:render_trace",
                "共振峰插值轨迹与 phone 数量不一致",
            )
        )
        return
    for index, entry in enumerate(entries):
        prefix = f"render_trace.formant_interpolation[{index}]"
        sample_bounds = entry.get("sample_bounds") if isinstance(entry, dict) else None
        index_bounds = entry.get("index_bounds") if isinstance(entry, dict) else None
        normalized_bounds = (
            entry.get("normalized_bounds") if isinstance(entry, dict) else None
        )
        if not isinstance(sample_bounds, list) or len(sample_bounds) != 2:
            issues.append(
                ValidationIssue(
                    "INTERPOLATION_TRACE_INVALID",
                    f"{prefix}.sample_bounds",
                    f"{metadata_path}:{prefix}",
                    "插值 sample_bounds 必须包含两个索引",
                )
            )
            continue
        sample_start, sample_end = (_as_int(v) for v in sample_bounds)
        if (
            sample_start is None
            or sample_end is None
            or sample_start < 0
            or sample_end >= n_samples
            or sample_end < sample_start
        ):
            issues.append(
                ValidationIssue(
                    "INTERPOLATION_OUT_OF_BOUNDS",
                    f"{prefix}.sample_bounds",
                    f"{metadata_path}:{prefix}",
                    f"插值越界: sample_bounds={sample_bounds}, 录音范围 0..{n_samples - 1}",
                )
            )
        if not isinstance(index_bounds, list) or len(index_bounds) != 2:
            issues.append(
                ValidationIssue(
                    "INTERPOLATION_TRACE_INVALID",
                    f"{prefix}.index_bounds",
                    f"{metadata_path}:{prefix}",
                    "插值 index_bounds 必须包含两个索引",
                )
            )
        else:
            local_start, local_end = (_as_int(v) for v in index_bounds)
            phone = phones[index] if index < len(phones) else {}
            phone_start = _as_int(phone.get("true_start_sample"))
            phone_end = _as_int(phone.get("true_end_sample"))
            max_local = (
                int(phone_end) - int(phone_start) - 1
                if phone_start is not None and phone_end is not None
                else None
            )
            if (
                local_start is None
                or local_end is None
                or local_start < 0
                or local_end < local_start
                or (max_local is not None and local_end > max_local)
            ):
                issues.append(
                    ValidationIssue(
                        "INTERPOLATION_OUT_OF_BOUNDS",
                        f"{prefix}.index_bounds",
                        f"{metadata_path}:{prefix}",
                        f"插值越界: index_bounds={index_bounds}, 允许 0..{max_local}",
                    )
                )
        if not isinstance(normalized_bounds, list) or len(normalized_bounds) != 2:
            issues.append(
                ValidationIssue(
                    "INTERPOLATION_TRACE_INVALID",
                    f"{prefix}.normalized_bounds",
                    f"{metadata_path}:{prefix}",
                    "归一化插值范围必须包含两个数值",
                )
            )
        else:
            try:
                low, high = float(normalized_bounds[0]), float(normalized_bounds[1])
            except (TypeError, ValueError):
                low, high = math.nan, math.nan
            if (
                not math.isfinite(low)
                or not math.isfinite(high)
                or low < 0.0
                or high > 1.0
                or high < low
            ):
                issues.append(
                    ValidationIssue(
                        "INTERPOLATION_OUT_OF_BOUNDS",
                        f"{prefix}.normalized_bounds",
                        f"{metadata_path}:{prefix}",
                        f"归一化插值越界: {normalized_bounds}",
                    )
                )

