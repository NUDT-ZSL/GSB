"""按固定规则在本地合成练习录音样本、题目标注与注入真值（不依赖外部数据）。"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rhythm_audit.persistence import canonical_json
from rhythm_audit.wavio import write_wav

SAMPLE_RATE = 16000
LEAD_MS = 200.0
TAIL_MS = 250.0
SYLLABLE_MS = 150.0
INTRA_GAP_MS = 50.0
WORD_PAUSE_MS = 260.0
WORDS = [
    ("alpha", ["al", "pha"]),
    ("bravo", ["bra", "vo"]),
    ("charlie", ["char", "lie"]),
    ("delta", ["del", "ta"]),
]


@dataclass
class Event:
    kind: str
    start_ms: float
    end_ms: float
    word_index: int | None = None
    syllable_local: int | None = None
    tag: str = ""


def ideal_reference_events() -> list[Event]:
    """构造理想参考时间轴：8 音节 + 3 个词间停顿。"""
    events: list[Event] = []
    cursor = LEAD_MS
    for word_index, (_, syllables) in enumerate(WORDS):
        for local, _ in enumerate(syllables):
            events.append(
                Event("syllable", cursor, cursor + SYLLABLE_MS, word_index, local)
            )
            cursor += SYLLABLE_MS
            if local < len(syllables) - 1:
                events.append(Event("intra_gap", cursor, cursor + INTRA_GAP_MS, word_index, local))
                cursor += INTRA_GAP_MS
        if word_index < len(WORDS) - 1:
            events.append(Event("pause", cursor, cursor + WORD_PAUSE_MS, word_index, tag="reference"))
            cursor += WORD_PAUSE_MS
    return events


def build_measured_events(scenario: str) -> list[Event]:
    """在理想时间轴上注入已知偏差，返回实测事件序列。"""
    if scenario == "qualified":
        return ideal_reference_events()

    if scenario == "rush_only":
        events = ideal_reference_events()
        word_events = [
            event
            for event in events
            if event.word_index == 1 and event.kind in ("syllable", "intra_gap")
        ]
        word_start = min(event.start_ms for event in word_events)
        word_end = max(event.end_ms for event in word_events)
        advance = 80.0
        compressed_gap = INTRA_GAP_MS - 30.0
        cursor = word_start - advance
        for local in range(2):
            syllable = next(
                event
                for event in events
                if event.word_index == 1 and event.kind == "syllable" and event.syllable_local == local
            )
            syllable.start_ms = cursor
            syllable.end_ms = cursor + SYLLABLE_MS
            syllable.tag = "injected_rush"
            cursor += SYLLABLE_MS
            if local == 0:
                gap = next(
                    event
                    for event in events
                    if event.word_index == 1 and event.kind == "intra_gap"
                )
                gap.start_ms = cursor
                gap.end_ms = cursor + compressed_gap
                gap.tag = "injected_rush_gap"
                cursor += compressed_gap
        # 词末提前 110ms（80ms 抢读 + 30ms 压缩）
        assert abs((word_end - cursor) - (advance + 30.0)) < 1e-6
        previous_pause = next(
            event for event in events if event.kind == "pause" and event.word_index == 0
        )
        previous_pause.end_ms = word_start - advance
        following_pause = next(
            event for event in events if event.kind == "pause" and event.word_index == 1
        )
        following_pause.start_ms = cursor
        next_word_start = min(
            event.start_ms
            for event in events
            if event.kind == "syllable" and event.word_index == 2
        )
        following_pause.end_ms = next_word_start
        return events

    if scenario == "long_pause_only":
        events = ideal_reference_events()
        extension = 490.0
        target_pause = next(
            event for event in events if event.kind == "pause" and event.word_index == 1
        )
        target_pause.end_ms += extension
        target_pause.tag = "injected_long_pause"
        anchor = target_pause.end_ms
        for event in events:
            if event.start_ms >= anchor - 1e-9 and event is not target_pause:
                event.start_ms += extension
                event.end_ms += extension
        return events

    if scenario == "comprehensive":
        return _comprehensive_events()

    raise ValueError(f"未知样本场景: {scenario}")


def _comprehensive_events() -> list[Event]:
    """注入抢读(w1)、漏停(w1后)、多停(w2词内)、拖读(w4)四类真值。"""
    events: list[Event] = []
    cursor = LEAD_MS

    # w1 抢读：词整体提前 80ms，词内压缩 20ms
    cursor -= 80.0
    for local in range(2):
        events.append(Event("syllable", cursor, cursor + SYLLABLE_MS, 0, local, "injected_rush"))
        cursor += SYLLABLE_MS
        if local == 0:
            gap = INTRA_GAP_MS - 20.0
            events.append(Event("intra_gap", cursor, cursor + gap, 0, local, "injected_rush_gap"))
            cursor += gap

    # w1 后漏停：260ms 停顿压缩为 60ms 静音
    events.append(Event("pause", cursor, cursor + 60.0, 0, tag="injected_missed_pause"))
    cursor += 60.0

    # w2，词内注入 360ms 多停
    events.append(Event("syllable", cursor, cursor + SYLLABLE_MS, 1, 0))
    cursor += SYLLABLE_MS
    events.append(Event("extra_pause", cursor, cursor + 360.0, 1, 0, "injected_extra_pause"))
    cursor += 360.0
    events.append(Event("syllable", cursor, cursor + SYLLABLE_MS, 1, 1))
    cursor += SYLLABLE_MS

    # w2 后正常停顿
    events.append(Event("pause", cursor, cursor + WORD_PAUSE_MS, 1))
    cursor += WORD_PAUSE_MS

    # w3 正常
    for local in range(2):
        events.append(Event("syllable", cursor, cursor + SYLLABLE_MS, 2, local))
        cursor += SYLLABLE_MS
        if local == 0:
            events.append(Event("intra_gap", cursor, cursor + INTRA_GAP_MS, 2, local))
            cursor += INTRA_GAP_MS
    events.append(Event("pause", cursor, cursor + WORD_PAUSE_MS, 2))
    cursor += WORD_PAUSE_MS

    # w4 拖读：每音节拉长 50ms
    for local in range(2):
        events.append(
            Event("syllable", cursor, cursor + SYLLABLE_MS + 50.0, 3, local, "injected_drag")
        )
        cursor += SYLLABLE_MS + 50.0
        if local == 0:
            events.append(Event("intra_gap", cursor, cursor + INTRA_GAP_MS, 3, local))
            cursor += INTRA_GAP_MS
    return events


def synthesize_waveform(events: list[Event]) -> np.ndarray:
    total_ms = max(event.end_ms for event in events) + TAIL_MS
    total_samples = int(round(total_ms / 1000.0 * SAMPLE_RATE))
    waveform = np.zeros(total_samples, dtype=np.float64)
    rng = np.random.default_rng(20261208)

    for event in events:
        if event.kind != "syllable":
            continue
        start = int(round(event.start_ms / 1000.0 * SAMPLE_RATE))
        end = int(round(event.end_ms / 1000.0 * SAMPLE_RATE))
        duration = max(1, end - start)
        t = np.arange(duration) / SAMPLE_RATE
        base_frequency = 140.0 + 35.0 * (event.word_index or 0) + 18.0 * (event.syllable_local or 0)
        tone = (
            0.6 * np.sin(2 * np.pi * base_frequency * t)
            + 0.25 * np.sin(2 * np.pi * base_frequency * 2 * t)
            + 0.12 * np.sin(2 * np.pi * base_frequency * 3 * t)
        )
        envelope = np.sin(np.pi * np.linspace(0.0, 1.0, duration)) ** 2
        waveform[start:end] += 0.55 * envelope * tone

    waveform += rng.normal(0.0, 0.012, total_samples)
    peak = float(np.max(np.abs(waveform)))
    if peak > 0:
        waveform = waveform / peak * 0.9
    return waveform


def build_annotation() -> dict:
    """题目标注始终基于理想参考时间轴。"""
    reference = ideal_reference_events()
    syllables = []
    pauses = []
    global_index = 0
    sentence_id = "s1"
    for event in reference:
        if event.kind == "syllable":
            word_text, parts = WORDS[event.word_index]
            syllables.append(
                {
                    "sentence_id": sentence_id,
                    "index_in_sentence": global_index,
                    "word": word_text,
                    "label": parts[event.syllable_local],
                    "start_ms": round(event.start_ms, 3),
                    "end_ms": round(event.end_ms, 3),
                }
            )
            global_index += 1
        elif event.kind == "pause":
            pauses.append(
                {
                    "sentence_id": sentence_id,
                    "after_syllable_index": (event.word_index + 1) * 2 - 1,
                    "position_ms": round(event.start_ms, 3),
                    "duration_ms": round(event.end_ms - event.start_ms, 3),
                }
            )
    return {
        "schema_version": 1,
        "exercise_id": "rhythm_drill_001",
        "expected_syllable_count": 8,
        "expected_pause_count": 3,
        "sentences": [
            {
                "sentence_id": sentence_id,
                "text": "alpha bravo charlie delta",
                "syllables": syllables,
                "pauses": pauses,
            }
        ],
    }


def build_ground_truth(scenario: str, events: list[Event]) -> dict:
    injected_syllables = [
        {
            "word_index": event.word_index,
            "syllable_local": event.syllable_local,
            "start_ms": round(event.start_ms, 3),
            "end_ms": round(event.end_ms, 3),
            "tag": event.tag,
        }
        for event in events
        if event.kind == "syllable" and event.tag
    ]
    injected_pauses = [
        {
            "kind": event.kind,
            "after_word_index": event.word_index,
            "start_ms": round(event.start_ms, 3),
            "end_ms": round(event.end_ms, 3),
            "duration_ms": round(event.end_ms - event.start_ms, 3),
            "tag": event.tag,
        }
        for event in events
        if event.tag and event.kind in ("pause", "extra_pause")
    ]

    expectations = {
        "qualified": {
            "expected_codes": [],
            "expected_band": "within_tolerance",
            "expected_word_classes": [],
            "empty_deviation": True,
        },
        "rush_only": {
            "expected_codes": ["early_out_of_tolerance"],
            "expected_band": "minor_deviation",
            "expected_word_classes": ["rushed_word"],
            "empty_deviation": False,
        },
        "long_pause_only": {
            "expected_codes": ["pause_too_long"],
            "expected_band": "minor_deviation",
            "expected_word_classes": [],
            "empty_deviation": False,
        },
        "comprehensive": {
            "expected_codes": [
                "early_out_of_tolerance",
                "missed_pause",
                "extra_pause",
                "dragged_word",
            ],
            "expected_band": "major_deviation",
            "expected_word_classes": ["rushed_word", "dragged_word"],
            "empty_deviation": False,
        },
    }[scenario]

    return {
        "scenario": scenario,
        "sample_rate": SAMPLE_RATE,
        "injected_syllables": injected_syllables,
        "injected_pauses": injected_pauses,
        **expectations,
    }


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    sample_dir = repo_root / "data" / "samples"
    annotation_dir = repo_root / "data" / "annotations"
    truth_dir = repo_root / "data" / "ground_truth"
    for directory in (sample_dir, annotation_dir, truth_dir):
        directory.mkdir(parents=True, exist_ok=True)

    annotation = build_annotation()
    annotation_path = annotation_dir / "rhythm_drill_001.json"
    annotation_path.write_text(canonical_json(annotation), encoding="utf-8")

    for scenario in ("qualified", "rush_only", "long_pause_only", "comprehensive"):
        events = build_measured_events(scenario)
        waveform = synthesize_waveform(events)
        wav_path = sample_dir / f"{scenario}.wav"
        write_wav(wav_path, waveform, SAMPLE_RATE)
        truth = build_ground_truth(scenario, events)
        (truth_dir / f"{scenario}.json").write_text(canonical_json(truth), encoding="utf-8")
        print(f"generated {wav_path.relative_to(repo_root)} ({len(waveform)} samples)")


if __name__ == "__main__":
    main()

