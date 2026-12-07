"""End-to-end diagnosis of one recording into an auditable record."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .alignment import AlignmentResult, align_to_segment
from .audio import samples_to_float
from .endpoint import EndpointConfig, detect_endpoints
from .features import analyze_phone, paired_template_distances
from .templates import library_hash
from .validation import (
    RecordingInputError,
    load_and_validate_recording,
)
from .workspace import Workspace, load_annotations, load_rounds


@dataclass(frozen=True)
class DiagnosisConfig:
    min_distinguishing_margin: float = 0.12
    min_distance_gap: float = 0.004
    alignment_review_threshold: float = 0.012
    endpoint_config: EndpointConfig = EndpointConfig()


def diagnose_file(
    ws: Workspace,
    wav_path: Path,
    metadata_path: Path,
    *,
    templates: dict[str, Any] | None = None,
    rounds: dict[str, Any] | None = None,
    annotations: dict[tuple[str, int], dict[str, str]] | None = None,
    config: DiagnosisConfig | None = None,
) -> dict[str, Any]:
    """Validate and diagnose one file. Validation rejection is explicit."""

    config = config or DiagnosisConfig()
    if templates is None:
        with ws.templates_path.open("r", encoding="utf-8") as handle:
            templates = json.load(handle)
    rounds = rounds or load_rounds(ws.rounds_path)
    annotations = annotations if annotations is not None else load_annotations(
        ws.annotations_path
    )
    try:
        recording, metadata = load_and_validate_recording(
            wav_path, metadata_path, templates, rounds
        )
    except RecordingInputError as exc:
        return {
            "status": "rejected",
            "wav_path": str(wav_path),
            "metadata_path": str(metadata_path),
            "errors": [issue.as_dict() for issue in exc.issues],
        }
    return diagnose_recording(
        recording.samples,
        metadata,
        metadata_path.read_bytes(),
        templates,
        annotations,
        config=config,
    )


def diagnose_recording(
    samples: np.ndarray,
    metadata: dict[str, Any],
    metadata_bytes: bytes,
    templates: dict[str, Any],
    annotations: dict[tuple[str, int], dict[str, str]],
    *,
    config: DiagnosisConfig | None = None,
) -> dict[str, Any]:
    config = config or DiagnosisConfig()
    sample_rate = int(metadata["sample_rate"])
    endpoint = detect_endpoints(
        samples, sample_rate, config=config.endpoint_config
    )
    base_record: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "ok",
        "recording_id": metadata["recording_id"],
        "luthier_id": metadata["luthier_id"],
        "round_id": metadata["round_id"],
        "position": metadata["position"],
        "position_label": metadata.get("position_label"),
        "sample_rate": sample_rate,
        "total_samples": int(samples.size),
        "cavity": dict(metadata.get("cavity", {})),
        "endpoint": endpoint.as_dict(),
        "diagnosis_basis": {
            "template_library_hash": library_hash(templates),
            "metadata_sha256": hashlib.sha256(metadata_bytes).hexdigest(),
            "min_distinguishing_margin": config.min_distinguishing_margin,
            "min_distance_gap": config.min_distance_gap,
            "alignment_review_threshold": config.alignment_review_threshold,
            "endpoint_config": asdict(config.endpoint_config),
        },
        "alignments": [],
        "phones": [],
        "summary": {},
    }
    if endpoint.status == "error":
        base_record["status"] = "endpoint_error"
        base_record["errors"] = endpoint.issues
        return base_record

    target_sequence = metadata.get("target_sequence", [])
    pair_lookup = {pair["pair_id"]: pair for pair in templates["pairs"]}
    all_alignments: list[AlignmentResult] = []
    planned_phones: list[tuple[dict[str, int], list[dict[str, Any]]]] = []
    valid_segments = endpoint.valid_segments
    n_segments = len(valid_segments)
    n_phones = len(target_sequence)
    if n_segments == 1:
        planned_phones = [(valid_segments[0], target_sequence)]
    elif n_segments == n_phones:
        planned_phones = [
            (segment, [phone])
            for segment, phone in zip(valid_segments, target_sequence, strict=True)
        ]
    elif n_segments < n_phones:
        expected = [
            _expected_phone_duration(phone, pair_lookup)
            for phone in target_sequence
        ]
        total_expected = max(sum(expected), 1e-9)
        segment_lengths = np.asarray(
            [segment["duration_samples"] for segment in valid_segments],
            dtype=np.float64,
        )
        share = segment_lengths / max(float(np.sum(segment_lengths)), 1.0)
        counts = np.maximum(1, np.rint(share * n_phones).astype(int))
        while int(np.sum(counts)) < n_phones:
            counts[int(np.argmax(share))] += 1
        while int(np.sum(counts)) > n_phones:
            candidates = np.flatnonzero(counts > 1)
            if candidates.size == 0:
                break
            excess_index = int(
                candidates[np.argmax(segment_lengths[candidates])]
            )
            counts[excess_index] -= 1
        cursor = 0
        for segment, count in zip(valid_segments, counts, strict=True):
            chunk = target_sequence[cursor : cursor + int(count)]
            cursor += int(count)
            if chunk:
                planned_phones.append((segment, chunk))
        if cursor != n_phones:
            return _recording_error(
                base_record,
                "SEGMENT_PLAN_INVALID",
                "valid_segments",
                "无法把目标音素序列分配到端点有效段",
            )
    else:
        return _recording_error(
            base_record,
            "SEGMENT_COUNT_EXCEEDS_PHONES",
            "valid_segments",
            (
                f"有效段数 {n_segments} 多于音素数 {n_phones}，"
                "无法建立唯一对应关系"
            ),
        )

    for segment, chunk in planned_phones:
        alignment = align_to_segment(
            samples,
            sample_rate,
            segment,
            chunk,
            templates,
            review_threshold=config.alignment_review_threshold,
        )
        all_alignments.append(alignment)
        base_record["alignments"].append(
            {
                "status": alignment.status,
                "segment": alignment.segment,
                "candidate_paths": alignment.candidate_paths,
                "feasible_routes": alignment.feasible_routes,
                "confidence": alignment.confidence,
                "review_threshold": alignment.review_threshold,
                "route_cost": alignment.route_cost,
                "second_route_cost": alignment.second_route_cost,
                "issues": alignment.issues,
                "phones": alignment.phones,
            }
        )
        if alignment.status != "ok":
            base_record["status"] = "alignment_error"
            base_record["errors"] = alignment.issues
            return base_record

    aligned_phones = [
        phone for alignment in all_alignments for phone in alignment.phones
    ]
    if len(aligned_phones) != n_phones:
        return _recording_error(
            base_record,
            "ALIGNED_PHONE_COUNT_MISMATCH",
            "alignments",
            f"目标音素 {n_phones} 个，对齐结果 {len(aligned_phones)} 个",
        )
    signal = samples_to_float(samples)
    minimum_margin_phone: dict[str, Any] | None = None
    judgeable_count = 0
    undecidable_count = 0
    review_count = 0
    for target, aligned in zip(target_sequence, aligned_phones, strict=True):
        pair = pair_lookup.get(str(target.get("pair_id")))
        if pair is None:
            return _recording_error(
                base_record,
                "UNKNOWN_PAIR_ID",
                "target_sequence.pair_id",
                f"目标音素对不存在: {target.get('pair_id')!r}",
            )
        start = int(aligned["start_sample"])
        end = int(aligned["end_sample"])
        if start < 0 or end > samples.size or end <= start:
            return _recording_error(
                base_record,
                "FEATURE_SEGMENT_OUT_OF_BOUNDS",
                f"phones[{aligned['phone_index']}]",
                f"音素片段 [{start}, {end}) 越界或为空",
            )
        features = analyze_phone(samples[start:end], sample_rate)
        distances = paired_template_distances(features, pair)
        absolute_margin = float(distances["absolute_margin"])
        distance_gap = float(distances["distance_gap"])
        rationale: list[str] = []
        if absolute_margin < config.min_distinguishing_margin:
            rationale.append("MARGIN_BELOW_REJECT_THRESHOLD")
        if distance_gap < config.min_distance_gap:
            rationale.append("SIDE_DISTANCES_TOO_CLOSE")
        if aligned.get("needs_review"):
            rationale.append("ALIGNMENT_LOW_CONFIDENCE")
        if absolute_margin >= config.min_distinguishing_margin and distance_gap >= config.min_distance_gap:
            judgeable = True
            judgeable_count += 1
            detected_side = "A" if distances["signed_margin"] >= 0 else "B"
            detected_side_obj = pair["side_a" if detected_side == "A" else "side_b"]
            intended_side = target.get("intended_side")
            is_confusion = (
                bool(detected_side != intended_side)
                if intended_side in ("A", "B")
                else None
            )
            decision_status = "judgeable"
            decision = {
                "status": decision_status,
                "detected_side": detected_side,
                "detected_phoneme": detected_side_obj["phoneme"],
                "detected_template_id": detected_side_obj["template_id"],
                "evaluated_pair_id": pair["pair_id"],
                "evaluated_category_id": pair["category_id"],
                "evaluated_category": pair["category"],
                "confusion_category_id": (
                    pair["category_id"] if is_confusion else None
                ),
                "confusion_category": pair["category"] if is_confusion else None,
                "is_confusion": is_confusion,
                "intended_side": intended_side,
                "minimum_distinguishing_margin": round(absolute_margin, 8),
                "signed_margin": round(float(distances["signed_margin"]), 8),
                "distance_gap": round(distance_gap, 8),
                "largest_deviating_feature": distances[
                    "largest_deviating_feature"
                ],
                "reasons": rationale
                if rationale
                else ["MARGIN_AND_DISTANCE_GAP_ACCEPTED"],
            }
        else:
            judgeable = False
            undecidable_count += 1
            decision = {
                "status": "undecidable",
                "detected_side": None,
                "detected_phoneme": None,
                "detected_template_id": None,
                "evaluated_pair_id": pair["pair_id"],
                "evaluated_category_id": pair["category_id"],
                "evaluated_category": pair["category"],
                "confusion_category_id": None,
                "confusion_category": None,
                "is_confusion": None,
                "intended_side": target.get("intended_side"),
                "minimum_distinguishing_margin": round(absolute_margin, 8),
                "signed_margin": round(float(distances["signed_margin"]), 8),
                "distance_gap": round(distance_gap, 8),
                "largest_deviating_feature": distances[
                    "largest_deviating_feature"
                ],
                "reasons": rationale
                or ["NO_ACCEPTANCE_CRITERION_MATCHED"],
            }
        annotation = annotations.get(
            (str(metadata["recording_id"]), int(aligned["phone_index"]))
        )
        if annotation is None:
            annotation_status = {
                "status": "uncalibrated",
                "manual_side": None,
                "manual_confusion": None,
                "manual_confidence": None,
                "annotation_id": None,
            }
        else:
            manual_side = annotation.get("manual_side") or None
            manual_confusion_text = annotation.get("manual_confusion") or ""
            annotation_status = {
                "status": "calibrated",
                "manual_side": manual_side,
                "manual_confusion": (
                    {"是": True, "否": False}.get(manual_confusion_text)
                    if manual_confusion_text
                    else None
                ),
                "manual_confidence": _optional_float(
                    annotation.get("confidence")
                ),
                "annotation_id": annotation.get("annotation_id"),
            }
        phone_record = {
            "phone_index": int(aligned["phone_index"]),
            "target_phoneme": target.get("phoneme"),
            "pair_id": pair["pair_id"],
            "category_id": pair["category_id"],
            "category": pair["category"],
            "alignment": aligned,
            "features": {
                "duration_s": round(float(features.duration_s), 8),
                "frame_count": int(features.frame_count),
                "formant_frame_ratio": round(
                    float(features.formant_frame_ratio), 6
                ),
                "median_formants_hz": [
                    round(float(value), 5)
                    for value in features.median_formants_hz
                ],
                "octave_bands_db": [
                    round(float(value), 6) for value in features.bands_db
                ],
            },
            "template_comparison": distances,
            "decision": decision,
            "annotation": annotation_status,
            "truth_audit": _truth_audit(metadata, int(aligned["phone_index"])),
        }
        base_record["phones"].append(phone_record)
        if aligned.get("needs_review"):
            review_count += 1
        if minimum_margin_phone is None or absolute_margin < float(
            minimum_margin_phone["decision"]["minimum_distinguishing_margin"]
        ):
            minimum_margin_phone = phone_record

    base_record["summary"] = {
        "phone_count": n_phones,
        "judgeable_count": judgeable_count,
        "undecidable_count": undecidable_count,
        "alignment_review_count": review_count,
        "minimum_distinguishing_margin": (
            minimum_margin_phone["decision"]["minimum_distinguishing_margin"]
            if minimum_margin_phone
            else None
        ),
        "minimum_margin_phone_index": (
            minimum_margin_phone["phone_index"] if minimum_margin_phone else None
        ),
        "largest_deviating_feature": (
            minimum_margin_phone["decision"]["largest_deviating_feature"]
            if minimum_margin_phone
            else None
        ),
    }
    return base_record


def _truth_audit(metadata: dict[str, Any], phone_index: int) -> dict[str, Any]:
    for phone in metadata.get("phones", []):
        if int(phone.get("phone_index", -1)) == phone_index:
            return {
                "true_side": phone.get("true_side"),
                "true_side_label": phone.get("true_side_label"),
                "true_confusion": phone.get("true_confusion"),
                "true_confusion_category": phone.get("true_confusion_category"),
                "template_id": phone.get("template_id"),
                "true_start_sample": phone.get("true_start_sample"),
                "true_end_sample": phone.get("true_end_sample"),
            }
    return {}


def _expected_phone_duration(
    phone: dict[str, Any], pair_lookup: dict[str, dict[str, Any]]
) -> float:
    pair = pair_lookup.get(str(phone.get("pair_id")))
    if pair:
        return 0.5 * (
            float(pair["side_a"]["expected_duration_s"])
            + float(pair["side_b"]["expected_duration_s"])
        )
    return float(phone.get("duration_sec", 0.18))


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _recording_error(
    base_record: dict[str, Any], code: str, field: str, message: str
) -> dict[str, Any]:
    base_record["status"] = "diagnosis_error"
    base_record["errors"] = [
        {
            "code": code,
            "field": field,
            "location": (
                f"{base_record['recording_id']}:{field}"
            ),
            "message": message,
        }
    ]
    return base_record

