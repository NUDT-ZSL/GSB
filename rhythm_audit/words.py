"""抢读与拖读词项识别，基于相邻音节边界与停顿匹配结果。"""

from __future__ import annotations

from typing import Any

WORD_RUSH = "rushed_word"
WORD_DRAG = "dragged_word"
WORD_NORMAL = "within_tolerance"


def classify_words(
    syllable_results: list[dict[str, Any]],
    annotation: dict[str, Any],
    sample_rate: int,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    word_cfg = config["word"]
    shift_tol = int(round(sample_rate * float(word_cfg["shift_ms"]) / 1000.0))
    compression = float(word_cfg["compression_ratio"])
    stretch = float(word_cfg["stretch_ratio"])

    by_sentence: dict[str, list[dict[str, Any]]] = {}
    for item in syllable_results:
        by_sentence.setdefault(item["sentence_id"], []).append(item)

    records: list[dict[str, Any]] = []
    for sentence in annotation["sentences"]:
        sentence_id = sentence["sentence_id"]
        ranges = [
            (word, start, end)
            for word, start, end in _word_ranges(sentence)
        ]
        sentence_syllables = by_sentence.get(sentence_id, [])
        for word_text, start_index, end_index in ranges:
            members = [
                item
                for item in sentence_syllables
                if start_index <= item["index_in_sentence"] <= end_index
            ]
            if not members:
                continue
            record = _evaluate_word(
                word_text,
                sentence_id,
                start_index,
                end_index,
                members,
                sample_rate,
                shift_tol,
                compression,
                stretch,
            )
            records.append(record)
    return records


def _word_ranges(sentence: dict[str, Any]) -> list[tuple[str, int, int]]:
    ranges: list[tuple[str, int, int]] = []
    syllables = sentence["syllables"]
    start = 0
    current = syllables[0]["word"]
    for index in range(1, len(syllables) + 1):
        if index == len(syllables) or syllables[index]["word"] != current:
            ranges.append((current, start, index - 1))
            if index < len(syllables):
                current = syllables[index]["word"]
                start = index
    return ranges


def _evaluate_word(
    word_text: str,
    sentence_id: str,
    start_index: int,
    end_index: int,
    members: list[dict[str, Any]],
    sample_rate: int,
    shift_tol: int,
    compression: float,
    stretch: float,
) -> dict[str, Any]:
    measured_start = min(item["start_sample"] for item in members)
    measured_end = max(item["end_sample"] for item in members)
    reference_start = min(item["reference_start_sample"] for item in members)
    reference_end = max(item["reference_end_sample"] for item in members)

    measured_duration = measured_end - measured_start
    reference_duration = max(1, reference_end - reference_start)
    start_offset = measured_start - reference_start
    end_offset = measured_end - reference_end
    duration_ratio = measured_duration / reference_duration

    early_starts = sum(1 for item in members if item["start_offset_samples"] <= -shift_tol)
    late_ends = sum(1 for item in members if item["end_sample"] - item["reference_end_sample"] >= shift_tol)

    classification = WORD_NORMAL
    if (
        len(members) >= 2
        and start_offset <= -shift_tol
        and early_starts >= max(1, len(members) - 1)
        and duration_ratio <= compression
    ):
        classification = WORD_RUSH
    elif (
        end_offset >= shift_tol
        and late_ends >= 1
        and duration_ratio >= stretch
        and measured_duration - reference_duration >= shift_tol
    ):
        classification = WORD_DRAG

    return {
        "word_id": f"{sentence_id}:word:{start_index}",
        "sentence_id": sentence_id,
        "word": word_text,
        "syllable_indices": list(range(start_index, end_index + 1)),
        "classification": classification,
        "effective_interval": {
            "start_sample": int(measured_start),
            "end_sample": int(measured_end),
            "start_ms": round(measured_start / sample_rate * 1000.0, 3),
            "end_ms": round(measured_end / sample_rate * 1000.0, 3),
        },
        "reference_interval": {
            "start_sample": int(reference_start),
            "end_sample": int(reference_end),
        },
        "start_offset_samples": int(start_offset),
        "end_offset_samples": int(end_offset),
        "duration_ratio": round(duration_ratio, 4),
        "boundary_evidence": [
            {
                "syllable_id": item["syllable_id"],
                "start_sample": item["start_sample"],
                "end_sample": item["end_sample"],
                "reference_start_sample": item["reference_start_sample"],
                "reference_end_sample": item["reference_end_sample"],
                "start_offset_samples": item["start_offset_samples"],
            }
            for item in members
        ],
    }

