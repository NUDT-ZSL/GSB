from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np

from .audio import EPS, FrameAnalysis
from .config import DiagnosisThresholds
from .features import extract_phoneme_features, feature_similarity
from .lexicon import ExpandedTarget, Lexicon


def _clip01(value: float) -> float:
    return float(np.clip(value, 0.01, 0.99))


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-min(value, 50.0)))
    exponent = math.exp(max(value, -50.0))
    return exponent / (1.0 + exponent)


def _round_or_none(value: Any) -> Any:
    if isinstance(value, (float, np.floating)):
        return round(float(value), 6)
    return value


def _insertion_word_index(
    start_sample: int,
    end_sample: int,
    target_phones: list[dict[str, Any]],
) -> int | None:
    matched = [
        phone
        for phone in target_phones
        if phone.get("status") == "matched"
        and phone.get("start_sample") is not None
    ]
    if not matched:
        return None
    midpoint = (start_sample + end_sample) / 2.0
    for phone in matched:
        if phone["start_sample"] <= midpoint <= phone["end_sample"]:
            return int(phone["word_index"])
    previous = [
        phone for phone in matched if phone["end_sample"] <= midpoint
    ]
    following = [
        phone for phone in matched if phone["start_sample"] >= midpoint
    ]
    if previous and following:
        previous_distance = midpoint - max(p["end_sample"] for p in previous)
        following_distance = min(p["start_sample"] for p in following) - midpoint
        selected = (
            max(previous, key=lambda p: p["end_sample"])
            if previous_distance <= following_distance
            else min(following, key=lambda p: p["start_sample"])
        )
        return int(selected["word_index"])
    selected = previous[-1] if previous else following[0]
    return int(selected["word_index"])


def _base_phoneme_score(
    features: dict[str, Any], alignment_confidence: float
) -> float:
    similarities = feature_similarity(features)
    value = (
        0.55 * similarities["spectral_similarity"]
        + 0.20 * similarities["f0_similarity"]
        + 0.15 * similarities["duration_similarity"]
        + 0.10 * alignment_confidence
    )
    return float(np.clip(value * 100.0, 0.0, 100.0))


def _substitution_decision(
    features: dict[str, Any],
    thresholds: DiagnosisThresholds,
) -> dict[str, Any]:
    spectral = features.get("spectral_envelope_distance")
    nearest = features.get("nearest_other_phoneme")
    nearest_distance = features.get("nearest_other_distance")
    f0 = features.get("f0", {})
    median_deviation = f0.get("f0_median_deviation_semitones")
    trend_deviation = f0.get("f0_trend_deviation_semitones")

    spectral_excess = (
        float(spectral) - thresholds.substitution_spectral_distance
        if spectral is not None
        else -1.0
    )
    alternative_margin = (
        float(spectral) - float(nearest_distance)
        if spectral is not None and nearest_distance is not None
        else -1.0
    )
    tone_deviation = max(
        abs(float(median_deviation)) if median_deviation is not None else 0.0,
        abs(float(trend_deviation)) if trend_deviation is not None else 0.0,
    )
    spectral_rule = (
        spectral_excess >= 0.0
        and alternative_margin >= thresholds.substitution_margin
        and nearest is not None
    )
    tone_rule = (
        tone_deviation >= thresholds.substitution_f0_semitones
        and nearest is not None
    )

    confidence = 0.0
    if spectral_rule:
        confidence = max(
            confidence,
            _sigmoid(spectral_excess * 12.0)
            * _sigmoid((alternative_margin - thresholds.substitution_margin) * 20.0),
        )
    if tone_rule:
        confidence = max(
            confidence,
            _sigmoid((tone_deviation - thresholds.substitution_f0_semitones) * 1.5),
        )
    is_substitution = bool(spectral_rule or tone_rule)
    reason = []
    if spectral_rule:
        reason.append("spectral envelope is closer to another phoneme reference")
    if tone_rule:
        reason.append("F0 contour deviates from the lexical-tone reference")

    return {
        "is_substitution": is_substitution,
        "observed_phoneme": nearest if is_substitution else None,
        "confidence": round(_clip01(confidence) if is_substitution else 0.0, 6),
        "evidence": {
            "spectral_envelope_distance": _round_or_none(spectral),
            "substitution_spectral_threshold": thresholds.substitution_spectral_distance,
            "nearest_other_phoneme": nearest,
            "nearest_other_distance": _round_or_none(nearest_distance),
            "alternative_distance_margin": (
                round(alternative_margin, 6) if alternative_margin >= 0 else None
            ),
            "substitution_margin_threshold": thresholds.substitution_margin,
            "f0_median_deviation_semitones": median_deviation,
            "f0_trend_deviation_semitones": trend_deviation,
            "substitution_f0_threshold_semitones": thresholds.substitution_f0_semitones,
            "decision_rules": [
                "spectral_distance >= threshold AND nearest_alternative < target_distance - margin",
                "OR f0_contour_deviation >= threshold with an available alternative",
            ],
            "reason": reason,
        },
    }


def build_diagnosis(
    analysis: FrameAnalysis,
    vad: dict[str, Any],
    target: ExpandedTarget,
    alignment: dict[str, Any],
    lexicon: Lexicon,
    thresholds: DiagnosisThresholds,
) -> dict[str, Any]:
    accepted_insertions: list[dict[str, Any]] = []
    rejected_insertions: list[dict[str, Any]] = []
    target_phones: list[dict[str, Any]] = []

    for phone in alignment.get("phones", []):
        row = {
            **phone,
            "kind": "target",
            "target_phoneme": phone["phoneme"],
            "observed_phoneme": None,
            "error": None,
            "score": None,
            "features": {},
        }
        reference = lexicon.phonemes[phone["phoneme"]]
        if phone["status"] == "matched":
            features = extract_phoneme_features(
                analysis,
                phone["frame_indices"],
                reference,
                lexicon,
                target_name=phone["phoneme"],
                segment_start_sample=phone["start_sample"],
                segment_end_sample=phone["end_sample"],
            )
            row["features"] = features
            base_score = _base_phoneme_score(
                features, float(phone["alignment_confidence"])
            )
            decision = _substitution_decision(features, thresholds)
            if decision["is_substitution"]:
                row["observed_phoneme"] = decision["observed_phoneme"]
                row["error"] = {
                    "type": "substitution",
                    "confidence": decision["confidence"],
                    "observed_phoneme": decision["observed_phoneme"],
                    "evidence": decision["evidence"],
                }
                row["score"] = round(
                    min(base_score, 55.0 - 10.0 * decision["confidence"]), 2
                )
            else:
                row["score"] = round(base_score, 2)
                row["error"] = None
        else:
            omission_confidence = float(phone["alignment_confidence"])
            if omission_confidence >= thresholds.omission_min_confidence:
                row["error"] = {
                    "type": "omission",
                    "confidence": round(min(omission_confidence, 0.95), 6),
                    "observed_phoneme": None,
                    "evidence": {
                        "alignment_status": "deletion",
                        "aligned_duration_ms": 0.0,
                        "duration_ratio": 0.0,
                        "omission_confidence_threshold": thresholds.omission_min_confidence,
                        "decision_rule": "target phoneme received no speech frames",
                    },
                }
            row["score"] = 0.0
            row["features"] = {
                "spectral_envelope_distance": None,
                "duration_ratio": 0.0,
                "expected_duration_ms": reference.expected_duration_ms,
                "duration_deviation_ms": -reference.expected_duration_ms,
                "f0": {
                    "voiced_ratio": 0.0,
                    "f0_median_deviation_semitones": None,
                    "f0_trend_deviation_semitones": None,
                    "f0_direction": "unvoiced_or_missing",
                },
                "band_directions": {},
            }
        target_phones.append(row)

    for insertion in alignment.get("insertions", []):
        nearest_name = insertion["nearest_phoneme"]
        reference = lexicon.phonemes.get(nearest_name)
        features = extract_phoneme_features(
            analysis,
            insertion["frame_indices"],
            reference,
            lexicon,
            target_name=None,
            segment_start_sample=insertion["start_sample"],
            segment_end_sample=insertion["end_sample"],
        )
        confidence = float(insertion["alignment_confidence"])
        accepted = (
            confidence >= thresholds.insertion_min_confidence
            and insertion["duration_ms"] >= thresholds.insertion_min_duration_ms
        )
        row = {
            **insertion,
            "kind": "insertion",
            "target_phoneme": None,
            "phoneme": None,
            "observed_phoneme": nearest_name,
            "word_index": _insertion_word_index(
                int(insertion["start_sample"]),
                int(insertion["end_sample"]),
                target_phones,
            ),
            "features": features,
            "score": 0.0,
            "error": None,
        }
        if accepted:
            row["error"] = {
                "type": "insertion",
                "confidence": round(min(confidence, 0.95), 6),
                "observed_phoneme": nearest_name,
                "evidence": {
                    "aligned_duration_ms": insertion["duration_ms"],
                    "insertion_min_duration_ms": thresholds.insertion_min_duration_ms,
                    "nearest_phoneme_distance": insertion["nearest_phoneme_distance"],
                    "insertion_confidence_threshold": thresholds.insertion_min_confidence,
                    "decision_rule": "extra speech interval not assigned to any target phoneme",
                },
            }
            accepted_insertions.append(row)
        else:
            rejected_insertions.append(
                {
                    **row,
                    "rejection_reason": (
                        "duration below threshold"
                        if insertion["duration_ms"] < thresholds.insertion_min_duration_ms
                        else "alignment confidence below threshold"
                    ),
                }
            )
        # Rejected insertion candidates remain auditable but are not scored.
        row["accepted_error"] = accepted

    errors: list[dict[str, Any]] = []
    sequence_rank = 0
    ledger_candidates: list[tuple[tuple[float, float, int], dict[str, Any]]] = []
    for row in target_phones:
        sort_key = (
            float(row["start_sample"]) if row.get("start_sample") is not None else -1.0,
            float(row["start_sample"]) if row.get("start_sample") is not None else -1.0,
            sequence_rank,
        )
        ledger_candidates.append((sort_key, row))
        sequence_rank += 1
    for row in accepted_insertions:
        sort_key = (
            float(row["start_sample"]),
            float(row["end_sample"]),
            sequence_rank,
        )
        ledger_candidates.append((sort_key, row))
        sequence_rank += 1
    ledger_candidates.sort(key=lambda item: item[0])

    phoneme_ledger: list[dict[str, Any]] = []
    for ledger_index, (_, row) in enumerate(ledger_candidates):
        row["ledger_index"] = ledger_index
        row["phoneme_score"] = row["score"]
        if row["error"] is not None:
            error = row["error"]
            error["error_id"] = f"E{len(errors) + 1:04d}"
            error["kind"] = row["kind"]
            error["word_index"] = row.get("word_index")
            error["word"] = (
                target.words[row["word_index"]]["text"]
                if row.get("word_index") is not None
                else None
            )
            error["target_phoneme"] = row.get("target_phoneme")
            error["phoneme_index"] = row.get("index")
            error["start_frame"] = row.get("start_frame")
            error["end_frame"] = row.get("end_frame")
            error["start_sample"] = row.get("start_sample")
            error["end_sample"] = row.get("end_sample")
            error["start_ms"] = (
                round(row["start_sample"] / analysis.sample_rate * 1000.0, 3)
                if row.get("start_sample") is not None
                else None
            )
            error["end_ms"] = (
                round(row["end_sample"] / analysis.sample_rate * 1000.0, 3)
                if row.get("end_sample") is not None
                else None
            )
            errors.append(error)
        phoneme_ledger.append(row)

    audio_info = {
        "sample_rate": analysis.sample_rate,
        "frame_length_samples": analysis.frame_length,
        "frame_hop_samples": analysis.frame_hop,
        "frame_length_ms": round(analysis.frame_length_ms, 3),
        "frame_hop_ms": round(analysis.frame_hop_ms, 3),
        "n_frames": analysis.n_frames,
    }
    aggregation = aggregate_scores(
        target, phoneme_ledger, errors, audio_info
    )
    advice = build_advice(
        errors, phoneme_ledger, target, lexicon, audio_info
    )
    return {
        "phoneme_ledger": phoneme_ledger,
        "errors": errors,
        "rejected_insertion_candidates": rejected_insertions,
        "words": aggregation["words"],
        "sentences": aggregation["sentences"],
        "overall": aggregation["overall"],
        "scoring": aggregation["scoring"],
        "improvement_advice": advice["improvement_advice"],
        "high_frequency_issues": advice["high_frequency_issues"],
        "error_count": len(errors),
        "error_counts": {
            "substitution": sum(
                1 for error in errors if error["type"] == "substitution"
            ),
            "omission": sum(
                1 for error in errors if error["type"] == "omission"
            ),
            "insertion": sum(
                1 for error in errors if error["type"] == "insertion"
            ),
        },
    }


def aggregate_scores(
    target: ExpandedTarget,
    ledger: list[dict[str, Any]],
    errors: list[dict[str, Any]],
    audio_info: dict[str, Any],
) -> dict[str, Any]:
    target_rows = [row for row in ledger if row["kind"] == "target"]
    insertion_rows = [
        row
        for row in ledger
        if row["kind"] == "insertion" and row.get("error") is not None
    ]
    error_by_ledger = {
        row["ledger_index"]: row["error"] for row in ledger if row.get("error")
    }

    words_payload: list[dict[str, Any]] = []
    for word in target.words:
        word_index = word["word_index"]
        rows = [
            row for row in target_rows if row.get("word_index") == word_index
        ]
        insertion_rows_for_word = [
            row for row in insertion_rows if row.get("word_index") == word_index
        ]
        weights = [
            float(row.get("duration_ratio") or 0.0)
            for row in rows
        ]
        expected_weights = [
            max(
                float(row.get("features", {}).get("expected_duration_ms") or 1.0),
                1.0,
            )
            for row in rows
        ]
        weighted_sum = sum(
            float(row.get("phoneme_score") or 0.0) * weight
            for row, weight in zip(rows, expected_weights)
        )
        denominator = sum(expected_weights)
        base_score = weighted_sum / denominator if denominator else 0.0
        substitution_count = sum(
            1
            for row in rows
            if row.get("error") is not None
            and row["error"]["type"] == "substitution"
        )
        omission_count = sum(
            1
            for row in rows
            if row.get("error") is not None and row["error"]["type"] == "omission"
        )
        insertion_count = len(insertion_rows_for_word)
        insertion_penalty = min(30.0, 8.0 * insertion_count)
        final_score = max(0.0, base_score - insertion_penalty)

        deductions: list[dict[str, Any]] = []
        omitted_phones = [
            row["target_phoneme"]
            for row in rows
            if row.get("error") is not None and row["error"]["type"] == "omission"
        ]
        substituted_phones = [
            {
                "target": row["target_phoneme"],
                "observed": row["error"]["observed_phoneme"],
            }
            for row in rows
            if row.get("error") is not None
            and row["error"]["type"] == "substitution"
        ]
        inserted_phones = [
            {
                "observed": row["observed_phoneme"],
                "duration_ms": row["duration_ms"],
            }
            for row in insertion_rows_for_word
        ]
        if omission_count:
            deductions.append(
                {
                    "source": "omission",
                    "count": omission_count,
                    "phonemes": omitted_phones,
                    "score_effect": "omitted target phonemes contribute 0 to the weighted mean",
                }
            )
        if substitution_count:
            deductions.append(
                {
                    "source": "substitution",
                    "count": substitution_count,
                    "phonemes": substituted_phones,
                    "score_effect": "substituted phoneme scores are capped below 55",
                }
            )
        if insertion_count:
            deductions.append(
                {
                    "source": "insertion",
                    "count": insertion_count,
                    "phonemes": inserted_phones,
                    "score_effect": f"{insertion_penalty:.1f} point word penalty",
                }
            )
        words_payload.append(
            {
                "word_index": word_index,
                "sentence_index": word["sentence_index"],
                "text": word["text"],
                "char_start": word["char_start"],
                "char_end": word["char_end"],
                "chosen_variant_id": rows[0]["variant_id"] if rows else None,
                "target_phoneme_count": len(rows),
                "matched_phoneme_count": sum(
                    1 for row in rows if row.get("status") == "matched"
                ),
                "omitted_phoneme_count": omission_count,
                "substitution_count": substitution_count,
                "insertion_count": insertion_count,
                "participating_phoneme_indices": [
                    row["index"] for row in rows if row.get("index") is not None
                ],
                "base_score": round(base_score, 2),
                "insertion_penalty": round(insertion_penalty, 2),
                "score": round(final_score, 2),
                "deductions": deductions,
                "weighting": "expected-duration weighted mean of target phoneme scores",
            }
        )

    sentences_payload: list[dict[str, Any]] = []
    for sentence in target.sentences:
        sentence_words = [
            payload
            for payload in words_payload
            if payload["sentence_index"] == sentence["index"]
        ]
        count = sum(word["target_phoneme_count"] for word in sentence_words)
        if count:
            weighted_score = sum(
                word["score"] * word["target_phoneme_count"]
                for word in sentence_words
            )
            score = weighted_score / count
        else:
            score = 0.0
        sentence_errors = [
            error
            for error in errors
            if error.get("word_index") is not None
            and target.words[error["word_index"]]["sentence_index"]
            == sentence["index"]
        ]
        sentence_payload = {
            "sentence_index": sentence["index"],
            "text": sentence["text"],
            "word_indices": sentence["word_indices"],
            "target_phoneme_count": count,
            "score": round(score, 2),
            "substitution_count": sum(
                1 for error in sentence_errors if error["type"] == "substitution"
            ),
            "omission_count": sum(
                1 for error in sentence_errors if error["type"] == "omission"
            ),
            "insertion_count": sum(
                1 for error in sentence_errors if error["type"] == "insertion"
            ),
            "deduction_sources": [
                {
                    "source": source,
                    "count": sum(
                        1 for error in sentence_errors if error["type"] == source
                    ),
                }
                for source in ("substitution", "omission", "insertion")
                if any(error["type"] == source for error in sentence_errors)
            ],
            "weighting": "target-phoneme-count weighted mean of word scores",
        }
        sentences_payload.append(sentence_payload)

    total_target = sum(row["target_phoneme_count"] for row in words_payload)
    if total_target:
        overall_score = sum(
            sentence["score"] * sentence["target_phoneme_count"]
            for sentence in sentences_payload
        ) / total_target
    else:
        overall_score = 0.0
    counts = {
        "target": len(target_rows),
        "matched": sum(1 for row in target_rows if row.get("status") == "matched"),
        "substitution": sum(
            1
            for row in target_rows
            if row.get("error") is not None
            and row["error"]["type"] == "substitution"
        ),
        "omission": sum(
            1
            for row in target_rows
            if row.get("error") is not None and row["error"]["type"] == "omission"
        ),
        "insertion": len(insertion_rows),
    }
    overall = {
        "score": round(float(overall_score), 2),
        "target_phoneme_count": counts["target"],
        "matched_phoneme_count": counts["matched"],
        "substitution_count": counts["substitution"],
        "omission_count": counts["omission"],
        "insertion_count": counts["insertion"],
        "participation": {
            "word_count": len(words_payload),
            "sentence_count": len(sentences_payload),
            "phoneme_count_delta": (
                counts["matched"] + counts["insertion"] - counts["target"]
            ),
        },
        "deduction_sources": [
            {"source": error_type, "count": counts[error_type]}
            for error_type in ("substitution", "omission", "insertion")
            if counts[error_type]
        ],
        "weighting": "target-phoneme-count weighted mean of sentence scores",
    }
    scoring = {
        "phoneme_score": {
            "range": "0-100",
            "components": {
                "spectral_similarity": 0.55,
                "f0_similarity": 0.20,
                "duration_similarity": 0.15,
                "alignment_confidence": 0.10,
            },
            "substitution_cap": "min(base score, 55 - 10 * substitution confidence)",
            "omission_score": 0,
        },
        "word_score": "expected-duration weighted mean of target phoneme scores, minus 8 points per accepted insertion (capped at 30)",
        "sentence_score": "target-phoneme-count weighted mean of word scores",
        "overall_score": "target-phoneme-count weighted mean of sentence scores",
        "participating_phoneme_counts": counts,
        "note": "omissions contribute zero over the full target-phoneme denominator; insertions add an explicit word penalty and are listed in deduction_sources",
        "frame_configuration": audio_info,
    }
    return {
        "words": words_payload,
        "sentences": sentences_payload,
        "overall": overall,
        "scoring": scoring,
    }


def _acoustic_direction(features: dict[str, Any], error: dict[str, Any]) -> dict[str, Any]:
    if error["type"] == "omission":
        return {
            "summary": "目标音素在有效语音中没有对应时长",
            "alignment": "missing",
        }
    bands = features.get("band_directions", {})
    f0 = features.get("f0", {})
    return {
        "spectral_bands": bands,
        "spectral_envelope_distance": features.get("spectral_envelope_distance"),
        "f0_direction": f0.get("f0_direction"),
        "f0_median_deviation_semitones": f0.get("f0_median_deviation_semitones"),
        "f0_trend_deviation_semitones": f0.get("f0_trend_deviation_semitones"),
        "duration_ratio": features.get("duration_ratio"),
        "duration_deviation_ms": features.get("duration_deviation_ms"),
    }


def _direction_text(direction: dict[str, Any]) -> str:
    if direction.get("alignment") == "missing":
        return "该目标音素在语音段中未获得有效帧，时长比为 0"
    parts: list[str] = []
    bands = direction.get("spectral_bands", {})
    translated = {"low": "低频", "mid": "中频", "high": "高频"}
    for name in ("low", "mid", "high"):
        band = bands.get(name, {})
        if band.get("direction") == "higher":
            parts.append(f"{translated[name]}能量偏强")
        elif band.get("direction") == "lower":
            parts.append(f"{translated[name]}能量偏弱")
    f0_direction = direction.get("f0_direction")
    if f0_direction == "higher":
        parts.append("基频整体偏高")
    elif f0_direction == "lower":
        parts.append("基频整体偏低")
    ratio = direction.get("duration_ratio")
    if ratio is not None:
        if ratio > 1.35:
            parts.append("音素时长明显拉长")
        elif ratio < 0.65:
            parts.append("音素时长明显缩短")
    distance = direction.get("spectral_envelope_distance")
    if not parts and distance is not None:
        parts.append(f"梅尔频带谱包络与参考向量偏离 {distance:.3f}")
    return "；".join(parts) if parts else "声学特征与参考音素存在可测偏差"


def build_advice(
    errors: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    target: ExpandedTarget,
    lexicon: Lexicon,
    audio_info: dict[str, Any],
) -> dict[str, Any]:
    del audio_info
    ledger_by_error_id = {
        row["error"]["error_id"]: row
        for row in ledger
        if row.get("error") is not None
    }
    merged: dict[tuple[str, str | None, str | None], list[dict[str, Any]]] = (
        defaultdict(list)
    )
    for error in errors:
        key = (
            error["type"],
            error.get("target_phoneme"),
            error.get("observed_phoneme"),
        )
        merged[key].append(error)

    advice_payload: list[dict[str, Any]] = []
    for advice_index, (key, group_errors) in enumerate(
        sorted(merged.items(), key=lambda item: (item[0][0], str(item[0][1]), str(item[0][2])))
    ):
        error_type, target_phoneme, observed_phoneme = key
        occurrences = []
        row = ledger_by_error_id[group_errors[0]["error_id"]]
        features = row.get("features", {})
        direction = _acoustic_direction(features, group_errors[0])
        direction_text = _direction_text(direction)
        for error in group_errors:
            word_index = error.get("word_index")
            occurrences.append(
                {
                    "error_id": error["error_id"],
                    "word_index": word_index,
                    "word": (
                        target.words[word_index]["text"]
                        if word_index is not None
                        else None
                    ),
                    "start_ms": error.get("start_ms"),
                    "end_ms": error.get("end_ms"),
                }
            )

        target_reference = (
            lexicon.phonemes.get(target_phoneme) if target_phoneme else None
        )
        articulation = (
            target_reference.articulation
            if target_reference and target_reference.articulation
            else "按标准音素发音部位和发音方法重新示范"
        )
        if error_type == "substitution":
            observed = observed_phoneme or "另一音素"
            summary = (
                f"目标音素 {target_phoneme} 被听成/发成 {observed}；"
                f"实测偏差方向：{direction_text}。"
            )
            recommendation = (
                f"先把 {target_phoneme} 拆成起始→韵腹→收尾慢读，再与 {observed} 做最小对立对；"
                f"录音后只比较这一段，确认谱包络回到目标方向。目标要点：{articulation}"
            )
        elif error_type == "omission":
            summary = (
                f"目标音素 {target_phoneme} 缺失；对齐后该音素时长为 0，"
                f"前后语音直接相连。"
            )
            recommendation = (
                f"按词重读并刻意保留 {target_phoneme} 的发音时隙，先用节拍器逐音素拍读，"
                f"再恢复自然语速。目标要点：{articulation}"
            )
        else:
            summary = (
                f"在目标序列之外检出额外音素（最接近 {observed_phoneme}），"
                f"持续时间 {row.get('duration_ms')} ms。"
            )
            recommendation = (
                f"对照原文删除多读的音节，先做慢速跟读并在词间停顿，再逐步提速；"
                f"重点检查是否把相邻音节重复或自行添加了语气音。"
            )

        advice_id = f"A{advice_index + 1:04d}"
        occurrences_count = len(group_errors)
        item = {
            "advice_id": advice_id,
            "error_type": error_type,
            "target_phoneme": target_phoneme,
            "observed_phoneme": observed_phoneme,
            "occurrences": occurrences_count,
            "words": sorted(
                {
                    occurrence["word"]
                    for occurrence in occurrences
                    if occurrence["word"] is not None
                }
            ),
            "locations": occurrences,
            "acoustic_direction": direction,
            "direction_text": direction_text,
            "target_articulation": articulation,
            "summary": summary,
            "recommendation": recommendation,
            "high_frequency": occurrences_count >= 2,
        }
        advice_payload.append(item)
        for error in group_errors:
            error["advice_id"] = advice_id

    high_frequency = [
        {
            "advice_id": item["advice_id"],
            "error_type": item["error_type"],
            "target_phoneme": item["target_phoneme"],
            "observed_phoneme": item["observed_phoneme"],
            "occurrences": item["occurrences"],
            "words": item["words"],
            "summary": item["summary"],
            "recommendation": item["recommendation"],
        }
        for item in advice_payload
        if item["high_frequency"]
    ]
    return {
        "improvement_advice": advice_payload,
        "high_frequency_issues": high_frequency,
    }

