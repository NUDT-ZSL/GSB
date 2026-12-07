"""句内停顿匹配、偏移/时长偏差与漏停、多停分类。"""

from __future__ import annotations

from typing import Any

PAUSE_MISSED = "missed_pause"
PAUSE_EXTRA = "extra_pause"
PAUSE_TOO_LONG = "pause_too_long"
PAUSE_TOO_SHORT = "pause_too_short"
PAUSE_POSITION_SHIFT = "pause_position_shift"


def classify_pauses(
    silence_segments: list[dict[str, int]],
    voiced_segments: list[dict[str, int]],
    annotation: dict[str, Any],
    sample_rate: int,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    pause_cfg = config["pause"]
    position_tol = int(round(sample_rate * float(pause_cfg["position_tolerance_ms"]) / 1000.0))
    min_duration = int(round(sample_rate * float(pause_cfg["min_duration_ms"]) / 1000.0))
    max_duration = int(round(sample_rate * float(pause_cfg["max_duration_ms"]) / 1000.0))
    extra_min = int(round(sample_rate * float(pause_cfg["extra_min_duration_ms"]) / 1000.0))

    internal_silences = _internal_silences(silence_segments, voiced_segments, sample_rate)
    expected_pauses = [
        pause for sentence in annotation["sentences"] for pause in sentence.get("pauses", [])
    ]

    assignments = _optimal_assignment(internal_silences, expected_pauses, sample_rate, position_tol)
    matched_silence: set[int] = set()
    records: list[dict[str, Any]] = []

    for pause_index, pause in enumerate(expected_pauses):
        reference_start = int(round(sample_rate * pause["position_ms"] / 1000.0))
        reference_duration = int(round(sample_rate * pause["duration_ms"] / 1000.0))
        best_index = assignments[pause_index]

        if best_index is None:
            records.append(
                _record(
                    PAUSE_MISSED,
                    pause,
                    reference_start,
                    reference_duration,
                    None,
                    sample_rate,
                    effective_start=max(0, reference_start - position_tol),
                    effective_end=min(
                        _recording_end(silence_segments), reference_start + position_tol
                    ),
                    note="标注停顿处未检出落在容差内的静音，或静音持续不足",
                )
            )
            continue

        matched_silence.add(best_index)
        silence = internal_silences[best_index]
        measured_duration = silence["end_sample"] - silence["start_sample"]
        start_offset = silence["start_sample"] - reference_start
        duration_delta = measured_duration - reference_duration
        deviation_types: list[str] = []
        if abs(start_offset) > position_tol:
            deviation_types.append(PAUSE_POSITION_SHIFT)
        if measured_duration < min_duration:
            deviation_types.append(PAUSE_MISSED)
            deviation_types.append(PAUSE_TOO_SHORT)
        if measured_duration > max_duration:
            deviation_types.append(PAUSE_TOO_LONG)

        base = _record(
            "matched_pause",
            pause,
            reference_start,
            reference_duration,
            silence,
            sample_rate,
            effective_start=silence["start_sample"],
            effective_end=silence["end_sample"],
            start_offset_samples=start_offset,
            duration_delta_samples=duration_delta,
        )
        base["deviation_types"] = deviation_types
        if deviation_types:
            base["primary_deviation"] = deviation_types[0]
        records.append(base)

    for index, silence in enumerate(internal_silences):
        if index in matched_silence:
            continue
        measured_duration = silence["end_sample"] - silence["start_sample"]
        if measured_duration >= extra_min and not _near_any_reference(silence, expected_pauses, sample_rate, position_tol):
            records.append(
                _extra_record(silence, sample_rate, reference_pauses=expected_pauses, position_tol=position_tol)
            )

    records.sort(key=lambda item: item["effective_interval"]["start_sample"])
    return records


def _internal_silences(
    silence_segments: list[dict[str, int]],
    voiced_segments: list[dict[str, int]],
    sample_rate: int,
) -> list[dict[str, int]]:
    if not voiced_segments:
        return []
    first_voiced = voiced_segments[0]["start_sample"]
    last_voiced = voiced_segments[-1]["end_sample"]
    return [
        silence
        for silence in silence_segments
        if silence["start_sample"] >= first_voiced and silence["end_sample"] <= last_voiced
    ]

def _optimal_assignment(
    silences: list[dict[str, int]],
    pauses: list[dict[str, Any]],
    sample_rate: int,
    position_tol: int,
) -> list[int | None]:
    """保序最优分配：仅在位置容差窗口内允许匹配，最小化起点偏移总和。"""
    assignments: list[int | None] = [None] * len(pauses)
    if not silences:
        return assignments
    candidates_per_pause: list[list[tuple[int, int]]] = []
    for pause in pauses:
        reference_start = int(round(sample_rate * pause["position_ms"] / 1000.0))
        candidates = [
            (index, abs(silence["start_sample"] - reference_start))
            for index, silence in enumerate(silences)
            if abs(silence["start_sample"] - reference_start) <= position_tol
        ]
        candidates_per_pause.append(sorted(candidates, key=lambda item: item[1]))

    used: set[int] = set()
    order = sorted(range(len(pauses)), key=lambda index: len(candidates_per_pause[index]))
    for pause_index in order:
        for silence_index, _ in candidates_per_pause[pause_index]:
            if silence_index not in used:
                assignments[pause_index] = silence_index
                used.add(silence_index)
                break
    return assignments


def _near_any_reference(
    silence: dict[str, int],
    pauses: list[dict[str, Any]],
    sample_rate: int,
    position_tol: int,
) -> bool:
    for pause in pauses:
        reference_start = int(round(sample_rate * pause["position_ms"] / 1000.0))
        if abs(silence["start_sample"] - reference_start) <= position_tol:
            return True
    return False


def _recording_end(silence_segments: list[dict[str, int]]) -> int:
    return max((item["end_sample"] for item in silence_segments), default=0)


def _record(
    code: str,
    pause: dict[str, Any],
    reference_start: int,
    reference_duration: int,
    silence: dict[str, int] | None,
    sample_rate: int,
    effective_start: int,
    effective_end: int,
    note: str = "",
    start_offset_samples: int | None = None,
    duration_delta_samples: int | None = None,
) -> dict[str, Any]:
    record = {
        "pause_id": f"{pause['sentence_id']}:pause:{pause['after_syllable_index']}",
        "sentence_id": pause["sentence_id"],
        "after_syllable_index": pause["after_syllable_index"],
        "code": code,
        "reference_start_sample": int(reference_start),
        "reference_duration_ms": round(reference_duration / sample_rate * 1000.0, 3),
        "measured_start_sample": None if silence is None else int(silence["start_sample"]),
        "measured_end_sample": None if silence is None else int(silence["end_sample"]),
        "measured_duration_ms": (
            None
            if silence is None
            else round((silence["end_sample"] - silence["start_sample"]) / sample_rate * 1000.0, 3)
        ),
        "start_offset_samples": None if start_offset_samples is None else int(start_offset_samples),
        "start_offset_ms": (
            None
            if start_offset_samples is None
            else round(start_offset_samples / sample_rate * 1000.0, 3)
        ),
        "duration_delta_samples": None if duration_delta_samples is None else int(duration_delta_samples),
        "duration_delta_ms": (
            None
            if duration_delta_samples is None
            else round(duration_delta_samples / sample_rate * 1000.0, 3)
        ),
        "effective_interval": {
            "start_sample": int(effective_start),
            "end_sample": int(effective_end),
            "start_ms": round(effective_start / sample_rate * 1000.0, 3),
            "end_ms": round(effective_end / sample_rate * 1000.0, 3),
        },
    }
    if note:
        record["note"] = note
    return record


def _extra_record(
    silence: dict[str, int],
    sample_rate: int,
    reference_pauses: list[dict[str, Any]],
    position_tol: int,
) -> dict[str, Any]:
    return {
        "pause_id": "extra",
        "sentence_id": reference_pauses[0]["sentence_id"] if reference_pauses else None,
        "code": PAUSE_EXTRA,
        "reference_start_sample": None,
        "reference_duration_ms": None,
        "measured_start_sample": int(silence["start_sample"]),
        "measured_end_sample": int(silence["end_sample"]),
        "measured_duration_ms": round(
            (silence["end_sample"] - silence["start_sample"]) / sample_rate * 1000.0, 3
        ),
        "start_offset_samples": None,
        "start_offset_ms": None,
        "duration_delta_samples": None,
        "duration_delta_ms": None,
        "deviation_types": [PAUSE_EXTRA],
        "primary_deviation": PAUSE_EXTRA,
        "effective_interval": {
            "start_sample": int(silence["start_sample"]),
            "end_sample": int(silence["end_sample"]),
            "start_ms": round(silence["start_sample"] / sample_rate * 1000.0, 3),
            "end_ms": round(silence["end_sample"] / sample_rate * 1000.0, 3),
        },
        "note": "不应停顿处出现超过上限的静音，判为多停",
    }

