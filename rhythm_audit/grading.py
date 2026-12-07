"""节奏偏差汇总与讲评参考区间分级，每条参考均可回溯偏差条目。"""

from __future__ import annotations

from typing import Any

from .pause import PAUSE_MISSED, PAUSE_EXTRA, PAUSE_TOO_LONG, PAUSE_TOO_SHORT
from .syllable import STATUS_EARLY, STATUS_LATE
from .words import WORD_DRAG, WORD_RUSH


def build_sentence_report(
    sentence: dict[str, Any],
    syllable_results: list[dict[str, Any]],
    pause_records: list[dict[str, Any]],
    word_records: list[dict[str, Any]],
    sample_rate: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    sentence_id = sentence["sentence_id"]
    syllables = [item for item in syllable_results if item["sentence_id"] == sentence_id]
    pauses = [item for item in pause_records if item["sentence_id"] == sentence_id]
    words = [item for item in word_records if item["sentence_id"] == sentence_id]

    oot_syllables = [
        item for item in syllables if item["status"] in (STATUS_EARLY, STATUS_LATE)
    ]
    total_offset_ms = round(sum(abs(item["start_offset_ms"]) for item in oot_syllables), 3)
    pause_deviation_ids = [
        item["pause_id"]
        for item in pauses
        if item["code"] in (PAUSE_MISSED, PAUSE_EXTRA, PAUSE_TOO_LONG, PAUSE_TOO_SHORT)
        or item.get("deviation_types")
    ]
    word_deviation_ids = [
        item["word_id"] for item in words if item["classification"] in (WORD_RUSH, WORD_DRAG)
    ]

    speech_start = min((item["start_sample"] for item in syllables), default=0)
    speech_end = max((item["end_sample"] for item in syllables), default=0)
    speech_seconds = max(1e-9, (speech_end - speech_start) / sample_rate)
    rate = round(len(syllables) / speech_seconds, 3)
    rate_cfg = config["speech_rate"]
    rate_within = rate_cfg["min_syllables_per_sec"] <= rate <= rate_cfg["max_syllables_per_sec"]

    band = _select_band(
        config["bands"],
        len(oot_syllables),
        total_offset_ms,
        len(pause_deviation_ids),
        len(word_deviation_ids),
    )

    empty_conclusion = not (oot_syllables or pause_deviation_ids or word_deviation_ids)
    return {
        "sentence_id": sentence_id,
        "text": sentence.get("text", ""),
        "speech_rate_syllables_per_sec": rate,
        "speech_rate_within_reference": rate_within,
        "counts": {
            "out_of_tolerance_syllables": len(oot_syllables),
            "total_abs_offset_ms": total_offset_ms,
            "pause_deviations": len(pause_deviation_ids),
            "word_deviations": len(word_deviation_ids),
        },
        "reference_band": {
            "id": band["id"],
            "label": band["label"],
            "empty_deviation_conclusion": empty_conclusion,
            "trace": {
                "syllable_ids": [item["syllable_id"] for item in oot_syllables],
                "pause_ids": pause_deviation_ids,
                "word_ids": word_deviation_ids,
            },
        },
        "syllable_deviations": syllables,
        "pause_deviations": pauses,
        "word_deviations": words,
        "empty_deviation_conclusion": empty_conclusion,
        "conclusion_text": (
            "空偏差结论：该句全部指标落在容差内（已计算，非未计算）"
            if empty_conclusion
            else f"偏差结论：检出 {len(oot_syllables)} 个越界音节、"
            f"{len(pause_deviation_ids)} 项停顿偏差、{len(word_deviation_ids)} 项词项偏差"
        ),
    }


def _select_band(
    bands: list[dict[str, Any]],
    oot_count: int,
    total_offset_ms: float,
    pause_count: int,
    word_count: int,
) -> dict[str, Any]:
    for band in bands:
        if _fits(band, oot_count, total_offset_ms, pause_count, word_count):
            return band
    return bands[-1]


def _fits(
    band: dict[str, Any],
    oot_count: int,
    total_offset_ms: float,
    pause_count: int,
    word_count: int,
) -> bool:
    limits = (
        ("max_oot_syllables", oot_count),
        ("max_total_offset_ms", total_offset_ms),
        ("max_pause_deviations", pause_count),
        ("max_word_deviations", word_count),
    )
    for key, value in limits:
        cap = band.get(key)
        if cap is not None and value > cap:
            return False
    return True

