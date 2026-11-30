from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import uuid
from typing import Any, Sequence

import numpy as np

from .audio import load_segment_audio
from .config import FeatureConfig, VerificationConfig
from .db import Database, utc_now
from .errors import AppError
from .features import SegmentCepstra, extract_raw_mfcc, normalize_and_embed
from .scoring import (
    CalibrationResult,
    ProbeEvidence,
    RegistrationItem,
    apply_decisions,
    calibrate_threshold,
    fuse_evidence,
    key_evidence,
    score_probe,
)
from .schemas import (
    CalibrationInput,
    RegistrationRequest,
    SegmentInput,
    VerificationRequest,
)
from .vad import voice_activity_detection


@dataclass
class SideOutcome:
    records: list[dict[str, Any]] = field(default_factory=list)
    reused_keys: set[tuple[str, str]] = field(default_factory=set)
    computed_keys: set[tuple[str, str]] = field(default_factory=set)

    @property
    def valid_records(self) -> list[dict[str, Any]]:
        return [record for record in self.records if record.get("embedding") is not None]


class VerificationService:
    def __init__(
        self,
        database: Database,
        feature_config: FeatureConfig | None = None,
        verification_config: VerificationConfig | None = None,
    ) -> None:
        self.db = database
        self.feature_config = feature_config or FeatureConfig()
        self.verification_config = verification_config or VerificationConfig()
        self.db.initialize()

    def register(self, request: RegistrationRequest) -> dict[str, Any]:
        speaker_id = request.speaker_id.strip()
        if not speaker_id:
            raise AppError("INVALID_REQUEST", "speaker_id 不能为空")
        _validate_unique_segments(request.segments)
        self.db.upsert_speaker(speaker_id)

        outcome = self._process_side(
            request.segments,
            speaker_id=speaker_id,
            task_id=None,
            role="registration",
        )
        for record in outcome.records:
            self.db.upsert_registration(speaker_id, record)

        valid = outcome.valid_records
        insufficient = [record for record in outcome.records if record["quality"] == "insufficient"]
        return {
            "speaker_id": speaker_id,
            "status": "ok",
            "segment_count": len(outcome.records),
            "valid_segment_count": len(valid),
            "insufficient_segment_count": len(insufficient),
            "effective_voice_seconds": round(
                sum(record["effective_voice_seconds"] for record in valid), 4
            ),
            "embedding_dim": self.feature_config.embedding_dim,
            "feature_version": self.feature_config.feature_version,
            "reused_embedding_count": len(outcome.reused_keys),
            "computed_embedding_count": len(outcome.computed_keys),
            "segments": [_record_summary(record) for record in outcome.records],
            "warning": (
                "所有注册片段有效语音均不足 2 秒，当前说话人尚不可用于声纹比对。"
                if not valid
                else None
            ),
        }

    def verify(self, request: VerificationRequest) -> tuple[dict[str, Any], dict[str, Any]]:
        speaker_id = request.speaker_id.strip()
        if not speaker_id:
            raise AppError("INVALID_REQUEST", "speaker_id 不能为空")
        _validate_unique_segments(request.segments)
        registrations = self.db.list_registrations(speaker_id)
        if not registrations:
            raise AppError(
                "NO_REGISTRATION",
                f"说话人 {speaker_id} 尚未提交注册语音",
                status_code=409,
            )
        registration_items = self._registration_items(registrations)
        if not registration_items:
            raise AppError(
                "INSUFFICIENT_VOICE",
                "注册语音中没有有效语音不少于 2 秒的片段，无法执行比对",
                status_code=422,
                details={"speaker_id": speaker_id},
            )

        if request.task_id:
            requested_task = self.db.get_task(request.task_id)
            if requested_task is None:
                raise AppError(
                    "TASK_NOT_FOUND",
                    f"任务不存在: {request.task_id}",
                    status_code=404,
                )
            if requested_task["speaker_id"] != speaker_id:
                raise AppError(
                    "INVALID_REQUEST",
                    "task_id 对应的说话人与 speaker_id 不一致",
                    status_code=422,
                )
            recording_id = requested_task["recording_id"]
            if (
                request.recording_id is not None
                and request.recording_id.strip() != recording_id
            ):
                raise AppError(
                    "INVALID_REQUEST",
                    "recording_id 与 task_id 对应录音不一致",
                    status_code=422,
                )
            task = requested_task
        else:
            recording_id = (
                request.recording_id or _derive_recording_id(request.segments)
            ).strip()
            if not recording_id:
                raise AppError("INVALID_REQUEST", "recording_id 不能为空")
            task = self.db.find_task(speaker_id, recording_id)
        is_new_task = task is None
        if task is None:
            task_id = str(uuid.uuid4())
            target_far, calibration_payload = self._initial_configuration(request)
            task = self.db.create_task(
                task_id=task_id,
                speaker_id=speaker_id,
                recording_id=recording_id,
                target_far=target_far,
                calibration=calibration_payload,
            )
        else:
            task_id = task["task_id"]
            target_far, calibration_payload = self._updated_configuration(task, request)
            self.db.update_task_configuration(
                task_id,
                target_far=target_far,
                calibration=calibration_payload,
            )
            task = self.db.get_task(task_id)
            assert task is not None

        probe_outcome = self._process_side(
            request.segments,
            speaker_id=speaker_id,
            task_id=task_id,
            role="probe",
        )
        for record in probe_outcome.records:
            self.db.upsert_task_probe(task_id, record)

        probes = self.db.list_task_probes(task_id)
        valid_probes = [
            probe
            for probe in probes
            if _probe_has_embedding(
                probe,
                self.feature_config.embedding_dim,
                self.feature_config.feature_version,
            )
        ]
        if not valid_probes:
            if is_new_task:
                self.db.delete_task(task_id)
            raise AppError(
                "INSUFFICIENT_VOICE",
                "待验证录音没有有效语音不少于 2 秒的片段，无法形成比对结论",
                status_code=422,
                details={
                    "task_id": task_id,
                    "segments": [_record_summary_from_probe(probe) for probe in probes],
                },
            )

        registration_revision = _registration_revision(registration_items)
        calibration = self._calibration_result(
            target_far, calibration_payload
        )

        evidence_by_key: dict[tuple[str, str], ProbeEvidence] = {}
        score_cache_hits = 0
        for probe in valid_probes:
            key = (probe["segment_id"], probe["channel"])
            cached = self.db.get_score_cache(
                task_id,
                probe["segment_id"],
                probe["channel"],
                registration_revision,
                self.feature_config.feature_version,
            )
            if cached is not None:
                evidence = _evidence_from_dict(cached)
                score_cache_hits += 1
            else:
                evidence = score_probe(
                    RegistrationItem(
                        segment_id=probe["segment_id"],
                        channel=probe["channel"],
                        embedding=np.asarray(probe["embedding"], dtype=np.float64),
                        effective_seconds=float(probe["effective_voice_seconds"]),
                    ),
                    registration_items,
                    self.verification_config,
                )
                self.db.save_score_cache(
                    task_id,
                    probe["segment_id"],
                    probe["channel"],
                    registration_revision,
                    self.feature_config.feature_version,
                    _evidence_to_dict(evidence),
                )
            evidence_by_key[key] = evidence

        evidence_list = list(evidence_by_key.values())
        self._adjust_single_enrollment_calibration(
            calibration, calibration_payload, evidence_list
        )
        apply_decisions(evidence_list, calibration)
        fusion = fuse_evidence(evidence_list, calibration)
        critical = key_evidence(
            evidence_list,
            fusion.decision,
            self.verification_config.max_evidence_items,
        )

        latest = self.db.latest_decision(task_id)
        next_version = 1 if latest is None else int(latest["version"]) + 1
        report = self._build_report(
            task=task,
            registration_records=registrations,
            probes=probes,
            evidence_by_key=evidence_by_key,
            calibration=calibration,
            fusion=fusion,
            critical=critical,
            version=next_version,
            registration_revision=registration_revision,
            probe_outcome=probe_outcome,
            score_cache_hits=score_cache_hits,
        )
        fingerprint = _report_fingerprint(report)

        decision_created = False
        if latest is not None and latest["fingerprint"] == fingerprint:
            self.db.update_task_state(
                task_id,
                threshold=calibration.threshold,
                overall_score=fusion.score,
                overall_decision=fusion.decision,
                overall_confidence=fusion.confidence,
                fingerprint=fingerprint,
                registration_revision=registration_revision,
            )
            saved = self.db.latest_decision(task_id)
            assert saved is not None
            report = saved["report"]
            report["reused_decision"] = True
            report["version"] = int(saved["version"])
        else:
            self.db.append_decision(
                task_id=task_id,
                version=next_version,
                fingerprint=fingerprint,
                threshold=calibration.threshold,
                target_far=target_far,
                overall_score=fusion.score,
                overall_decision=fusion.decision,
                overall_confidence=fusion.confidence,
                report=report,
            )
            self.db.set_registration_revision(task_id, registration_revision)
            decision_created = True
            report["reused_decision"] = False

        report["decision_history"] = self.db.list_decision_summaries(task_id)
        report["score_cache"] = {
            "hits": score_cache_hits,
            "computed": len(valid_probes) - score_cache_hits,
        }
        response = {
            "task_id": task_id,
            "speaker_id": speaker_id,
            "recording_id": recording_id,
            "new_task": is_new_task,
            "version_created": decision_created,
            "report_url": f"/api/v1/tasks/{task_id}/report",
            "reused_embedding_count": len(probe_outcome.reused_keys),
            "computed_embedding_count": len(probe_outcome.computed_keys),
            "report": report,
        }
        return response, report

    def get_report(self, task_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise AppError("TASK_NOT_FOUND", f"任务不存在: {task_id}", status_code=404)
        latest = self.db.latest_decision(task_id)
        if latest is None:
            raise AppError(
                "TASK_NOT_FOUND",
                f"任务 {task_id} 尚未形成有效裁决报告",
                status_code=404,
            )
        report = latest["report"]
        report["version"] = int(latest["version"])
        report["decision_history"] = self.db.list_decision_summaries(task_id)
        return report

    def get_version(self, task_id: str, version: int) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise AppError("TASK_NOT_FOUND", f"任务不存在: {task_id}", status_code=404)
        decision = self.db.decision_by_version(task_id, version)
        if decision is None:
            raise AppError(
                "VERSION_NOT_FOUND",
                f"任务 {task_id} 不存在版本 {version}",
                status_code=404,
            )
        report = decision["report"]
        report["version"] = version
        report["decision_history"] = [
            summary
            for summary in self.db.list_decision_summaries(task_id)
            if int(summary["version"]) <= version
        ]
        return report

    def _process_side(
        self,
        segments: Sequence[SegmentInput],
        *,
        speaker_id: str | None,
        task_id: str | None,
        role: str,
    ) -> SideOutcome:
        outcome = SideOutcome()
        existing_means: list[tuple[str, list[float]]] = []
        if role == "registration" and speaker_id is not None:
            existing_means = self.db.get_cepstral_means(
                speaker_id=speaker_id,
                feature_version=self.feature_config.feature_version,
            )
        elif role == "probe" and task_id is not None:
            probe_means = self.db.get_cepstral_means(
                task_id=task_id,
                feature_version=self.feature_config.feature_version,
            )
            registration_means: list[tuple[str, list[float]]] = []
            if speaker_id is not None:
                registration_means = self.db.get_cepstral_means(
                    speaker_id=speaker_id,
                    feature_version=self.feature_config.feature_version,
                )
            existing_means = registration_means + probe_means

        new_cepstra: list[SegmentCepstra] = []
        pending_results: dict[tuple[str, str], dict[str, Any]] = {}
        for segment in segments:
            metadata = self._validate_metadata(segment, role=role)
            key = (metadata["segment_id"], metadata["channel"])
            cached = self.db.get_embedding(
                metadata["segment_id"],
                metadata["channel"],
                self.feature_config.feature_version,
            )
            if cached is not None:
                record = self._record_from_embedding(metadata, cached)
                outcome.records.append(record)
                outcome.reused_keys.add(key)
                continue

            samples, wav_path, wav_base64 = segment.audio_source()
            if samples is None and not wav_path and not wav_base64:
                raise AppError(
                    "AUDIO_REQUIRED",
                    f"片段 {metadata['segment_id']} 尚无持久化嵌入，必须提供音频数据",
                    status_code=422,
                    details={"segment_id": metadata["segment_id"], "channel": metadata["channel"]},
                )
            loaded = load_segment_audio(
                samples=samples,
                wav_path=wav_path,
                wav_base64=wav_base64,
                sample_rate=metadata["sample_rate"],
                channels=metadata["channels"],
                start_time=metadata["start_time"],
                end_time=metadata["end_time"],
                target_sample_rate=self.feature_config.target_sample_rate,
            )
            if loaded is None:
                raise AppError("AUDIO_REQUIRED", "音频数据缺失")
            metadata["end_time"] = float(
                metadata["start_time"] + loaded.duration_seconds
            )

            vad = voice_activity_detection(
                loaded.samples,
                loaded.sample_rate,
                self.feature_config,
            )
            effective_seconds = float(vad.effective_seconds)
            minimum = self.feature_config.min_voice_seconds
            if effective_seconds + 1e-6 < minimum:
                reason = (
                    f"有效语音 {effective_seconds:.3f} 秒，低于最低 {minimum:.1f} 秒"
                )
                record = {
                    **metadata,
                    "quality": "insufficient",
                    "quality_reason": reason,
                    "effective_voice_seconds": effective_seconds,
                    "fallback_global_mean": False,
                    "audio_fingerprint": loaded.fingerprint,
                    "embedding": None,
                    "embedding_dim": self.feature_config.embedding_dim,
                    "feature_version": self.feature_config.feature_version,
                    "embedding_reused": False,
                }
                outcome.records.append(record)
                continue

            raw_mfcc = extract_raw_mfcc(
                loaded.samples,
                loaded.sample_rate,
                vad.active_mask,
                self.feature_config,
            )
            cepstral_mean = np.mean(raw_mfcc, axis=0)
            new_cepstra.append(
                SegmentCepstra(
                    segment_id=metadata["segment_id"],
                    channel=metadata["channel"],
                    cepstra=raw_mfcc,
                    cepstral_mean=cepstral_mean,
                )
            )
            pending_results[key] = {
                **metadata,
                "quality": "ok",
                "quality_reason": None,
                "effective_voice_seconds": effective_seconds,
                "audio_fingerprint": loaded.fingerprint,
                "embedding_dim": self.feature_config.embedding_dim,
                "feature_version": self.feature_config.feature_version,
                "embedding_reused": False,
            }

        if new_cepstra:
            embedded = normalize_and_embed(
                new_cepstra,
                existing_means=existing_means,
                config=self.feature_config,
            )
            for cepstra in new_cepstra:
                key = (cepstra.segment_id, cepstra.channel)
                result = embedded[(cepstra.segment_id, cepstra.channel)]
                record = pending_results[key]
                record.update(
                    {
                        "embedding": result.embedding.tolist(),
                        "raw_cepstral_mean": result.cepstral_mean.tolist(),
                        "fallback_global_mean": result.used_global_channel_mean,
                    }
                )
                self.db.save_embedding(record)
                outcome.records.append(record)
                outcome.computed_keys.add(key)

        for record in outcome.records:
            if record["quality"] != "ok" or record.get("embedding") is None:
                continue
            # Persistence of embedding happens here for new records; cached
            # records already exist. Side metadata is always refreshed.
            if role == "registration" and speaker_id is not None:
                self.db.upsert_registration(speaker_id, record)
            elif role == "probe" and task_id is not None:
                self.db.upsert_task_probe(task_id, record)
        # Insufficient records have no embedding but must still appear in the
        # task and quality report.
        for record in outcome.records:
            if record["quality"] == "ok":
                continue
            if role == "registration" and speaker_id is not None:
                self.db.upsert_registration(speaker_id, record)
            elif role == "probe" and task_id is not None:
                self.db.upsert_task_probe(task_id, record)
        return outcome

    def _validate_metadata(self, segment: SegmentInput, *, role: str) -> dict[str, Any]:
        segment_id = str(segment.segment_id).strip()
        if not segment_id:
            raise AppError("INVALID_REQUEST", "segment_id 不能为空")
        if segment.channel is None or not str(segment.channel).strip():
            raise AppError(
                "MISSING_CHANNEL_METADATA",
                f"片段 {segment_id} 缺少信道标识 channel",
                status_code=422,
                details={"segment_id": segment_id, "field": "channel"},
            )
        if segment.channels is None:
            raise AppError(
                "MISSING_CHANNEL_METADATA",
                f"片段 {segment_id} 缺少声道数 channels",
                status_code=422,
                details={"segment_id": segment_id, "field": "channels"},
            )
        if segment.sample_rate is None:
            raise AppError(
                "MISSING_CHANNEL_METADATA",
                f"片段 {segment_id} 缺少采样率 sample_rate",
                status_code=422,
                details={"segment_id": segment_id, "field": "sample_rate"},
            )
        channel = str(segment.channel).strip()
        try:
            channels = int(segment.channels)
            sample_rate = int(segment.sample_rate)
            start_time = float(segment.start_time)
            end_time = None if segment.end_time is None else float(segment.end_time)
        except (TypeError, ValueError) as exc:
            raise AppError(
                "MISSING_CHANNEL_METADATA",
                f"片段 {segment_id} 的信道元数据类型无效",
                status_code=422,
                details={"segment_id": segment_id},
            ) from exc
        if channels <= 0 or sample_rate <= 0:
            raise AppError(
                "MISSING_CHANNEL_METADATA",
                f"片段 {segment_id} 的声道数或采样率必须为正整数",
                status_code=422,
                details={"segment_id": segment_id},
            )
        if not math.isfinite(start_time) or start_time < 0:
            raise AppError("INVALID_AUDIO", f"片段 {segment_id} 起始时间无效")
        if end_time is not None and (
            not math.isfinite(end_time) or end_time <= start_time
        ):
            raise AppError("INVALID_AUDIO", f"片段 {segment_id} 结束时间无效")
        return {
            "segment_id": segment_id,
            "channel": channel,
            "channels": channels,
            "sample_rate": sample_rate,
            "start_time": start_time,
            "end_time": end_time,
            "role": role,
        }

    def _record_from_embedding(
        self,
        metadata: dict[str, Any],
        cached: dict[str, Any],
    ) -> dict[str, Any]:
        if int(cached["channels"]) != metadata["channels"] or int(cached["sample_rate"]) != metadata["sample_rate"]:
            raise AppError(
                "INVALID_AUDIO",
                f"片段 {metadata['segment_id']} 的声道数或采样率与持久化音频不一致",
                status_code=422,
                details={"segment_id": metadata["segment_id"]},
            )
        return {
            "segment_id": metadata["segment_id"],
            "channel": metadata["channel"],
            "channels": int(cached["channels"]),
            "sample_rate": int(cached["sample_rate"]),
            "start_time": float(cached["start_time"]),
            "end_time": float(cached["end_time"]),
            "quality": cached["quality"],
            "quality_reason": cached.get("quality_reason"),
            "effective_voice_seconds": float(cached["effective_voice_seconds"]),
            "fallback_global_mean": bool(cached["fallback_global_mean"]),
            "audio_fingerprint": cached["audio_fingerprint"],
            "embedding": cached["embedding"],
            "raw_cepstral_mean": cached["raw_cepstral_mean"],
            "embedding_dim": int(cached["embedding_dim"]),
            "feature_version": cached["feature_version"],
            "embedding_reused": True,
        }

    def _registration_items(self, records: Sequence[dict[str, Any]]) -> list[RegistrationItem]:
        result = []
        for row in records:
            embedding = row.get("embedding")
            if (
                embedding is None
                or row.get("feature_version")
                != self.feature_config.feature_version
                or not _valid_embedding(
                    embedding, self.feature_config.embedding_dim
                )
            ):
                continue
            result.append(
                RegistrationItem(
                    segment_id=row["segment_id"],
                    channel=row["channel"],
                    embedding=np.asarray(embedding, dtype=np.float64),
                    effective_seconds=float(row["effective_voice_seconds"]),
                )
            )
        return result

    def _initial_configuration(
        self, request: VerificationRequest
    ) -> tuple[float, dict[str, Any] | None]:
        target_far = request.target_far
        if target_far is None and request.calibration is not None:
            target_far = request.calibration.target_far
        if target_far is None:
            target_far = self.verification_config.default_target_far
        target_far = _validate_target_far(target_far)
        calibration = _calibration_payload(request, target_far)
        return target_far, calibration

    def _updated_configuration(
        self,
        task: dict[str, Any],
        request: VerificationRequest,
    ) -> tuple[float, dict[str, Any] | None]:
        target_far = request.target_far
        if target_far is None and request.calibration is not None:
            target_far = request.calibration.target_far
        if target_far is None:
            target_far = float(task["target_far"])
        target_far = _validate_target_far(target_far)

        if _request_has_calibration(request):
            calibration = _calibration_payload(request, target_far)
        elif task.get("calibration_json"):
            calibration = json.loads(task["calibration_json"])
            if calibration is not None:
                calibration["target_far"] = target_far
        else:
            calibration = None
        return target_far, calibration

    def _calibration_result(
        self,
        target_far: float,
        payload: dict[str, Any] | None,
    ) -> CalibrationResult:
        payload = payload or {}
        impostor_scores = _validate_calibration_scores(
            payload.get("impostor_scores"), field_name="impostor_scores"
        )
        target_scores = _validate_calibration_scores(
            payload.get("target_scores"), field_name="target_scores"
        )
        return calibrate_threshold(
            target_far,
            impostor_scores=impostor_scores,
            target_scores=target_scores,
            config=self.verification_config,
        )

    def _adjust_single_enrollment_calibration(
        self,
        calibration: CalibrationResult,
        payload: dict[str, Any] | None,
        evidence: Sequence[ProbeEvidence],
    ) -> None:
        payload = payload or {}
        supplied_impostors = _validate_calibration_scores(
            payload.get("impostor_scores"), field_name="impostor_scores"
        )
        if supplied_impostors:
            return
        if not evidence or not all(
            item.normalization_source == "single_registration_uncentered"
            for item in evidence
        ):
            return
        calibration.threshold = float(
            self.verification_config.single_registration_threshold
        )
        calibration.method = "single_registration_cosine_fallback"
        calibration.source = "builtin_single_registration"
        calibration.estimated_far = None
        calibration.score_mean = 0.0
        calibration.score_std = 1.0
        calibration.confidence_scale = 1.0

    def _build_report(
        self,
        *,
        task: dict[str, Any],
        registration_records: Sequence[dict[str, Any]],
        probes: Sequence[dict[str, Any]],
        evidence_by_key: dict[tuple[str, str], ProbeEvidence],
        calibration: CalibrationResult,
        fusion: Any,
        critical: Sequence[ProbeEvidence],
        version: int,
        registration_revision: str,
        probe_outcome: SideOutcome,
        score_cache_hits: int,
    ) -> dict[str, Any]:
        valid_registration = [
            record
            for record in registration_records
            if record.get("embedding") is not None
            and record.get("feature_version") == self.feature_config.feature_version
            and _valid_embedding(record["embedding"], self.feature_config.embedding_dim)
        ]
        insufficient_registration = [
            record
            for record in registration_records
            if record.get("embedding") is None
        ]
        valid_probes = [
            probe
            for probe in probes
            if _probe_has_embedding(
                probe,
                self.feature_config.embedding_dim,
                self.feature_config.feature_version,
            )
        ]
        total_valid_seconds = sum(
            float(probe["effective_voice_seconds"]) for probe in valid_probes
        )

        segment_reports = []
        for probe in probes:
            key = (probe["segment_id"], probe["channel"])
            evidence = evidence_by_key.get(key)
            item = {
                "segment_id": probe["segment_id"],
                "role": "probe",
                "channel": probe["channel"],
                "channels": int(probe["channels"]),
                "sample_rate": int(probe["sample_rate"]),
                "start_time": float(probe["start_time"]),
                "end_time": float(probe["end_time"]),
                "effective_voice_seconds": round(
                    float(probe["effective_voice_seconds"]), 4
                ),
                "quality": probe["quality"],
                "quality_reason": probe.get("quality_reason"),
                "used_global_channel_mean": bool(probe["fallback_global_mean"]),
                "channel_normalization_fallback": bool(probe["fallback_global_mean"]),
                "embedding_reused": key in probe_outcome.reused_keys,
                "raw_similarity": None,
                "normalized_score": None,
                "normalization": None,
                "decision": "excluded",
                "confidence": None,
                "accept_probability": None,
                "consistent_with_overall": None,
                "manual_review_required": False,
                "weight_share": 0.0,
                "pairwise_scores": [],
            }
            if evidence is not None:
                weight_share = (
                    evidence.effective_seconds / total_valid_seconds
                    if total_valid_seconds > 0
                    else 0.0
                )
                item.update(
                    {
                        "raw_similarity": round(evidence.raw_similarity, 8),
                        "normalized_score": round(evidence.normalized_score or 0.0, 8),
                        "normalization": {
                            "mean": round(evidence.normalization_mean or 0.0, 8),
                            "std": round(evidence.normalization_std or 0.0, 8),
                            "source": evidence.normalization_source,
                        },
                        "decision": evidence.decision,
                        "confidence": round(evidence.confidence or 0.0, 6),
                        "accept_probability": round(
                            evidence.accept_probability or 0.0, 6
                        ),
                        "consistent_with_overall": evidence.consistent_with_overall,
                        "manual_review_required": evidence.manual_review_required,
                        "weight_share": round(weight_share, 6),
                        "pairwise_scores": [
                            {
                                "registration_segment_id": pair.registration_segment_id,
                                "registration_channel": pair.registration_channel,
                                "channel_match": pair.channel_match,
                                "raw_similarity": round(pair.raw_similarity, 8),
                                "normalized_similarity": round(
                                    pair.normalized_similarity, 8
                                ),
                            }
                            for pair in evidence.pairwise
                        ],
                    }
                )
            segment_reports.append(item)

        manual_items = [
            {
                "segment_id": item["segment_id"],
                "channel": item["channel"],
                "decision": item["decision"],
                "overall_decision": fusion.decision,
                "normalized_score": item["normalized_score"],
                "effective_voice_seconds": item["effective_voice_seconds"],
            }
            for item in segment_reports
            if item["manual_review_required"]
        ]

        critical_reports = []
        for evidence in critical:
            weight_share = (
                evidence.effective_seconds / total_valid_seconds
                if total_valid_seconds > 0
                else 0.0
            )
            best_pair = (
                max(evidence.pairwise, key=lambda pair: pair.raw_similarity)
                if evidence.pairwise
                else None
            )
            critical_reports.append(
                {
                    "segment_id": evidence.segment_id,
                    "channel": evidence.channel,
                    "effective_voice_seconds": round(
                        evidence.effective_seconds, 4
                    ),
                    "normalized_score": round(
                        evidence.normalized_score or 0.0, 8
                    ),
                    "decision": evidence.decision,
                    "weight_share": round(weight_share, 6),
                    "contribution": round(
                        weight_share * (evidence.normalized_score or 0.0), 8
                    ),
                    "matched_registration_segment_id": (
                        best_pair.registration_segment_id
                        if best_pair is not None
                        else None
                    ),
                    "matched_registration_channel": (
                        best_pair.registration_channel
                        if best_pair is not None
                        else None
                    ),
                }
            )

        report = {
            "task_id": task["task_id"],
            "speaker_id": task["speaker_id"],
            "recording_id": task["recording_id"],
            "version": version,
            "target_far": calibration.target_far,
            "threshold": round(calibration.threshold, 8),
            "calibration": {
                "method": calibration.method,
                "source": calibration.source,
                "score_type": (
                    "raw_cosine_fallback"
                    if any(
                        item.normalization_source
                        == "single_registration_uncentered"
                        for item in evidence_by_key.values()
                    )
                    else "normalized_z_score"
                ),
                "non_target_score_count": calibration.impostor_count,
                "target_score_count": calibration.target_count,
                "estimated_far": (
                    round(calibration.estimated_far, 8)
                    if calibration.estimated_far is not None
                    else None
                ),
                "score_mean": (
                    round(calibration.score_mean, 8)
                    if calibration.score_mean is not None
                    else None
                ),
                "score_std": round(calibration.score_std or 0.0, 8),
                "warning": (
                    "未提供非目标校准分数，阈值采用标准正态左尾近似，"
                    "正式鉴定应使用目标信道校准集复算。"
                    if calibration.source == "builtin_left_tail"
                    else (
                        "当前仅有单个注册片段，无法形成队列方差；阈值采用"
                        "原始余弦回退，必须补充注册材料或显式校准集。"
                        if calibration.source == "builtin_single_registration"
                        else None
                    )
                ),
            },
            "registration": {
                "revision": registration_revision,
                "segment_count": len(registration_records),
                "valid_segment_count": len(valid_registration),
                "insufficient_segment_count": len(insufficient_registration),
                "channels": sorted(
                    {
                        record["channel"]
                        for record in valid_registration
                    }
                ),
                "total_effective_voice_seconds": round(
                    sum(
                        float(record["effective_voice_seconds"])
                        for record in valid_registration
                    ),
                    4,
                ),
            },
            "registration_segments": [
                {
                    "segment_id": record["segment_id"],
                    "channel": record["channel"],
                    "channels": int(record["channels"]),
                    "sample_rate": int(record["sample_rate"]),
                    "start_time": round(float(record["start_time"]), 4),
                    "end_time": round(float(record["end_time"]), 4),
                    "effective_voice_seconds": round(
                        float(record["effective_voice_seconds"]), 4
                    ),
                    "quality": record["quality"],
                    "quality_reason": record.get("quality_reason"),
                    "used_global_channel_mean": bool(
                        record.get("fallback_global_mean")
                    ),
                    "embedding_present": record.get("embedding") is not None,
                }
                for record in sorted(
                    registration_records,
                    key=lambda row: (row["channel"], row["segment_id"]),
                )
            ],
            "segments": segment_reports,
            "overall": {
                "decision": fusion.decision,
                "score": (
                    round(fusion.score, 8) if fusion.score is not None else None
                ),
                "threshold": round(calibration.threshold, 8),
                "confidence": (
                    round(fusion.confidence, 6)
                    if fusion.confidence is not None
                    else None
                ),
                "method": "duration_weighted_normalized_z_score",
                "weighted_margin": (
                    round(fusion.weighted_margin, 8)
                    if fusion.weighted_margin is not None
                    else None
                ),
                "valid_segment_count": len(valid_probes),
                "insufficient_segment_count": len(probes) - len(valid_probes),
                "total_effective_voice_seconds": round(total_valid_seconds, 4),
            },
            "key_evidence": critical_reports,
            "manual_review_items": manual_items,
            "text_summary": _text_summary(
                segment_reports,
                fusion,
                calibration,
                manual_items,
                critical_reports,
            ),
            "created_at": task["created_at"],
            "updated_at": utc_now(),
            "decision_history": [],
        }
        return report


def _validate_unique_segments(segments: Sequence[SegmentInput]) -> None:
    seen: set[tuple[str, str | None]] = set()
    for segment in segments:
        key = (
            str(segment.segment_id).strip(),
            str(segment.channel).strip() if segment.channel is not None else None,
        )
        if key in seen:
            raise AppError(
                "INVALID_REQUEST",
                f"同一请求中片段 ID 与信道重复: {key[0]} / {key[1]}",
                status_code=422,
                details={"segment_id": key[0], "channel": key[1]},
            )
        seen.add(key)


def _derive_recording_id(segments: Sequence[SegmentInput]) -> str:
    canonical = "|".join(
        f"{segment.segment_id}:{segment.channel}:{segment.start_time}:{segment.end_time}"
        for segment in sorted(
            segments,
            key=lambda item: (str(item.channel), str(item.segment_id)),
        )
    )
    return "auto-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _registration_revision(items: Sequence[RegistrationItem]) -> str:
    payload = [
        {
            "segment_id": item.segment_id,
            "channel": item.channel,
            "embedding": [round(value, 10) for value in item.embedding.tolist()],
        }
        for item in sorted(items, key=lambda item: (item.segment_id, item.channel))
    ]
    return hashlib.sha256(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _validate_target_far(value: Any) -> float:
    try:
        target_far = float(value)
    except (TypeError, ValueError) as exc:
        raise AppError(
            "INVALID_TARGET_FAR",
            "target_far 必须是 (0, 1) 之间的有限数值",
            status_code=422,
            details={"target_far": value},
        ) from exc
    if not math.isfinite(target_far) or not 0.0 < target_far < 1.0:
        raise AppError(
            "INVALID_TARGET_FAR",
            "target_far 必须是 (0, 1) 之间的有限数值",
            status_code=422,
            details={"target_far": value},
        )
    return target_far


def _calibration_payload(
    request: VerificationRequest,
    target_far: float,
) -> dict[str, Any] | None:
    if not _request_has_calibration(request):
        return {"impostor_scores": [], "target_scores": [], "target_far": target_far}
    nested: CalibrationInput | None = request.calibration
    impostor = (
        request.impostor_scores
        if request.impostor_scores is not None
        else (
            request.calibration_scores
            if request.calibration_scores is not None
            else (nested.impostor_scores if nested else None)
        )
    )
    target = (
        request.target_scores
        if request.target_scores is not None
        else (nested.target_scores if nested else None)
    )
    return {
        "impostor_scores": impostor,
        "target_scores": target,
        "target_far": target_far,
    }


def _request_has_calibration(request: VerificationRequest) -> bool:
    return any(
        value is not None
        for value in (
            request.calibration,
            request.calibration_scores,
            request.impostor_scores,
            request.target_scores,
        )
    )


def _validate_calibration_scores(
    values: Any,
    *,
    field_name: str,
) -> list[float] | None:
    if values is None:
        return None
    try:
        items = list(values)
    except TypeError as exc:
        raise AppError(
            "INVALID_CALIBRATION",
            f"校准字段 {field_name} 必须是数值数组",
            status_code=422,
        ) from exc
    result = []
    for value in items:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise AppError(
                "INVALID_CALIBRATION",
                f"校准字段 {field_name} 包含非数值",
                status_code=422,
                details={"field": field_name},
            ) from exc
        if not math.isfinite(number):
            raise AppError(
                "INVALID_CALIBRATION",
                f"校准字段 {field_name} 包含 NaN 或无穷值",
                status_code=422,
                details={"field": field_name},
            )
        result.append(number)
    return result


def _valid_embedding(values: Any, dimension: int) -> bool:
    try:
        array = np.asarray(values, dtype=np.float64)
    except (TypeError, ValueError):
        return False
    return array.ndim == 1 and array.size == dimension and bool(
        np.all(np.isfinite(array))
    )


def _probe_has_embedding(
    probe: dict[str, Any], dimension: int, feature_version: str
) -> bool:
    return (
        probe.get("quality") == "ok"
        and probe.get("feature_version") == feature_version
        and probe.get("embedding") is not None
        and _valid_embedding(probe["embedding"], dimension)
    )


def _evidence_to_dict(evidence: ProbeEvidence) -> dict[str, Any]:
    payload = asdict(evidence)
    return payload


def _evidence_from_dict(payload: dict[str, Any]) -> ProbeEvidence:
    pairs = [
        _pair_from_dict(pair)
        for pair in payload.get("pairwise", [])
    ]
    return ProbeEvidence(
        segment_id=payload["segment_id"],
        channel=payload["channel"],
        effective_seconds=float(payload["effective_seconds"]),
        raw_similarity=payload.get("raw_similarity"),
        normalized_score=payload.get("normalized_score"),
        normalization_mean=payload.get("normalization_mean"),
        normalization_std=payload.get("normalization_std"),
        normalization_source=payload["normalization_source"],
        pairwise=pairs,
    )


def _pair_from_dict(payload: dict[str, Any]):
    from .scoring import PairwiseEvidence

    return PairwiseEvidence(
        registration_segment_id=payload["registration_segment_id"],
        registration_channel=payload["registration_channel"],
        raw_similarity=float(payload["raw_similarity"]),
        normalized_similarity=float(payload["normalized_similarity"]),
        channel_match=bool(payload["channel_match"]),
    )


def _report_fingerprint(report: dict[str, Any]) -> str:
    canonical = {
        "speaker_id": report["speaker_id"],
        "recording_id": report["recording_id"],
        "target_far": report["target_far"],
        "threshold": report["threshold"],
        "calibration": report["calibration"],
        "registration": report["registration"],
        "segments": [
            {
                "segment_id": item["segment_id"],
                "channel": item["channel"],
                "quality": item["quality"],
                "effective_voice_seconds": item["effective_voice_seconds"],
                "raw_similarity": item["raw_similarity"],
                "normalized_score": item["normalized_score"],
                "decision": item["decision"],
            }
            for item in report["segments"]
        ],
        "overall": {
            "decision": report["overall"]["decision"],
            "score": report["overall"]["score"],
            "total_effective_voice_seconds": report["overall"][
                "total_effective_voice_seconds"
            ],
        },
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _record_summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "segment_id": record["segment_id"],
        "channel": record["channel"],
        "channels": int(record["channels"]),
        "sample_rate": int(record["sample_rate"]),
        "start_time": round(float(record["start_time"]), 4),
        "end_time": round(float(record["end_time"]), 4),
        "effective_voice_seconds": round(
            float(record["effective_voice_seconds"]), 4
        ),
        "quality": record["quality"],
        "quality_reason": record.get("quality_reason"),
        "used_global_channel_mean": bool(record.get("fallback_global_mean")),
        "embedding_reused": bool(record.get("embedding_reused")),
        "embedding_present": record.get("embedding") is not None,
    }


def _record_summary_from_probe(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "segment_id": record["segment_id"],
        "channel": record["channel"],
        "effective_voice_seconds": round(
            float(record["effective_voice_seconds"]), 4
        ),
        "quality": record["quality"],
        "quality_reason": record.get("quality_reason"),
    }


def _text_summary(
    segments: Sequence[dict[str, Any]],
    fusion: Any,
    calibration: CalibrationResult,
    manual_items: Sequence[dict[str, Any]],
    critical: Sequence[dict[str, Any]],
) -> str:
    decision_text = "接受（同一人）" if fusion.decision == "accept" else "拒绝（非同一人）"
    valid = [segment for segment in segments if segment["decision"] != "excluded"]
    excluded = len(segments) - len(valid)
    score = "N/A" if fusion.score is None else f"{fusion.score:.4f}"
    detail = (
        f"整体判决：{decision_text}；时长加权归一化得分 {score}，"
        f"校准阈值 {calibration.threshold:.4f}（目标 FAR={calibration.target_far:g}，"
        f"方法={calibration.method}）。"
        f"有效待验证片段 {len(valid)} 个，有效语音总时长 "
        f"{fusion.total_effective_seconds:.2f} 秒，"
        f"因质量不足排除 {excluded} 个。"
    )
    if manual_items:
        ids = "、".join(item["segment_id"] for item in manual_items)
        detail += f" 片段 {ids} 与整体结论不一致，需人工复核。"
    else:
        detail += " 未发现与整体结论不一致的有效片段。"
    if critical:
        ids = "、".join(item["segment_id"] for item in critical)
        detail += f" 关键证据片段：{ids}。"
    if calibration.source == "builtin_left_tail":
        detail += " 当前未提供显式非目标校准集，阈值属工具内近似值。"
    elif calibration.source == "builtin_single_registration":
        detail += " 当前仅有单个注册片段，阈值采用原始余弦回退，需补充注册或校准材料。"
    return detail
