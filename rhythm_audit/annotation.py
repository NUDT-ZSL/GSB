"""题目音节切分与停顿标注的加载、定位与对齐校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ERROR_SYLLABLE_COUNT = "syllable_count_mismatch"
ERROR_PAUSE_COUNT = "pause_count_mismatch"
ERROR_PAUSE_OUTSIDE_WORD = "pause_outside_word_boundary"
ERROR_PAUSE_BEYOND_END = "pause_beyond_sentence_end"
ERROR_DURATION_INSUFFICIENT = "recording_duration_insufficient"


def load_annotation(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        annotation = json.load(handle)
    for sentence in annotation["sentences"]:
        for syllable in sentence["syllables"]:
            syllable["start_ms"] = float(syllable["start_ms"])
            syllable["end_ms"] = float(syllable["end_ms"])
        for pause in sentence.get("pauses", []):
            pause["after_syllable_index"] = int(pause["after_syllable_index"])
            pause["position_ms"] = float(pause["position_ms"])
            pause["duration_ms"] = float(pause["duration_ms"])
    return annotation


def word_syllable_ranges(sentence: dict[str, Any]) -> list[tuple[str, int, int]]:
    """返回每个词项的 (词文本, 起始音节下标, 结束音节下标)。"""
    ranges: list[tuple[str, int, int]] = []
    start = 0
    current_word = sentence["syllables"][0]["word"]
    for index in range(1, len(sentence["syllables"]) + 1):
        if index == len(sentence["syllables"]) or sentence["syllables"][index]["word"] != current_word:
            ranges.append((current_word, start, index - 1))
            if index < len(sentence["syllables"]):
                current_word = sentence["syllables"][index]["word"]
                start = index
    return ranges


def validate_annotation(
    annotation: dict[str, Any],
    sample_rate: int,
    total_samples: int | None = None,
) -> dict[str, Any]:
    """校验音节序列与停顿标注，返回结构化的不对齐记录与准备结论。"""
    records: list[dict[str, Any]] = []
    declared_syllables = int(annotation.get("expected_syllable_count", -1))
    declared_pauses = int(annotation.get("expected_pause_count", -1))

    for sentence_index, sentence in enumerate(annotation["sentences"]):
        sentence_id = sentence["sentence_id"]
        syllables = sentence["syllables"]
        pauses = sentence.get("pauses", [])

        if declared_syllables >= 0 and declared_syllables != len(syllables):
            records.append(
                _record(
                    ERROR_SYLLABLE_COUNT,
                    sentence_id,
                    f"声明音节数 {declared_syllables} 与实际条目数 {len(syllables)} 不一致",
                    declared=declared_syllables,
                    actual=len(syllables),
                )
            )
        if declared_pauses >= 0 and declared_pauses != len(pauses):
            records.append(
                _record(
                    ERROR_PAUSE_COUNT,
                    sentence_id,
                    f"声明停顿数 {declared_pauses} 与实际标注数 {len(pauses)} 不一致",
                    declared=declared_pauses,
                    actual=len(pauses),
                )
            )

        syllable_count = len(syllables)
        last_end_ms = max((item["end_ms"] for item in syllables), default=0.0)
        word_ranges = word_syllable_ranges(sentence)
        boundary_indices = {end for _, _, end in word_ranges[:-1]}

        for pause in pauses:
            after = pause["after_syllable_index"]
            if after < 0 or after >= syllable_count - 1 or after not in boundary_indices:
                records.append(
                    _record(
                        ERROR_PAUSE_OUTSIDE_WORD,
                        sentence_id,
                        f"停顿标注位于音节 {after} 之后，该处不是词边界（词外或词内）",
                        after_syllable_index=after,
                        position_ms=pause["position_ms"],
                    )
                )
            if pause["position_ms"] + pause["duration_ms"] > last_end_ms:
                records.append(
                    _record(
                        ERROR_PAUSE_BEYOND_END,
                        sentence_id,
                        (
                            f"停顿区间 [{pause['position_ms']:.1f}, "
                            f"{pause['position_ms'] + pause['duration_ms']:.1f}] ms 越出句末 "
                            f"{last_end_ms:.1f} ms"
                        ),
                        after_syllable_index=after,
                        position_ms=pause["position_ms"],
                    )
                )

    if total_samples is not None:
        required_ms = max(
            (item["end_ms"] for sentence in annotation["sentences"] for item in sentence["syllables"]),
            default=0.0,
        )
        actual_ms = total_samples / sample_rate * 1000.0
        if actual_ms + 1e-9 < required_ms:
            records.append(
                _record(
                    ERROR_DURATION_INSUFFICIENT,
                    None,
                    f"录音时长 {actual_ms:.1f} ms 不足以容纳标注所需 {required_ms:.1f} ms",
                    actual_ms=round(actual_ms, 3),
                    required_ms=round(required_ms, 3),
                )
            )

    hard_error_codes = {
        ERROR_SYLLABLE_COUNT,
        ERROR_PAUSE_COUNT,
        ERROR_PAUSE_OUTSIDE_WORD,
        ERROR_PAUSE_BEYOND_END,
        ERROR_DURATION_INSUFFICIENT,
    }
    hard_errors = [item for item in records if item["code"] in hard_error_codes]
    return {
        "ready_for_alignment": not hard_errors,
        "misalignments": records,
        "error_count": len(records),
    }


def _record(code: str, sentence_id: str | None, message: str, **location: Any) -> dict[str, Any]:
    record = {
        "code": code,
        "sentence_id": sentence_id,
        "message": message,
    }
    record.update(location)
    return record

