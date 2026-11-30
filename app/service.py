from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .alignment import align_best_variant
from .audio import analyze_frames, detect_voice_activity, load_wav
from .config import (
    ASSIGNMENTS_DIR,
    SETTINGS,
    DiagnosisThresholds,
    alignment_config_dict,
)
from .diagnosis import build_diagnosis
from .errors import (
    AssignmentNotFoundError,
    InvalidThresholdsError,
    ServiceError,
)
from .lexicon import expand_target, load_lexicon
from .storage import (
    REPORT_ARTIFACTS,
    atomic_write_json,
    job_directory,
    job_exists,
    load_metadata,
    load_report,
    persist_job,
    valid_job_id,
)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def parse_thresholds(raw: str | dict[str, Any] | None) -> DiagnosisThresholds:
    if raw is None or raw == "":
        return SETTINGS.thresholds
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InvalidThresholdsError(
                f"thresholds must be a JSON object: {exc}",
                details={"received": raw[:200]},
            ) from exc
    else:
        parsed = raw
    if not isinstance(parsed, dict):
        raise InvalidThresholdsError("thresholds must be a JSON object")

    allowed = set(DiagnosisThresholds.__dataclass_fields__.keys())
    unknown = sorted(set(parsed) - allowed)
    if unknown:
        raise InvalidThresholdsError(
            "unknown threshold keys",
            details={
                "unknown_keys": unknown,
                "allowed_keys": sorted(allowed),
            },
        )
    values: dict[str, float] = {}
    for key, value in parsed.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InvalidThresholdsError(
                f"threshold {key!r} must be numeric",
                details={"key": key, "value": value},
            )
        numeric = float(value)
        if not math.isfinite(numeric) or numeric < 0.0:
            raise InvalidThresholdsError(
                f"threshold {key!r} must be a finite non-negative number",
                details={"key": key, "value": value},
            )
        values[key] = numeric

    if values.get("substitution_spectral_distance", 0.0) > 2.0:
        raise InvalidThresholdsError(
            "substitution_spectral_distance must not exceed 2.0",
            details={
                "substitution_spectral_distance": values[
                    "substitution_spectral_distance"
                ]
            },
        )
    for key in (
        "insertion_min_confidence",
        "omission_min_confidence",
    ):
        if key in values and values[key] > 1.0:
            raise InvalidThresholdsError(
                f"{key} must be in [0, 1]", details={key: values[key]}
            )
    return DiagnosisThresholds(**values)


def list_assignments() -> list[dict[str, Any]]:
    assignments = []
    for path in sorted(ASSIGNMENTS_DIR.glob("*.json")):
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        assignments.append(payload)
    return assignments


def load_assignment(assignment_id: str) -> dict[str, Any]:
    path = ASSIGNMENTS_DIR / f"{assignment_id}.json"
    if not path.exists():
        raise AssignmentNotFoundError(
            f"assignment {assignment_id!r} not found",
            details={"assignment_id": assignment_id},
        )
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _no_speech_alignment_and_diagnosis(
    target: Any,
    analysis: Any,
    vad: dict[str, Any],
    lexicon: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    first_combination = target.candidate_phoneme_sequences(max_candidates=1)[0]
    target_phonemes = target.materialize(first_combination)
    rows = []
    for phone in target_phonemes:
        rows.append(
            {
                **phone,
                "kind": "target",
                "target_phoneme": phone["phoneme"],
                "observed_phoneme": None,
                "status": "not_evaluated",
                "start_position": None,
                "end_position": None,
                "start_frame": None,
                "end_frame": None,
                "frame_indices": [],
                "start_sample": None,
                "end_sample": None,
                "duration_ms": None,
                "duration_ratio": None,
                "alignment_confidence": None,
                "alignment_cost": None,
                "emission_distance": None,
                "features": {},
                "error": None,
                "score": None,
                "phoneme_score": None,
                "ledger_index": len(rows),
            }
        )
    expected_ms = [
        lexicon.phonemes[phone["phoneme"]].expected_duration_ms
        for phone in target_phonemes
    ]
    words = []
    for word in target.words:
        word_rows = [
            row for row in rows if row["word_index"] == word["word_index"]
        ]
        words.append(
            {
                "word_index": word["word_index"],
                "sentence_index": word["sentence_index"],
                "text": word["text"],
                "target_phoneme_count": len(word_rows),
                "matched_phoneme_count": 0,
                "score": None,
                "deductions": [
                    {
                        "source": "no_speech",
                        "count": len(word_rows),
                        "score_effect": "not scored because no valid speech interval was detected",
                    }
                ],
                "weighting": "not applicable",
            }
        )
    sentences = [
        {
            "sentence_index": sentence["index"],
            "text": sentence["text"],
            "word_indices": sentence["word_indices"],
            "target_phoneme_count": sum(
                1
                for phone in target_phonemes
                if phone["sentence_index"] == sentence["index"]
            ),
            "score": None,
            "deduction_sources": [{"source": "no_speech", "count": 1}],
            "weighting": "not applicable",
        }
        for sentence in target.sentences
    ]
    alignment = {
        "status": "no_speech",
        "input_classification": vad["input_classification"],
        "algorithm": alignment_config_dict(SETTINGS.alignment)["algorithm"],
        "chosen_variant_ids": [
            variant.variant_id for variant in first_combination
        ],
        "target_phonemes": target_phonemes,
        "phonemes": [],
        "insertions": [],
        "boundaries_monotonic": True,
        "boundary_validation": {
            "valid": True,
            "reason": "no speech frames; no boundaries were invented",
        },
        "coverage_ratio": 0.0,
        "active_frame_count": 0,
        "frame_grid": {
            "frame_length_samples": analysis.frame_length,
            "frame_hop_samples": analysis.frame_hop,
            "frame_length_ms": round(analysis.frame_length_ms, 3),
            "frame_hop_ms": round(analysis.frame_hop_ms, 3),
            "total_frames": analysis.n_frames,
        },
        "variant_selection": [
            {
                "word_index": word["word_index"],
                "word": word["text"],
                "chosen_variant_id": first_combination[
                    word["word_index"]
                ].variant_id,
                "chosen_phonemes": list(
                    first_combination[word["word_index"]].phonemes
                ),
            }
            for word in target.words
        ],
    }
    diagnosis = {
        "phoneme_ledger": rows,
        "errors": [],
        "rejected_insertion_candidates": [],
        "words": words,
        "sentences": sentences,
        "overall": {
            "score": None,
            "diagnosis_status": vad["input_classification"],
            "target_phoneme_count": len(rows),
            "matched_phoneme_count": 0,
            "substitution_count": 0,
            "omission_count": 0,
            "insertion_count": 0,
            "participation": {
                "word_count": len(words),
                "sentence_count": len(sentences),
                "phoneme_count_delta": None,
            },
            "deduction_sources": [{"source": "no_speech", "count": 1}],
            "weighting": "not applicable",
        },
        "scoring": {
            "phoneme_score": "not computed without a valid speech interval",
            "word_score": "not computed",
            "sentence_score": "not computed",
            "overall_score": "not computed",
            "participating_phoneme_counts": {
                "target": len(rows),
                "matched": 0,
            },
            "frame_configuration": {
                "frame_length_ms": round(analysis.frame_length_ms, 3),
                "frame_hop_ms": round(analysis.frame_hop_ms, 3),
            },
        },
        "improvement_advice": [],
        "high_frequency_issues": [],
        "error_count": 0,
        "error_counts": {
            "substitution": 0,
            "omission": 0,
            "insertion": 0,
        },
        "expected_duration_ms_total": round(sum(expected_ms), 3),
    }
    return alignment, diagnosis


def _boundary_validation(
    phones: list[dict[str, Any]],
    vad: dict[str, Any],
    sample_length: int,
) -> dict[str, Any]:
    if not phones:
        return {"valid": True, "reason": "no target phones"}
    speech_segments = vad.get("speech_segments", [])
    speech_start = min(
        (segment["start_sample"] for segment in speech_segments),
        default=0,
    )
    speech_end = max(
        (segment["end_sample"] for segment in speech_segments),
        default=sample_length,
    )
    previous_end = speech_start
    issues = []
    for phone in phones:
        start = phone.get("start_sample")
        end = phone.get("end_sample")
        if start is None or end is None:
            continue
        start = int(start)
        end = int(end)
        if start < speech_start or end > speech_end or start > end:
            issues.append(
                {
                    "phoneme_index": phone.get("index"),
                    "start_sample": start,
                    "end_sample": end,
                }
            )
        if start < previous_end:
            issues.append(
                {
                    "phoneme_index": phone.get("index"),
                    "reason": "start precedes previous phoneme end",
                    "start_sample": start,
                    "previous_end_sample": previous_end,
                }
            )
        previous_end = max(previous_end, end)
    return {
        "valid": not issues,
        "speech_start_sample": speech_start,
        "speech_end_sample": speech_end,
        "sample_length": sample_length,
        "issues": issues,
    }


def diagnose_audio(
    *,
    audio_bytes: bytes,
    input_filename: str,
    target_text: str,
    assignment_id: str | None,
    thresholds: DiagnosisThresholds,
    job_id: str | None = None,
    input_source: str = "upload",
) -> dict[str, Any]:
    audio_sha = sha256_bytes(audio_bytes)
    if job_id is None:
        job_id = uuid.uuid4().hex
    if not valid_job_id(job_id):
        raise ServiceError(
            "job_id must contain only letters, digits, underscore and hyphen",
            details={"job_id": job_id},
            status_code=422,
        )
    if job_exists(job_id):
        metadata = load_metadata(job_id)
        identity = {
            "audio_sha256": audio_sha,
            "target_text": target_text,
            "thresholds": thresholds.normalized(),
        }
        stored_identity = {
            "audio_sha256": metadata.get("audio_sha256"),
            "target_text": metadata.get("target_text"),
            "thresholds": metadata.get("thresholds"),
        }
        if identity != stored_identity:
            raise ServiceError(
                "job_id already exists with different input or thresholds",
                details={
                    "job_id": job_id,
                    "existing": stored_identity,
                    "submitted": identity,
                },
                status_code=409,
            )
        return load_report(job_id)

    wav = load_wav(audio_bytes, sha256=audio_sha)
    lexicon = load_lexicon()
    target = expand_target(target_text, lexicon)
    analysis = analyze_frames(
        wav.samples,
        wav.sample_rate,
        frame_length_ms=SETTINGS.frame_length_ms,
        frame_hop_ms=SETTINGS.frame_hop_ms,
    )
    vad = detect_voice_activity(analysis)
    active = np.asarray(vad["active_frame_indices"], dtype=np.int64)

    if not vad["speech_detected"] or active.size == 0:
        alignment, diagnosis = _no_speech_alignment_and_diagnosis(
            target, analysis, vad, lexicon
        )
    else:
        alignment = align_best_variant(
            analysis,
            active,
            target,
            lexicon,
            SETTINGS.alignment,
        )
        diagnosis = build_diagnosis(
            analysis, vad, target, alignment, lexicon, thresholds
        )
        phone_boundaries = alignment["phones"]
        boundary_check = _boundary_validation(
            phone_boundaries, vad, len(wav.samples)
        )
        alignment["boundaries_monotonic"] = bool(boundary_check["valid"])
        alignment["boundary_validation"] = boundary_check
        alignment["active_frame_count"] = int(active.size)
        speech_start = int(analysis.frame_start_samples[active[0]])
        speech_end = int(analysis.frame_end_samples[active[-1]])
        aligned_duration = sum(
            int(phone["end_sample"]) - int(phone["start_sample"])
            for phone in phone_boundaries
            if phone["status"] == "matched"
        )
        insertion_duration = sum(
            int(item["end_sample"]) - int(item["start_sample"])
            for item in alignment["insertions"]
        )
        alignment["coverage_ratio"] = round(
            min(
                1.0,
                (aligned_duration + insertion_duration)
                / max(speech_end - speech_start, 1),
            ),
            6,
        )
        alignment["frame_grid"] = {
            "frame_length_samples": analysis.frame_length,
            "frame_hop_samples": analysis.frame_hop,
            "frame_length_ms": round(analysis.frame_length_ms, 3),
            "frame_hop_ms": round(analysis.frame_hop_ms, 3),
            "total_frames": analysis.n_frames,
            "active_frame_count": int(active.size),
            "speech_start_sample": speech_start,
            "speech_end_sample": speech_end,
        }
        alignment["boundary_contract"] = (
            "start/end are sample offsets into the submitted mono WAV; "
            "all target boundaries are non-decreasing and inside VAD speech"
        )

    compact_phones = []
    for phone in alignment.get("phones", []):
        compact_phones.append(
            {
                "index": phone.get("index"),
                "phoneme": phone.get("phoneme"),
                "target_phoneme": phone.get("phoneme"),
                "word_index": phone.get("word_index"),
                "word": phone.get("word"),
                "variant_id": phone.get("variant_id"),
                "status": phone.get("status"),
                "start_frame": phone.get("start_frame"),
                "end_frame": phone.get("end_frame"),
                "start_sample": phone.get("start_sample"),
                "end_sample": phone.get("end_sample"),
                "duration_ms": phone.get("duration_ms"),
                "alignment_confidence": phone.get("alignment_confidence"),
                "emission_distance": phone.get("emission_distance"),
            }
        )
    alignment["phonemes"] = compact_phones
    for key in (
        "active_frame_indices",
        "total_cost",
        "mean_target_emission_distance",
    ):
        alignment.pop(key, None)

    target_payload = {
        "text": target.text,
        "words": target.words,
        "sentences": target.sentences,
        "chosen_variant_ids": alignment.get("chosen_variant_ids", []),
        "phoneme_sequence": [
            {
                "index": phone["index"],
                "phoneme": phone["phoneme"],
                "word_index": phone["word_index"],
                "word": phone["word"],
                "sentence_index": phone["sentence_index"],
                "variant_id": phone["variant_id"],
                "expected_duration_ms": lexicon.phonemes[
                    phone["phoneme"]
                ].expected_duration_ms,
            }
            for phone in alignment.get("target_phonemes", [])
        ],
        "target_phoneme_count": len(alignment.get("target_phonemes", [])),
    }

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "job_id": job_id,
        "assignment_id": assignment_id,
        "status": (
            "completed"
            if diagnosis["overall"].get("score") is not None
            else "no_speech"
        ),
        "diagnosis_status": vad["input_classification"],
        "created_at": utc_timestamp(),
        "input": {
            "filename": input_filename,
            "input_source": input_source,
            "audio_sha256": audio_sha,
            "sample_rate": wav.sample_rate,
            "channels": wav.channels,
            "sample_width_bytes": wav.sample_width,
            "sample_count": int(len(wav.samples)),
            "duration_ms": round(wav.duration_seconds * 1000.0, 3),
            "target_text": target_text,
        },
        "thresholds": thresholds.normalized(),
        "threshold_policy": (
            "diagnosis thresholds only filter/classify error labels; "
            "alignment boundaries are computed from fixed AlignmentConfig values"
        ),
        "audio_analysis": {
            "waveform": {
                "peak_abs": round(float(np.max(np.abs(wav.samples))), 8),
                "rms": round(float(np.sqrt(np.mean(wav.samples**2))), 8),
                "dc_offset": round(float(np.mean(wav.samples)), 8),
            },
            "vad": vad,
            "frame_grid": {
                "frame_length_samples": analysis.frame_length,
                "frame_hop_samples": analysis.frame_hop,
                "frame_length_ms": round(analysis.frame_length_ms, 3),
                "frame_hop_ms": round(analysis.frame_hop_ms, 3),
                "n_frames": analysis.n_frames,
            },
        },
        "lexicon": {
            "version": lexicon.version,
            "phoneme_count": len(lexicon.phonemes),
            "entry_count": len(lexicon.entries),
            "reference_vector_dimension": int(
                next(iter(lexicon.phonemes.values())).reference.size
            ),
        },
        "target": target_payload,
        "alignment": alignment,
        "phoneme_ledger": diagnosis["phoneme_ledger"],
        "errors": diagnosis["errors"],
        "rejected_insertion_candidates": diagnosis[
            "rejected_insertion_candidates"
        ],
        "words": diagnosis["words"],
        "sentences": diagnosis["sentences"],
        "overall": diagnosis["overall"],
        "scoring": diagnosis["scoring"],
        "improvement_advice": diagnosis["improvement_advice"],
        "high_frequency_issues": diagnosis["high_frequency_issues"],
        "error_count": diagnosis["error_count"],
        "error_counts": diagnosis["error_counts"],
        "artifacts": dict(REPORT_ARTIFACTS),
        "reproducibility": {
            "lexicon_sha256": sha256_bytes(
                json.dumps(
                    {
                        "phonemes": {
                            name: {
                                "reference": [
                                    round(float(x), 9) for x in ref.reference
                                ],
                                "duration_ms": ref.expected_duration_ms,
                            }
                            for name, ref in sorted(lexicon.phonemes.items())
                        },
                        "entries": {
                            word: [
                                variant.phonemes for variant in variants
                            ]
                            for word, variants in sorted(lexicon.entries.items())
                        },
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ),
            "alignment_config": alignment_config_dict(SETTINGS.alignment),
            "threshold_policy": "diagnosis-only",
        },
    }
    fingerprint_source = {
        key: value
        for key, value in report.items()
        if key not in {"job_id", "created_at", "artifacts", "reproducibility"}
    }
    fingerprint_source["input"] = {
        key: value
        for key, value in report["input"].items()
        if key not in {"filename", "input_source"}
    }
    report["diagnosis_fingerprint"] = canonical_hash(fingerprint_source)
    report["integrity"] = {
        "report_sha256": canonical_hash(report),
        "hash_scope": "entire report object excluding this integrity field",
    }

    metadata = {
        "job_id": job_id,
        "assignment_id": assignment_id,
        "created_at": report["created_at"],
        "audio_sha256": audio_sha,
        "target_text": target_text,
        "thresholds": thresholds.normalized(),
        "input_filename": input_filename,
        "input_source": input_source,
        "diagnosis_fingerprint": report["diagnosis_fingerprint"],
        "artifacts": dict(REPORT_ARTIFACTS),
    }
    persist_job(
        job_id=job_id,
        audio_bytes=audio_bytes,
        metadata=metadata,
        report=report,
        samples=wav.samples,
        sample_rate=wav.sample_rate,
    )
    stored_report = load_report(job_id)
    stored_report["integrity"]["report_sha256"] = canonical_hash(
        {
            key: value
            for key, value in stored_report.items()
            if key != "integrity"
        }
    )
    atomic_write_json(job_directory(job_id) / "report.json", stored_report)
    return stored_report


def load_submission_assignment(assignment_id: str | None) -> dict[str, Any]:
    if not assignment_id:
        assignment_id = "lesson_001"
    return load_assignment(assignment_id)


def resolve_audio_path(path_value: str) -> Path:
    from .config import DATA_DIR, ROOT_DIR

    candidate = Path(path_value)
    if candidate.is_absolute():
        return candidate
    if (ROOT_DIR / candidate).exists():
        return ROOT_DIR / candidate
    return DATA_DIR / candidate

