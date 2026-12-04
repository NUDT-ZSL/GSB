"""Whole-batch input validation (requirement 7).

Any structural problem (missing candidate reference segment, annotation/
recording count mismatch, unknown channel, unreadable audio, dictionary
boundary inconsistency) causes the ENTIRE batch to be rejected with a list of
locatable issues naming the recording and/or candidate.  The pipeline never
turns a missing reference into a zero similarity and never substitutes a
default channel for an unknown one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from .dictionary import expand_text
from .wavio import WavError, read_wav


@dataclass
class ValidationIssue:
    code: str
    message: str
    recording_id: str | None = None
    candidate_id: str | None = None
    path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BatchValidationError(RuntimeError):
    def __init__(self, issues: list[ValidationIssue]):
        self.issues = issues
        super().__init__("Batch validation failed with %d issue(s): %s" % (
            len(issues), "; ".join(i.message for i in issues[:5])))

    def to_dict(self) -> dict[str, Any]:
        return {"status": "rejected", "issues": [i.to_dict() for i in self.issues]}


REQUIRED_MANIFEST_KEYS = (
    "batch_id", "sample_rate", "frame_length_samples", "frame_shift_samples",
    "channels", "speakers", "thresholds", "recordings",
)


def validate_batch(batch_dir: str | Path) -> dict[str, Any]:
    batch_dir = Path(batch_dir)
    issues: list[ValidationIssue] = []
    manifest_path = batch_dir / "batch_manifest.json"
    if not manifest_path.exists():
        raise BatchValidationError([ValidationIssue(
            code="MANIFEST_MISSING",
            message=f"batch manifest not found: {manifest_path}", path=str(manifest_path))])
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BatchValidationError([ValidationIssue(
            code="MANIFEST_INVALID_JSON",
            message=f"cannot parse {manifest_path}: {exc}", path=str(manifest_path))]) from exc

    for key in REQUIRED_MANIFEST_KEYS:
        if key not in manifest:
            issues.append(ValidationIssue(
                code="MANIFEST_KEY_MISSING", message=f"manifest lacks required key {key!r}",
                path=str(manifest_path)))
    if issues:
        raise BatchValidationError(issues)

    sr = int(manifest["sample_rate"])
    frame_length = int(manifest["frame_length_samples"])
    frame_shift = int(manifest["frame_shift_samples"])
    if sr <= 0 or frame_length <= 0 or frame_shift <= 0 or frame_shift > frame_length:
        issues.append(ValidationIssue(
            code="FRAME_PARAMS_INVALID",
            message=f"invalid frame parameters: sr={sr}, frame_length={frame_length}, "
                    f"frame_shift={frame_shift}"))

    channels = manifest["channels"]
    if not isinstance(channels, list) or not channels:
        issues.append(ValidationIssue(code="CHANNEL_LIST_INVALID",
                                      message="manifest 'channels' must be a non-empty list"))
        declared_channels: dict[str, dict] = {}
    else:
        declared_channels = {str(c["id"]): c for c in channels if "id" in c}

    speakers = manifest["speakers"]
    speaker_ids = {str(s["id"]) for s in speakers} if isinstance(speakers, list) else set()
    if not speaker_ids:
        issues.append(ValidationIssue(code="SPEAKER_LIST_INVALID",
                                      message="manifest 'speakers' must be a non-empty list"))

    thresholds = manifest.get("thresholds", {})
    accept_cos = float(thresholds.get("accept_cos", 1.0))
    review_cos = float(thresholds.get("review_cos", 0.0))
    if not (0.0 <= review_cos < accept_cos <= 1.0):
        issues.append(ValidationIssue(
            code="THRESHOLD_INVALID",
            message=f"thresholds must satisfy 0 <= review_cos({review_cos}) < "
                    f"accept_cos({accept_cos}) <= 1"))

    recordings = manifest["recordings"]
    if not isinstance(recordings, list) or not recordings:
        issues.append(ValidationIssue(code="RECORDING_LIST_INVALID",
                                      message="manifest 'recordings' must be a non-empty list"))
        raise BatchValidationError(issues)

    rec_ids = [str(r.get("id")) for r in recordings]
    seen: set[str] = set()
    for rid in rec_ids:
        if rid in seen:
            issues.append(ValidationIssue(code="RECORDING_ID_DUPLICATE",
                                          message=f"duplicate recording id {rid!r}",
                                          recording_id=rid))
        seen.add(rid)

    audio_dir = batch_dir / "audio"
    annot_dir = batch_dir / "annotations"
    wav_files = sorted(p.name for p in audio_dir.glob("*.wav")) if audio_dir.exists() else []
    json_files = sorted(p.name for p in annot_dir.glob("*.json")) if annot_dir.exists() else []
    if len(wav_files) != len(recordings):
        issues.append(ValidationIssue(
            code="AUDIO_COUNT_MISMATCH",
            message=f"audio file count {len(wav_files)} in {audio_dir} does not match "
                    f"recording count {len(recordings)} in manifest",
            path=str(audio_dir)))
    if len(json_files) != len(recordings):
        issues.append(ValidationIssue(
            code="ANNOTATION_COUNT_MISMATCH",
            message=f"phoneme annotation file count {len(json_files)} in {annot_dir} does "
                    f"not match recording count {len(recordings)} in manifest",
            path=str(annot_dir)))

    reference_by_speaker: dict[str, list[str]] = {sid: [] for sid in speaker_ids}

    for rec in recordings:
        rid = str(rec.get("id", "<missing-id>"))
        audio_rel = rec.get("audio_file")
        annot_rel = rec.get("annotation_file")
        channel = rec.get("channel")
        speaker = rec.get("speaker_id")
        role = rec.get("role")

        if channel not in declared_channels:
            issues.append(ValidationIssue(
                code="UNKNOWN_CHANNEL",
                message=f"recording {rid} declares channel {channel!r} which is not in the "
                        f"declared channel list {sorted(declared_channels)}; refusing to "
                        f"substitute a default channel",
                recording_id=rid))
        if speaker not in speaker_ids:
            issues.append(ValidationIssue(
                code="UNKNOWN_SPEAKER",
                message=f"recording {rid} references unknown candidate speaker {speaker!r}; "
                        f"declared candidates: {sorted(speaker_ids)}",
                recording_id=rid, candidate_id=str(speaker)))
        if role == "reference" and speaker in reference_by_speaker:
            reference_by_speaker[speaker].append(rid)

        audio_path = batch_dir / str(audio_rel) if audio_rel else None
        if audio_path is None or not audio_path.exists():
            issues.append(ValidationIssue(
                code="AUDIO_MISSING",
                message=f"recording {rid}: audio file {audio_rel!r} does not exist",
                recording_id=rid, path=str(audio_path)))
        else:
            try:
                file_sr, _samples, embedded = read_wav(audio_path)
                if file_sr != sr:
                    issues.append(ValidationIssue(
                        code="SAMPLE_RATE_MISMATCH",
                        message=f"recording {rid}: WAV sample rate {file_sr} != declared {sr}",
                        recording_id=rid, path=str(audio_path)))
                if embedded and embedded.get("speaker_id") and embedded.get("speaker_id") != speaker:
                    issues.append(ValidationIssue(
                        code="EMBEDDED_METADATA_MISMATCH",
                        message=f"recording {rid}: embedded speaker label "
                                f"{embedded.get('speaker_id')!r} != manifest {speaker!r}",
                        recording_id=rid, path=str(audio_path)))
                if embedded and embedded.get("channel") and embedded.get("channel") != channel:
                    issues.append(ValidationIssue(
                        code="EMBEDDED_METADATA_MISMATCH",
                        message=f"recording {rid}: embedded channel {embedded.get('channel')!r} "
                                f"!= manifest {channel!r}",
                        recording_id=rid, path=str(audio_path)))
            except WavError as exc:
                issues.append(ValidationIssue(
                    code="AUDIO_UNREADABLE",
                    message=f"recording {rid}: {exc}", recording_id=rid,
                    path=str(audio_path)))

        annot_path = batch_dir / str(annot_rel) if annot_rel else None
        annotation: dict[str, Any] | None = None
        if annot_path is None or not annot_path.exists():
            issues.append(ValidationIssue(
                code="ANNOTATION_MISSING",
                message=f"recording {rid}: phoneme annotation {annot_rel!r} does not exist",
                recording_id=rid, path=str(annot_path)))
        else:
            try:
                annotation = json.loads(annot_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                issues.append(ValidationIssue(
                    code="ANNOTATION_INVALID_JSON",
                    message=f"recording {rid}: annotation JSON invalid: {exc}",
                    recording_id=rid, path=str(annot_path)))
            if annotation is not None:
                if annotation.get("recording_id") not in (rid, None):
                    issues.append(ValidationIssue(
                        code="ANNOTATION_ID_MISMATCH",
                        message=f"annotation {annot_rel} has recording_id "
                                f"{annotation.get('recording_id')!r} != {rid!r}",
                        recording_id=rid, path=str(annot_path)))
                text = rec.get("text") or annotation.get("text")
                try:
                    expected_symbols, _tokens = expand_text(str(text))
                    expected_count = len(expected_symbols)
                except KeyError as exc:
                    issues.append(ValidationIssue(
                        code="DICTIONARY_EXPANSION_FAILED",
                        message=f"recording {rid}: cannot expand text {text!r}: {exc}",
                        recording_id=rid))
                    expected_count = None
                ann_phones = annotation.get("phonemes")
                if not isinstance(ann_phones, list):
                    issues.append(ValidationIssue(
                        code="PHONE_BOUNDARY_FORMAT",
                        message=f"recording {rid}: annotation has no 'phonemes' list",
                        recording_id=rid, path=str(annot_path)))
                elif expected_count is not None and len(ann_phones) != expected_count:
                    issues.append(ValidationIssue(
                        code="PHONE_BOUNDARY_COUNT_MISMATCH",
                        message=f"recording {rid}: phoneme boundary annotations count "
                                f"{len(ann_phones)} != dictionary expansion count "
                                f"{expected_count} for text {text!r}",
                        recording_id=rid, path=str(annot_path)))
                else:
                    prev_end = -1
                    n_samples = int(annotation.get("n_samples", 1 << 62))
                    for ph in ann_phones:
                        s = int(ph.get("start_sample", -1))
                        e = int(ph.get("end_sample", -1))
                        if s < 0 or e <= s or e > n_samples or s < prev_end:
                            issues.append(ValidationIssue(
                                code="PHONE_BOUNDARY_INVALID",
                                message=f"recording {rid}: invalid boundary "
                                        f"{ph.get('symbol')} [{s},{e}] "
                                        f"(n_samples={n_samples}, prev_end={prev_end})",
                                recording_id=rid, path=str(annot_path)))
                            break
                        prev_end = e

    # Reference coverage: every declared candidate consultant must have at
    # least one readable reference segment; missing is a batch-rejecting error.
    for sid in sorted(speaker_ids):
        refs = reference_by_speaker.get(sid, [])
        if not refs:
            issues.append(ValidationIssue(
                code="MISSING_REFERENCE_SEGMENT",
                message=f"candidate consultant {sid}: no reference recording "
                        f"(role='reference') found in the batch; identity verification "
                        f"for this candidate is refused (missing reference must not be "
                        f"scored as zero similarity)",
                candidate_id=sid))

    if issues:
        raise BatchValidationError(issues)
    return manifest


def load_manifest(batch_dir: str | Path) -> dict[str, Any]:
    return json.loads((Path(batch_dir) / "batch_manifest.json").read_text(encoding="utf-8"))
