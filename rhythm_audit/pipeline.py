"""节奏时序偏差审计主流水线。"""

from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .annotation import load_annotation, validate_annotation
from .config import load_config
from .grading import build_sentence_report
from .pause import classify_pauses
from .persistence import canonical_json, fingerprint_bytes, fingerprint_text
from .syllable import segment_syllables
from .vad import detect_voiced_segments
from .wavio import read_wav
from .words import classify_words

SCHEMA_VERSION = 1


def analyze_recording(
    wav_path: str | Path,
    annotation_path: str | Path,
    config_path: str | Path,
    student_id: str,
    batch_id: str,
    recording_id: str,
    run_id: str,
) -> dict[str, Any]:
    """对单条练习录音执行完整离线审计并返回可持久化结果。"""
    wav_path = Path(wav_path)
    annotation_path = Path(annotation_path)
    config_path = Path(config_path)

    samples, sample_rate = read_wav(wav_path)
    config = load_config(config_path)
    annotation = load_annotation(annotation_path)

    wav_bytes = wav_path.read_bytes()
    validation = validate_annotation(annotation, sample_rate, total_samples=len(samples))

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "student_id": student_id,
        "batch_id": batch_id,
        "recording_id": recording_id,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sample_rate": sample_rate,
        "total_samples": int(len(samples)),
        "duration_ms": round(len(samples) / sample_rate * 1000.0, 3),
        "input_fingerprints": {
            "recording_sha256": fingerprint_bytes(wav_bytes),
            "annotation_sha256": fingerprint_text(annotation_path.read_text(encoding="utf-8")),
            "config_sha256": fingerprint_text(config_path.read_text(encoding="utf-8")),
        },
        "config_snapshot": config,
        "validation": validation,
        "segmentation": None,
        "sentence_reports": [],
        "deviation_register": {"syllables": [], "pauses": [], "words": []},
        "reference_bands": [],
        "status": "computed" if validation["ready_for_alignment"] else "not_computed",
    }

    if not validation["ready_for_alignment"]:
        result["not_computed_reason"] = "标注对齐校验未通过，跳过后续音节与停顿对齐"
        return result

    vad = detect_voiced_segments(samples, sample_rate, config)
    result["segmentation"] = {
        "voiced_segments": vad["voiced_segments"],
        "silence_segments": vad["silence_segments"],
        "frame_count": vad["frame_count"],
        "frame_hop_ms": config["frame"]["hop_ms"],
        "frame_length_ms": config["frame"]["length_ms"],
    }

    syllable_results = segment_syllables(
        samples, sample_rate, vad["voiced_segments"], annotation, config
    )
    pause_records = classify_pauses(
        vad["silence_segments"], vad["voiced_segments"], annotation, sample_rate, config
    )
    word_records = classify_words(syllable_results, annotation, sample_rate, config)

    sentence_reports = [
        build_sentence_report(
            sentence,
            syllable_results,
            pause_records,
            word_records,
            sample_rate,
            config,
        )
        for sentence in annotation["sentences"]
    ]
    result["sentence_reports"] = sentence_reports
    result["deviation_register"] = {
        "syllables": [
            item
            for report in sentence_reports
            for item in report["syllable_deviations"]
            if item["status"] != "within_tolerance"
        ],
        "pauses": [
            item
            for report in sentence_reports
            for item in report["pause_deviations"]
            if item["code"] != "matched_pause" or item.get("deviation_types")
        ],
        "words": [
            item
            for report in sentence_reports
            for item in report["word_deviations"]
            if item["classification"] != "within_tolerance"
        ],
    }
    result["reference_bands"] = [
        {
            "sentence_id": report["sentence_id"],
            "band_id": report["reference_band"]["id"],
            "band_label": report["reference_band"]["label"],
            "empty_deviation_conclusion": report["reference_band"]["empty_deviation_conclusion"],
            "trace": report["reference_band"]["trace"],
        }
        for report in sentence_reports
    ]
    return result


def result_fingerprint(result: dict[str, Any]) -> str:
    return fingerprint_text(canonical_json(result))

