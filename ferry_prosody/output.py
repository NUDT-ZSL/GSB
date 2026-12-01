from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .errors import ErrorCode, Severity, diagnostic
from .models import DocumentPrediction, Phrase, SentencePrediction, Syllable


ANNOTATION_FIELDS = [
    "syllable_index",
    "phonemes",
    "start_ms",
    "duration_ms",
    "phrase_id",
    "stress",
]
PHONEME_FIELDS = [
    "phoneme_index",
    "syllable_index",
    "phoneme",
    "start_ms",
    "duration_ms",
    "phrase_id",
    "stress",
]
SYLLABLE_FIELDS = [
    "syllable_index",
    "sentence_id",
    "text",
    "pinyin",
    "phonemes",
    "phrase_id",
    "phrase_type",
    "duration_before_ms",
    "duration_ms",
    "ci_low_ms",
    "ci_high_ms",
    "stress",
    "low_confidence",
]
PROSODY_FIELDS = [
    "sentence_id",
    "phrase_id",
    "parent_id",
    "level",
    "type",
    "is_leaf",
    "start_syllable",
    "end_syllable",
    "start_token",
    "end_token",
    "target_before_ms",
    "target_after_ms",
    "text",
]
TOKEN_FIELDS = [
    "sentence_id",
    "token_index",
    "text",
    "spoken",
    "pos",
    "start_char",
    "end_char",
    "syllable_start",
    "syllable_end",
    "low_confidence",
]
PAUSE_FIELDS = [
    "pause_id",
    "sentence_id",
    "after_syllable",
    "duration_ms",
    "kind",
]


@dataclass(slots=True)
class OutputPaths:
    out_dir: Path
    annotations: Path
    phonemes: Path
    syllables: Path
    prosody: Path
    tokens: Path
    pauses: Path
    diagnostics: Path
    window_report: Path
    summary: Path
    cache: Path
    incremental_report: Path

    def to_dict(self) -> dict[str, str]:
        return {
            "out_dir": str(self.out_dir),
            "annotations": str(self.annotations),
            "phonemes": str(self.phonemes),
            "syllables": str(self.syllables),
            "prosody": str(self.prosody),
            "tokens": str(self.tokens),
            "pauses": str(self.pauses),
            "diagnostics": str(self.diagnostics),
            "window_report": str(self.window_report),
            "summary": str(self.summary),
            "cache": str(self.cache),
            "incremental_report": str(self.incremental_report),
        }


def write_outputs(
    prediction: DocumentPrediction,
    out_dir: str | Path,
) -> OutputPaths:
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    paths = OutputPaths(
        out_dir=root,
        annotations=root / "annotations.tsv",
        phonemes=root / "phonemes.tsv",
        syllables=root / "syllables.tsv",
        prosody=root / "prosody.tsv",
        tokens=root / "tokens.tsv",
        pauses=root / "pauses.tsv",
        diagnostics=root / "diagnostics.json",
        window_report=root / "window_report.json",
        summary=root / "summary.json",
        cache=root / "prediction_cache.json",
        incremental_report=root / "incremental_report.json",
    )

    timeline = _build_timeline(prediction)
    prediction.diagnostics.extend(timeline.diagnostics)
    _write_annotations(paths.annotations, timeline.annotations)
    _write_phonemes(paths.phonemes, timeline.phonemes)
    _write_syllables(paths.syllables, prediction)
    _write_prosody(paths.prosody, prediction.phrases)
    _write_tokens(paths.tokens, prediction)
    _write_pauses(paths.pauses, prediction)
    _write_diagnostics(paths.diagnostics, prediction)
    _write_window_report(paths.window_report, prediction)
    _write_incremental_report(paths.incremental_report, prediction)
    _write_json(paths.cache, prediction.to_dict())
    _write_json(paths.summary, _summary(prediction, paths, timeline))
    return paths


@dataclass(slots=True)
class Timeline:
    annotations: list[list[Any]]
    phonemes: list[list[Any]]
    diagnostics: list[Any]
    total_ms: int


def _build_timeline(prediction: DocumentPrediction) -> Timeline:
    annotation_rows: list[list[Any]] = []
    phoneme_rows: list[list[Any]] = []
    diagnostics: list[Any] = []
    cursor = 0
    phoneme_index = 0
    syllable_by_index: dict[int, Syllable] = {}
    for sentence in prediction.sentences:
        for syllable in sentence.syllables:
            syllable_by_index[syllable.index] = syllable

    expected_index = 0
    for syllable in prediction.syllables:
        if syllable.index != expected_index:
            diagnostics.append(
                diagnostic(
                    ErrorCode.DURATION_CLOSURE_EXCEEDED,
                    Severity.ERROR,
                    f"音节下标不连续：期望 {expected_index}，实际 {syllable.index}。",
                    action="重新执行整稿预测。",
                    sentence_id=syllable.sentence_id,
                    syllable_index=syllable.index,
                )
            )
        expected_index = syllable.index + 1
        duration = int(syllable.duration_ms)
        if duration < 0:
            diagnostics.append(
                diagnostic(
                    ErrorCode.DURATION_CLOSURE_EXCEEDED,
                    Severity.ERROR,
                    f"音节 {syllable.index} 出现负时长 {duration}ms。",
                    action="修正时长分配。",
                    sentence_id=syllable.sentence_id,
                    syllable_index=syllable.index,
                )
            )
            duration = 0
        syllable.duration_ms = duration
        annotation_rows.append(
            [
                syllable.index,
                "|".join(syllable.phonemes),
                cursor,
                duration,
                syllable.phrase_id,
                1 if syllable.stress else 0,
            ]
        )

        phoneme_durations = _split_phoneme_duration(
            syllable.phonemes, duration
        )
        local_cursor = cursor
        for phoneme, phoneme_duration in zip(
            syllable.phonemes, phoneme_durations
        ):
            phoneme_rows.append(
                [
                    phoneme_index,
                    syllable.index,
                    phoneme,
                    local_cursor,
                    phoneme_duration,
                    syllable.phrase_id,
                    1 if syllable.stress else 0,
                ]
            )
            local_cursor += phoneme_duration
            phoneme_index += 1
        if local_cursor != cursor + duration:
            diagnostics.append(
                diagnostic(
                    ErrorCode.DURATION_CLOSURE_EXCEEDED,
                    Severity.ERROR,
                    (
                        f"音节 {syllable.index} 的音素时长累计 "
                        f"{local_cursor - cursor}ms 与音节时长 {duration}ms 不一致。"
                    ),
                    action="修正音素时长拆分。",
                    sentence_id=syllable.sentence_id,
                    syllable_index=syllable.index,
                )
            )
        cursor += duration

    for phrase in prediction.phrases:
        if not phrase.is_leaf:
            continue
        phrase_syllables = [
            syllable_by_index[index]
            for index in range(phrase.start_syllable, phrase.end_syllable + 1)
            if index in syllable_by_index
        ]
        actual = sum(item.duration_ms for item in phrase_syllables)
        expected = phrase.target_after_ms or phrase.target_before_ms
        if abs(actual - expected) > 0:
            diagnostics.append(
                diagnostic(
                    ErrorCode.DURATION_CLOSURE_EXCEEDED,
                    Severity.ERROR,
                    (
                        f"短语 {phrase.phrase_id} 输出闭合失败："
                        f"实际 {actual}ms，目标 {expected}ms。"
                    ),
                    action="重新执行短语时长闭合。",
                    sentence_id=phrase.sentence_id,
                )
            )
    return Timeline(
        annotations=annotation_rows,
        phonemes=phoneme_rows,
        diagnostics=diagnostics,
        total_ms=cursor,
    )


def _split_phoneme_duration(
    phonemes: list[str], duration: int
) -> list[int]:
    count = len(phonemes)
    if count == 0:
        return []
    target = max(0, int(duration))
    if target <= count:
        return [1 if index < target else 0 for index in range(count)]
    if count == 1:
        return [target]
    weights = []
    for index, phoneme in enumerate(phonemes):
        if index == 0 and count > 1:
            weight = 0.38
        elif index == count - 1:
            weight = 0.18
        else:
            weight = 0.44
        if phoneme in {"1", "2", "3", "4", "5"}:
            weight = 0.14
        weights.append(weight)
    total_weight = sum(weights)
    raw = [target * weight / total_weight for weight in weights]
    result = [int(math.floor(value)) for value in raw]
    remainder = target - sum(result)
    order = sorted(
        range(count),
        key=lambda index: (-(raw[index] - result[index]), index),
    )
    for index in order[:remainder]:
        result[index] += 1
    return result


def _write_annotations(path: Path, rows: Iterable[list[Any]]) -> None:
    _write_tsv(path, ANNOTATION_FIELDS, rows)


def _write_phonemes(path: Path, rows: Iterable[list[Any]]) -> None:
    _write_tsv(path, PHONEME_FIELDS, rows)


def _write_syllables(path: Path, prediction: DocumentPrediction) -> None:
    rows = [
        [
            syllable.index,
            syllable.sentence_id,
            _clean(syllable.text),
            syllable.pinyin,
            "|".join(syllable.phonemes),
            syllable.phrase_id,
            syllable.phrase_type,
            syllable.duration_before_ms,
            syllable.duration_ms,
            syllable.ci_low_ms,
            syllable.ci_high_ms,
            1 if syllable.stress else 0,
            1 if syllable.low_confidence else 0,
        ]
        for syllable in prediction.syllables
    ]
    _write_tsv(path, SYLLABLE_FIELDS, rows)


def _write_prosody(path: Path, phrases: list[Phrase]) -> None:
    rows = [
        [
            phrase.sentence_id,
            phrase.phrase_id,
            phrase.parent_id or "",
            phrase.level,
            phrase.phrase_type,
            1 if phrase.is_leaf else 0,
            phrase.start_syllable,
            phrase.end_syllable,
            phrase.start_token,
            phrase.end_token,
            phrase.target_before_ms,
            phrase.target_after_ms,
            _clean(phrase.text),
        ]
        for phrase in phrases
    ]
    _write_tsv(path, PROSODY_FIELDS, rows)


def _write_tokens(path: Path, prediction: DocumentPrediction) -> None:
    rows: list[list[Any]] = []
    for sentence in prediction.sentences:
        for token in sentence.tokens:
            rows.append(
                [
                    sentence.sentence_id,
                    token.index,
                    _clean(token.text),
                    _clean(token.spoken),
                    token.pos,
                    token.start_char,
                    token.end_char,
                    token.syllable_start if token.syllable_start is not None else -1,
                    token.syllable_end if token.syllable_end is not None else -1,
                    1 if any(item.low_confidence for item in token.syllables) else 0,
                ]
            )
    _write_tsv(path, TOKEN_FIELDS, rows)


def _write_pauses(path: Path, prediction: DocumentPrediction) -> None:
    rows = [
        [
            f"B{position:03d}",
            sentence.sentence_id,
            sentence.end_syllable if sentence.end_syllable >= 0 else -1,
            sentence.pause_after_ms,
            sentence.pause_kind,
        ]
        for position, sentence in enumerate(prediction.sentences, start=1)
    ]
    _write_tsv(path, PAUSE_FIELDS, rows)


def _write_tsv(
    path: Path,
    fields: list[str],
    rows: Iterable[list[Any]],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(fields)
        for row in rows:
            writer.writerow(row)


def _write_diagnostics(path: Path, prediction: DocumentPrediction) -> None:
    counts: dict[str, int] = {}
    severity_counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for item in prediction.diagnostics:
        payload = item.to_dict()
        items.append(payload)
        counts[payload["code"]] = counts.get(payload["code"], 0) + 1
        severity_counts[payload["severity"]] = (
            severity_counts.get(payload["severity"], 0) + 1
        )
    _write_json(
        path,
        {
            "generated_at": prediction.generated_at,
            "summary": {
                "total": len(items),
                "by_code": counts,
                "by_severity": severity_counts,
            },
            "items": items,
        },
    )


def _write_window_report(path: Path, prediction: DocumentPrediction) -> None:
    sentences = []
    for sentence in prediction.sentences:
        before_by_type: dict[str, int] = {}
        after_by_type: dict[str, int] = {}
        for syllable in sentence.syllables:
            before_by_type[syllable.phrase_type] = (
                before_by_type.get(syllable.phrase_type, 0)
                + syllable.duration_before_ms
            )
            after_by_type[syllable.phrase_type] = (
                after_by_type.get(syllable.phrase_type, 0)
                + syllable.duration_ms
            )
        sentences.append(
            {
                "sentence_id": sentence.sentence_id,
                "window": sentence.window.to_dict(),
                "phrase_targets": [
                    {
                        "phrase_id": phrase.phrase_id,
                        "type": phrase.phrase_type,
                        "before_ms": phrase.target_before_ms,
                        "after_ms": phrase.target_after_ms,
                        "closed": (
                            sum(
                                syllable.duration_ms
                                for syllable in sentence.syllables
                                if phrase.start_syllable
                                <= syllable.index
                                <= phrase.end_syllable
                            )
                            == (phrase.target_after_ms or phrase.target_before_ms)
                        ),
                    }
                    for phrase in sentence.phrases
                    if phrase.is_leaf
                ],
                "durations_by_phrase_type": {
                    "before_ms": before_by_type,
                    "after_ms": after_by_type,
                    "delta_ms": {
                        phrase_type: after_by_type.get(phrase_type, 0)
                        - before_by_type.get(phrase_type, 0)
                        for phrase_type in sorted(
                            set(before_by_type) | set(after_by_type)
                        )
                    },
                },
            }
        )
    _write_json(
        path,
        {
            "scope": prediction.sentences[0].window.scope
            if prediction.sentences
            else "sentence",
            "total_before_ms": sum(
                syllable.duration_before_ms for syllable in prediction.syllables
            ),
            "total_after_ms": sum(
                syllable.duration_ms for syllable in prediction.syllables
            ),
            "sentences": sentences,
        },
    )


def _write_incremental_report(
    path: Path, prediction: DocumentPrediction
) -> None:
    _write_json(
        path,
        prediction.incremental_report
        or {
            "mode": "full",
            "recomputed_sentences": [
                sentence.sentence_id for sentence in prediction.sentences
            ],
            "reused_sentences": [],
            "recomputed_pause_nodes": [],
            "reused_pause_nodes": [],
            "full_equivalence": True,
        },
    )


def _summary(
    prediction: DocumentPrediction,
    paths: OutputPaths,
    timeline: Timeline,
) -> dict[str, Any]:
    return {
        "generated_at": prediction.generated_at,
        "sentence_count": len(prediction.sentences),
        "syllable_count": len(prediction.syllables),
        "phoneme_count": len(timeline.phonemes),
        "phrase_count": len(prediction.phrases),
        "leaf_phrase_count": sum(
            1 for phrase in prediction.phrases if phrase.is_leaf
        ),
        "low_confidence_syllable_count": sum(
            1 for syllable in prediction.syllables if syllable.low_confidence
        ),
        "low_confidence_syllables": [
            {
                "syllable_index": syllable.index,
                "text": syllable.text,
                "pinyin": syllable.pinyin,
                "phonemes": list(syllable.phonemes),
            }
            for syllable in prediction.syllables
            if syllable.low_confidence
        ],
        "total_duration_ms": timeline.total_ms,
        "diagnostic_count": len(prediction.diagnostics),
        "files": paths.to_dict(),
        "window_adjustments": [
            {
                "sentence_id": sentence.sentence_id,
                **sentence.window.to_dict(),
            }
            for sentence in prediction.sentences
        ],
        "incremental": prediction.incremental_report,
    }


def _clean(value: str) -> str:
    return (
        value.replace("\t", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .strip()
    )


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
