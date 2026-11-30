from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .audio_io import (
    load_manifest,
    read_wav,
    resample_audio,
    resolve_local_path,
    write_wav,
)
from .config import load_config, resolve_frame_config
from .features import (
    extract_features,
    mel_filterbank,
    reconstruct_with_mask,
)
from .nmf import (
    build_equipment_bases,
    low_energy_reference,
    separate_equipment,
)


@dataclass
class ChannelAudio:
    name: str
    spec: dict[str, Any]
    audio: np.ndarray
    original_sample_rate: int
    declared_sample_rate: int


def _warning(code: str, kind: str, message: str, **details: Any) -> dict[str, Any]:
    return {
        "code": code,
        "type": kind,
        "message": message,
        "recoverable": True,
        "details": details,
    }


def _append_warning(
    warnings: list[dict[str, Any]], warning: dict[str, Any]
) -> None:
    key = (warning["code"], warning["type"], warning["message"])
    for existing in warnings:
        if (existing["code"], existing["type"], existing["message"]) == key:
            return
    warnings.append(warning)


def _load_channel_audio(
    manifest: dict[str, Any],
    base_dir: Path,
    target_sample_rate: int,
    expected_hop: int,
    warnings: list[dict[str, Any]],
) -> tuple[list[ChannelAudio], dict[str, Any]]:
    specs = manifest.get("channels")
    if not isinstance(specs, list) or not specs:
        raise ValueError("manifest.channels 必须是非空数组")
    declared_rate = int(manifest.get("sample_rate", target_sample_rate))
    declared_duration = float(manifest.get("duration_s", 0.0))
    per_channel_recordings = any("recording" in spec for spec in specs)
    records: list[ChannelAudio] = []

    if per_channel_recordings:
        loaded: list[ChannelAudio] = []
        for index, spec in enumerate(specs):
            name = str(spec.get("name", f"ch{index + 1:02d}"))
            path_value = spec.get("recording")
            if not path_value:
                _append_warning(
                    warnings,
                    _warning(
                        "AQ-D002",
                        "CHANNEL_OR_DURATION_MISMATCH",
                        f"{name} 未提供录音文件，已跳过该通道。",
                        channel=name,
                    ),
                )
                continue
            try:
                path = resolve_local_path(base_dir, path_value)
                audio, source_rate = read_wav(path)
                audio = resample_audio(audio, source_rate, target_sample_rate)
            except Exception as exc:  # noqa: BLE001 - degraded processing is required
                _append_warning(
                    warnings,
                    _warning(
                        "AQ-D006",
                        "AUDIO_READ_FAILED",
                        f"{name} 录音读取失败，已跳过该通道。",
                        channel=name,
                        error=str(exc),
                    ),
                )
                continue
            loaded.append(
                ChannelAudio(
                    name=name,
                    spec=spec,
                    audio=audio,
                    original_sample_rate=source_rate,
                    declared_sample_rate=declared_rate,
                )
            )
        if loaded:
            lengths = [record.audio.shape[0] for record in loaded]
            target_length = min(lengths)
            mismatch = max(lengths) - target_length > expected_hop
            if mismatch:
                _append_warning(
                    warnings,
                    _warning(
                        "AQ-D002",
                        "CHANNEL_OR_DURATION_MISMATCH",
                        "逐通道录音时长不一致，已统一截断到最短时长。",
                        lengths_samples=lengths,
                    ),
                )
            for record in loaded:
                if record.audio.shape[0] != target_length:
                    record.audio = record.audio[:target_length]
            records = loaded
    else:
        recording_value = manifest.get("recording")
        if not recording_value:
            raise ValueError("manifest 缺少 recording")
        recording_path = resolve_local_path(base_dir, recording_value)
        audio, source_rate = read_wav(recording_path)
        audio = resample_audio(audio, source_rate, target_sample_rate)
        expected_count = len(specs)
        actual_count = int(audio.shape[1])
        if actual_count != expected_count:
            _append_warning(
                warnings,
                _warning(
                    "AQ-D002",
                    "CHANNEL_OR_DURATION_MISMATCH",
                    (
                        f"录音实际通道数 {actual_count} 与 manifest 声明的 "
                        f"{expected_count} 不一致，已按可用通道继续处理。"
                    ),
                    expected_channels=expected_count,
                    actual_channels=actual_count,
                ),
            )
        usable_count = min(expected_count, actual_count)
        for index in range(usable_count):
            spec = specs[index]
            name = str(spec.get("name", f"ch{index + 1:02d}"))
            records.append(
                ChannelAudio(
                    name=name,
                    spec=spec,
                    audio=audio[:, index : index + 1],
                    original_sample_rate=source_rate,
                    declared_sample_rate=declared_rate,
                )
            )

    actual_duration = (
        max(record.audio.shape[0] for record in records) / target_sample_rate
        if records
        else 0.0
    )
    if declared_duration > 0 and abs(actual_duration - declared_duration) > expected_hop / target_sample_rate:
        _append_warning(
            warnings,
            _warning(
                "AQ-D002",
                "CHANNEL_OR_DURATION_MISMATCH",
                (
                    f"manifest 声明时长 {declared_duration:.2f}s，实际可用时长 "
                    f"{actual_duration:.2f}s；已按实际录音继续。"
                ),
                declared_duration_s=declared_duration,
                actual_duration_s=round(actual_duration, 6),
            ),
        )
    summary = {
        "declared_sample_rate": declared_rate,
        "target_sample_rate": target_sample_rate,
        "declared_duration_s": declared_duration,
        "actual_duration_s": round(actual_duration, 6),
        "declared_channel_count": len(specs),
        "processed_channel_count": len(records),
    }
    return records, summary


def _load_reference_mels(
    records: Iterable[ChannelAudio],
    base_dir: Path,
    sample_rate: int,
    frame_config: dict[str, Any],
    warnings: list[dict[str, Any]],
    declared_devices: Iterable[str] | None = None,
) -> tuple[dict[str, list[np.ndarray]], dict[str, list[dict[str, Any]]]]:
    reference_sets: dict[str, list[np.ndarray]] = defaultdict(list)
    reference_report: dict[str, list[dict[str, Any]]] = {}
    expected_devices = sorted({str(device) for device in (declared_devices or [])})
    if not expected_devices:
        expected_devices = sorted(
            {
                str(device)
                for record in records
                for device in record.spec.get("noise_references", {})
            }
        )
    for record in records:
        refs = record.spec.get("noise_references", {})
        if not isinstance(refs, dict):
            refs = {}
        channel_entries: list[dict[str, Any]] = []
        for device in expected_devices:
            if device in refs:
                continue
            _append_warning(
                warnings,
                _warning(
                    "AQ-D001",
                    "NOISE_REFERENCE_MISSING",
                    (
                        f"{record.name} 缺少 {device} 噪声参考，"
                        "该设备谱基将由其余通道参考或本通道低能量帧回退估计。"
                    ),
                    channel=record.name,
                    device=device,
                ),
            )
            channel_entries.append(
                {
                    "device": device,
                    "path": "",
                    "status": "missing",
                    "error": "manifest 未声明该设备参考",
                }
            )
        for device, relative_path in refs.items():
            try:
                path = resolve_local_path(base_dir, str(relative_path))
                reference_audio, source_rate = read_wav(path)
                reference_audio = resample_audio(reference_audio, source_rate, sample_rate)
                reference_audio = reference_audio.mean(axis=1)
                features = extract_features(reference_audio, sample_rate, frame_config)
                reference_sets[str(device)].append(features.mel_power)
                channel_entries.append(
                    {
                        "device": str(device),
                        "path": str(path),
                        "status": "available",
                        "duration_s": round(reference_audio.size / sample_rate, 3),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - missing refs are recoverable
                _append_warning(
                    warnings,
                    _warning(
                        "AQ-D001",
                        "NOISE_REFERENCE_MISSING",
                        (
                            f"{record.name} 的 {device} 噪声参考缺失或不可读，"
                            "该设备谱基将由其余通道参考或本通道低能量帧回退估计。"
                        ),
                        channel=record.name,
                        device=str(device),
                        error=str(exc),
                    ),
                )
                channel_entries.append(
                    {
                        "device": str(device),
                        "path": str(relative_path),
                        "status": "missing",
                        "error": str(exc),
                    }
                )
        reference_report[record.name] = channel_entries
    return dict(reference_sets), reference_report


def _spectral_flatness(mel_power: np.ndarray) -> np.ndarray:
    eps = max(1e-16, float(mel_power.max()) * 1e-12)
    safe = mel_power + eps
    geometric = np.exp(np.mean(np.log(safe), axis=0))
    arithmetic = np.mean(safe, axis=0)
    return geometric / np.maximum(arithmetic, eps)


def _merge_candidates(
    candidate: np.ndarray,
    times: np.ndarray,
    frame_length: int,
    sample_rate: int,
    max_gap_s: float,
    duration_s: float,
) -> list[tuple[int, int]]:
    indices = np.flatnonzero(candidate)
    if indices.size == 0:
        return []
    groups: list[list[int]] = [[int(indices[0])]]
    frame_s = float(frame_length) / sample_rate
    for index in indices[1:]:
        previous = groups[-1][-1]
        gap = float(times[int(index)]) - (float(times[previous]) + frame_s)
        if gap <= max_gap_s:
            groups[-1].append(int(index))
        else:
            groups.append([int(index)])
    intervals: list[tuple[int, int]] = []
    for group in groups:
        start = max(0.0, float(times[group[0]]))
        end = min(
            duration_s,
            float(times[group[-1]]) + frame_length / sample_rate,
        )
        if end > start:
            intervals.append((group[0], group[-1]))
    return intervals


def detect_events(
    features: Any,
    nmf_result: Any,
    frame_config: dict[str, Any],
    config: dict[str, Any],
    duration_s: float,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    detection = config["detection"]
    intensity_config = config["intensity"]
    feed_energy = nmf_result.feed_mel.sum(axis=0)
    eps = max(1e-18, float(feed_energy.max()) * 1e-12)
    baseline = float(
        np.quantile(feed_energy, float(detection["baseline_quantile"]))
    )
    baseline = max(baseline, eps)
    energy_above_baseline_db = 10.0 * np.log10(
        (feed_energy + eps) / (baseline + eps)
    )
    feed_flatness = _spectral_flatness(nmf_result.feed_mel)
    feed_confidence = nmf_result.feed_mask.mean(axis=0)
    candidate = (
        (energy_above_baseline_db >= float(detection["energy_above_noise_db"]))
        & (feed_flatness >= float(detection["flatness_threshold"]))
        & (feed_confidence >= float(detection.get("mask_threshold", 0.0)))
    )
    intervals = _merge_candidates(
        candidate,
        features.times,
        int(frame_config["frame_length"]),
        int(frame_config["sample_rate"]),
        float(detection["max_gap_s"]),
        duration_s,
    )
    events: list[dict[str, Any]] = []
    frame_s = float(frame_config["frame_length"]) / frame_config["sample_rate"]
    for first_index, last_index in intervals:
        start = max(0.0, float(features.times[first_index]))
        end = min(duration_s, float(features.times[last_index]) + frame_s)
        duration = end - start
        if duration < float(detection["min_duration_s"]):
            continue
        frame_indices = np.arange(first_index, last_index + 1)
        local_energy = feed_energy[frame_indices]
        peak_offset = int(np.argmax(local_energy))
        peak_frame = int(frame_indices[peak_offset])
        event_baseline = baseline
        mean_energy = float(np.mean(local_energy))
        raw_intensity = max(
            0.0,
            10.0
            * math.log10(
                (mean_energy + eps) / (event_baseline + eps)
            ),
        )
        interference_ratio = float(
            np.mean(nmf_result.equipment_ratio[frame_indices])
        )
        start_ratio = float(intensity_config["interference_start_ratio"])
        penalty = float(intensity_config["interference_penalty"])
        excess = np.clip(
            (interference_ratio - start_ratio) / max(1e-9, 1.0 - start_ratio),
            0.0,
            1.0,
        )
        correction_factor = float(1.0 - penalty * excess)
        intensity_index = raw_intensity * correction_factor
        mean_flatness = float(np.mean(feed_flatness[frame_indices]))
        events.append(
            {
                "start_s": round(start, 4),
                "end_s": round(end, 4),
                "duration_s": round(duration, 4),
                "peak_time_s": round(
                    float(features.times[peak_frame]) + frame_s / 2.0, 4
                ),
                "raw_intensity_db": round(raw_intensity, 4),
                "intensity_index": round(float(intensity_index), 4),
                "interference_ratio": round(interference_ratio, 4),
                "interference_correction_factor": round(correction_factor, 4),
                "mean_feed_mask": round(float(np.mean(nmf_result.feed_mask[:, frame_indices])), 4),
                "mean_spectral_flatness": round(mean_flatness, 4),
                "baseline_energy": float(event_baseline),
                "candidate_frames": int(frame_indices.size),
                "correction_note": (
                    "设备干扰占比越高，强度指数按配置惩罚因子下调；"
                    "该因子与信号整体增益无关。"
                ),
            }
        )
    diagnostics = {
        "baseline_energy": baseline,
        "energy_above_baseline_db": energy_above_baseline_db,
        "feed_flatness": feed_flatness,
        "feed_confidence": feed_confidence,
        "candidate_mask": candidate,
        "candidate_frames": int(np.count_nonzero(candidate)),
    }
    return events, diagnostics


def _process_channel(
    record: ChannelAudio,
    equipment_bases: np.ndarray,
    frame_config: dict[str, Any],
    config: dict[str, Any],
    separated_dir: Path,
    masks_dir: Path,
    warnings: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, np.ndarray], dict[str, Any]]:
    audio = record.audio.mean(axis=1)
    features = extract_features(audio, int(frame_config["sample_rate"]), frame_config)
    local_equipment_bases = equipment_bases
    nmf_warning = None
    if local_equipment_bases.size == 0:
        fallback_reference = low_energy_reference(
            features.mel_power,
            features.frame_energy_db,
            quantile=0.2,
        )
        local_equipment_bases, _ = build_equipment_bases(
            {"fallback_equipment": [fallback_reference]},
            rank_per_device=int(config["nmf"]["equipment_components_per_device"]),
            iterations=int(config["nmf"]["iterations"]),
            floor=float(config["nmf"]["update_floor"]),
        )
        nmf_warning = _warning(
            "AQ-D004",
            "REFERENCE_BASES_FALLBACK",
            "没有可用的设备噪声参考，已用本通道低能量帧估计干扰谱基。",
            channel=record.name,
        )
        _append_warning(warnings, nmf_warning)

    try:
        nmf_result = separate_equipment(
            features.mel_power,
            features.spectral_flatness,
            local_equipment_bases,
            feed_components=int(config["nmf"]["feed_components"]),
            iterations=int(config["nmf"]["iterations"]),
            update_floor=float(config["nmf"]["update_floor"]),
        )
    except Exception as exc:  # noqa: BLE001 - keep other channels running
        _append_warning(
            warnings,
            _warning(
                "AQ-D007",
                "NMF_FALLBACK",
                f"{record.name} NMF 分离失败，已把全部观测能量作为摄食候选。",
                channel=record.name,
                error=str(exc),
            ),
        )
        from .nmf import NMFResult

        nmf_result = NMFResult(
            feed_mel=features.mel_power.copy(),
            equipment_mel=np.zeros_like(features.mel_power),
            feed_mask=np.ones_like(features.mel_power),
            equipment_ratio=np.zeros(features.n_frames),
            feed_bases=np.zeros((features.mel_power.shape[0], 0)),
            equipment_bases=local_equipment_bases,
            iterations=0,
        )

    duration_s = audio.size / int(frame_config["sample_rate"])
    events, diagnostics = detect_events(
        features, nmf_result, frame_config, config, duration_s
    )
    for event in events:
        event["channel"] = record.name

    filters = mel_filterbank(
        int(frame_config["sample_rate"]),
        int(frame_config["frame_length"]),
        int(frame_config["n_mels"]),
        float(frame_config["fmin_hz"]),
        float(frame_config["fmax_hz"]),
    )
    feeding_audio, interference_audio = reconstruct_with_mask(
        features.stft,
        nmf_result.feed_mask,
        filters,
        int(frame_config["frame_length"]),
        int(frame_config["hop_length"]),
        audio.size,
    )
    write_wav(
        separated_dir / f"{record.name}_feeding.wav",
        feeding_audio,
        int(frame_config["sample_rate"]),
    )
    write_wav(
        separated_dir / f"{record.name}_equipment.wav",
        interference_audio,
        int(frame_config["sample_rate"]),
    )
    np.savez_compressed(
        masks_dir / f"{record.name}.npz",
        times=features.times,
        frequencies_hz=np.fft.rfftfreq(
            int(frame_config["frame_length"]),
            d=1.0 / int(frame_config["sample_rate"]),
        ),
        observed_mel=features.mel_power,
        log_mel=features.log_mel,
        feed_mel=nmf_result.feed_mel,
        equipment_mel=nmf_result.equipment_mel,
        feed_mask=nmf_result.feed_mask,
        equipment_ratio=nmf_result.equipment_ratio,
        frame_energy_db=features.frame_energy_db,
        spectral_flatness=features.spectral_flatness,
        harmonic_energy=features.harmonic_energy,
        harmonic_ratio=features.harmonic_ratio,
        f0_hz=features.f0_hz,
        candidate_mask=diagnostics["candidate_mask"].astype(np.uint8),
    )
    _write_mask_summary(
        masks_dir / f"{record.name}_summary.csv",
        features,
        nmf_result,
        diagnostics["candidate_mask"],
    )
    channel_summary = {
        "name": record.name,
        "position": record.spec.get("position", ""),
        "source_sample_rate": record.original_sample_rate,
        "duration_s": round(duration_s, 4),
        "frames": features.n_frames,
        "event_count": len(events),
        "equipment_basis_count": int(local_equipment_bases.shape[1]),
        "nmf_iterations": nmf_result.iterations,
        "candidate_frames": diagnostics["candidate_frames"],
        "nmf_degraded": nmf_warning is not None,
    }
    return channel_summary, {
        "events": events,
        "mask_path": str(masks_dir / f"{record.name}.npz"),
    }, {}


def _overlap(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    return max(0.0, min(end_a, end_b) - max(start_a, start_b))


def _cluster_channel_events(
    channel_events: list[dict[str, Any]],
    overlap_tolerance_s: float,
) -> list[list[dict[str, Any]]]:
    events = sorted(channel_events, key=lambda item: (item["start_s"], item["end_s"]))
    if not events:
        return []
    parent = list(range(len(events)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for left in range(len(events)):
        for right in range(left + 1, len(events)):
            if events[left]["channel"] == events[right]["channel"]:
                continue
            overlap = _overlap(
                events[left]["start_s"],
                events[left]["end_s"],
                events[right]["start_s"],
                events[right]["end_s"],
            )
            minimum_duration = min(
                events[left]["duration_s"], events[right]["duration_s"]
            )
            if overlap >= min(overlap_tolerance_s, 0.5 * minimum_duration):
                union(left, right)
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for index, event in enumerate(events):
        groups[find(index)].append(event)
    return sorted(
        groups.values(), key=lambda group: min(event["start_s"] for event in group)
    )


def _channel_consistency(
    channel_events: list[dict[str, Any]],
    channel_specs: dict[str, dict[str, Any]],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    consistency = config["consistency"]
    groups = _cluster_channel_events(
        channel_events, float(consistency["overlap_tolerance_s"])
    )
    accepted_candidates: list[dict[str, Any]] = []
    review_candidates: list[dict[str, Any]] = []
    for group in groups:
        by_channel: dict[str, dict[str, Any]] = {}
        for event in group:
            existing = by_channel.get(event["channel"])
            if existing is None or event["candidate_frames"] > existing["candidate_frames"]:
                by_channel[event["channel"]] = event
        selected = list(by_channel.values())
        starts = np.array([event["start_s"] for event in selected], dtype=np.float64)
        ends = np.array([event["end_s"] for event in selected], dtype=np.float64)
        reference_start = float(np.median(starts))
        reference_end = float(np.median(ends))
        boundary_errors: dict[str, float] = {}
        tolerance_failures: list[str] = []
        for event in selected:
            tolerance = float(
                channel_specs.get(event["channel"], {}).get(
                    "boundary_tolerance_s",
                    consistency["boundary_tolerance_s"],
                )
            )
            error = max(
                abs(event["start_s"] - reference_start),
                abs(event["end_s"] - reference_end),
            )
            boundary_errors[event["channel"]] = round(error, 4)
            if error > tolerance:
                tolerance_failures.append(event["channel"])
        intensities = np.array(
            [event["intensity_index"] for event in selected], dtype=np.float64
        )
        median_intensity = float(np.median(intensities))
        spread = float(
            (float(np.max(intensities)) - float(np.min(intensities)))
            / max(median_intensity, 1e-9)
        )
        peak_times = np.array(
            [event["peak_time_s"] for event in selected], dtype=np.float64
        )
        summary = {
            "start_s": round(reference_start, 4),
            "end_s": round(reference_end, 4),
            "duration_s": round(reference_end - reference_start, 4),
            "peak_time_s": round(float(np.median(peak_times)), 4),
            "channel_count": len(selected),
            "channels": sorted(by_channel),
            "intensity_index": round(median_intensity, 4),
            "intensity_relative_spread": round(spread, 4),
            "boundary_max_error_s": round(max(boundary_errors.values()), 4),
            "boundary_errors_s": boundary_errors,
            "channel_events": [
                {
                    "channel": event["channel"],
                    "start_s": event["start_s"],
                    "end_s": event["end_s"],
                    "peak_time_s": event["peak_time_s"],
                    "intensity_index": event["intensity_index"],
                    "interference_ratio": event["interference_ratio"],
                    "feed_mask": event["mean_feed_mask"],
                }
                for event in sorted(selected, key=lambda value: value["channel"])
            ],
            "review_codes": [],
            "review_reasons": [],
        }
        if len(selected) < int(consistency["min_channels"]):
            summary["review_codes"].append("AQ-R001")
            summary["review_reasons"].append(
                "事件仅在单通道出现且与其余通道无重叠，未计入最终时间线。"
            )
        if tolerance_failures:
            summary["review_codes"].append("AQ-R003")
            summary["review_reasons"].append(
                "时间边界超过通道布放容差: " + ", ".join(tolerance_failures)
            )
        if spread > float(consistency["intensity_relative_tolerance"]):
            summary["review_codes"].append("AQ-R002")
            summary["review_reasons"].append(
                "跨通道强度离散度超过容差，需人工复核。"
            )
        if summary["review_codes"]:
            summary["status"] = "review_required"
            summary["review_reason"] = "; ".join(summary["review_reasons"])
            review_candidates.append(summary)
        else:
            summary["status"] = "accepted"
            summary["review_reason"] = ""
            accepted_candidates.append(summary)
    accepted_candidates.sort(key=lambda item: item["start_s"])
    for index, event in enumerate(accepted_candidates, start=1):
        event["event_id"] = f"EVT-{index:04d}"
    review_candidates.sort(key=lambda item: item["start_s"])
    for index, event in enumerate(review_candidates, start=1):
        event["event_id"] = f"RV-{index:04d}"
    return accepted_candidates, review_candidates


def _load_feed_log(
    manifest: dict[str, Any],
    base_dir: Path,
    warnings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    relative = manifest.get("feeding_log", "feeding_log.csv")
    path = resolve_local_path(base_dir, relative)
    rows: list[dict[str, Any]] = []
    required = {"feed_id", "start_s", "end_s", "amount_kg"}
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
                raise ValueError("投喂日志缺少 feed_id/start_s/end_s/amount_kg 列")
            for line_number, row in enumerate(reader, start=2):
                try:
                    start = float(row["start_s"])
                    end = float(row["end_s"])
                    amount = float(row["amount_kg"])
                    if end <= start or amount < 0:
                        raise ValueError("起止时刻或投饵量非法")
                    rows.append(
                        {
                            "feed_id": str(row["feed_id"]),
                            "start_s": start,
                            "end_s": end,
                            "amount_kg": amount,
                            "note": str(row.get("note", "")),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    _append_warning(
                        warnings,
                        _warning(
                            "AQ-D005",
                            "FEEDING_LOG_MALFORMED",
                            f"投喂日志第 {line_number} 行已跳过。",
                            line=line_number,
                            error=str(exc),
                        ),
                    )
    except Exception as exc:  # noqa: BLE001
        _append_warning(
            warnings,
            _warning(
                "AQ-D005",
                "FEEDING_LOG_MALFORMED",
                "投喂日志无法读取，投喂关联摘要将为空。",
                error=str(exc),
            ),
        )
    return rows


def _feeding_response(
    feeds: list[dict[str, Any]],
    events: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    pre_window = float(config["feeding"]["pre_window_s"])
    post_window = float(config["feeding"]["post_window_s"])
    records: list[dict[str, Any]] = []
    for feed in feeds:
        window_start = feed["start_s"] - pre_window
        window_end = feed["end_s"] + post_window
        matched = [
            event
            for event in events
            if _overlap(
                event["start_s"],
                event["end_s"],
                window_start,
                window_end,
            )
            > 0.0
        ]
        matched.sort(key=lambda event: event["start_s"])
        total_duration = sum(event["duration_s"] for event in matched)
        weighted_intensity = (
            sum(event["intensity_index"] * event["duration_s"] for event in matched)
            / max(total_duration, 1e-9)
        )
        peak_event = max(
            matched,
            key=lambda event: (event["intensity_index"], event["peak_time_s"]),
            default=None,
        )
        first = matched[0] if matched else None
        records.append(
            {
                "feed_id": feed["feed_id"],
                "feed_start_s": feed["start_s"],
                "feed_end_s": feed["end_s"],
                "amount_kg": feed["amount_kg"],
                "note": feed["note"],
                "response_status": "matched" if matched else "no_event",
                "matched_event_ids": [event["event_id"] for event in matched],
                "event_count": len(matched),
                "total_event_duration_s": round(total_duration, 4),
                "first_event_start_s": first["start_s"] if first else None,
                "delay_from_start_s": (
                    round(first["start_s"] - feed["start_s"], 4) if first else None
                ),
                "delay_from_end_s": (
                    round(first["start_s"] - feed["end_s"], 4) if first else None
                ),
                "peak_event_id": peak_event["event_id"] if peak_event else None,
                "peak_time_s": peak_event["peak_time_s"] if peak_event else None,
                "peak_offset_from_start_s": (
                    round(peak_event["peak_time_s"] - feed["start_s"], 4)
                    if peak_event
                    else None
                ),
                "peak_offset_from_end_s": (
                    round(peak_event["peak_time_s"] - feed["end_s"], 4)
                    if peak_event
                    else None
                ),
                "mean_intensity_index": round(weighted_intensity, 4),
                "peak_intensity_index": (
                    peak_event["intensity_index"] if peak_event else 0.0
                ),
                "intensity_per_kg": (
                    round(weighted_intensity / feed["amount_kg"], 4)
                    if feed["amount_kg"] > 0 and matched
                    else None
                ),
            }
        )
    return records


def _json_dump(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_event_csv(path: Path, events: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        fieldnames = [
            "event_id",
            "status",
            "start_s",
            "end_s",
            "duration_s",
            "peak_time_s",
            "intensity_index",
            "intensity_relative_spread",
            "boundary_max_error_s",
            "channel_count",
            "channels",
            "review_codes",
            "review_reason",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for event in events:
            writer.writerow(
                {
                    "event_id": event["event_id"],
                    "status": event["status"],
                    "start_s": event["start_s"],
                    "end_s": event["end_s"],
                    "duration_s": event["duration_s"],
                    "peak_time_s": event["peak_time_s"],
                    "intensity_index": event["intensity_index"],
                    "intensity_relative_spread": event["intensity_relative_spread"],
                    "boundary_max_error_s": event["boundary_max_error_s"],
                    "channel_count": event["channel_count"],
                    "channels": ";".join(event["channels"]),
                    "review_codes": ";".join(event["review_codes"]),
                    "review_reason": event["review_reason"],
                }
            )


def _write_feeding_csv(path: Path, records: list[dict[str, Any]]) -> None:
    fieldnames = [
        "feed_id",
        "feed_start_s",
        "feed_end_s",
        "amount_kg",
        "response_status",
        "matched_event_ids",
        "event_count",
        "total_event_duration_s",
        "first_event_start_s",
        "delay_from_start_s",
        "delay_from_end_s",
        "peak_event_id",
        "peak_time_s",
        "peak_offset_from_start_s",
        "peak_offset_from_end_s",
        "mean_intensity_index",
        "peak_intensity_index",
        "intensity_per_kg",
        "note",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for record in records:
            row = dict(record)
            row["matched_event_ids"] = ";".join(record["matched_event_ids"])
            writer.writerow(row)


def _write_markdown_report(
    path: Path,
    accepted: list[dict[str, Any]],
    review: list[dict[str, Any]],
    feeding_records: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    config: dict[str, Any],
) -> None:
    lines = [
        "# 摄食声学监测报告",
        "",
        "## 运行配置",
        "",
        (
            f"- 采样率: {config['sample_rate']} Hz；帧长: {config['frame_length']}；"
            f"帧移: {config['hop_length']}；梅尔滤波器组: {config['n_mels']}。"
        ),
        (
            f"- 检测门限: 基线以上 {config['detection']['energy_above_noise_db']} dB，"
            f"谱平坦度 ≥ {config['detection']['flatness_threshold']}，"
            f"摄食掩码均值 ≥ {config['detection'].get('mask_threshold', 0.0)}，"
            f"最短持续 {config['detection']['min_duration_s']} s。"
        ),
        "",
        "## 最终时间线",
        "",
    ]
    if accepted:
        lines.extend(
            [
                "| 事件 | 起止(s) | 峰位(s) | 强度指数 | 通道数 | 干扰占比 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for event in accepted:
            mean_ratio = float(
                np.mean(
                    [item["interference_ratio"] for item in event["channel_events"]]
                )
            )
            lines.append(
                f"| {event['event_id']} | {event['start_s']:.2f}–{event['end_s']:.2f} "
                f"| {event['peak_time_s']:.2f} | {event['intensity_index']:.2f} "
                f"| {event['channel_count']} | {mean_ratio:.2f} |"
            )
    else:
        lines.append("未形成通过通道一致性校验的摄食事件。")
    lines.extend(
        [
            "",
            (
                "强度指数为分离后摄食能量相对本通道低活动基线的对数比；"
                "随后按事件内设备干扰占比下调，因此对整体增益缩放稳定，"
                "并避免强掩蔽时段高估摄食活动。"
            ),
        ]
    )
    lines.extend(["", "## 待复核事件", ""])
    if review:
        for event in review:
            lines.append(
                f"- {event['event_id']} {event['start_s']:.2f}–{event['end_s']:.2f}s："
                f"{event['review_reason']}（{', '.join(event['review_codes'])}）"
            )
    else:
        lines.append("- 无。")
    lines.extend(["", "## 投喂响应", ""])
    if feeding_records:
        lines.extend(
            [
                "| 投喂 | 投饵量(kg) | 事件数 | 相对开始延迟(s) | 相对结束延迟(s) | 峰值相对开始(s) | 强度/kg |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for record in feeding_records:
            delay_start = (
                f"{record['delay_from_start_s']:.2f}"
                if record["delay_from_start_s"] is not None
                else "-"
            )
            delay_end = (
                f"{record['delay_from_end_s']:.2f}"
                if record["delay_from_end_s"] is not None
                else "-"
            )
            peak_offset = (
                f"{record['peak_offset_from_start_s']:.2f}"
                if record["peak_offset_from_start_s"] is not None
                else "-"
            )
            per_kg = (
                f"{record['intensity_per_kg']:.2f}"
                if record["intensity_per_kg"] is not None
                else "-"
            )
            lines.append(
                f"| {record['feed_id']} | {record['amount_kg']:.2f} "
                f"| {record['event_count']} | {delay_start} | {delay_end} "
                f"| {peak_offset} | {per_kg} |"
            )
    else:
        lines.append("投喂日志为空或不可读。")
    lines.extend(["", "## 降级与复核码", ""])
    if warnings:
        for warning in warnings:
            lines.append(
                f"- `{warning['code']}` {warning['type']}: {warning['message']}"
            )
    else:
        lines.append("- 无。")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_mask_summary(
    path: Path,
    features: Any,
    nmf_result: Any,
    candidate: np.ndarray,
) -> None:
    observed_energy = features.mel_power.sum(axis=0)
    feed_energy = nmf_result.feed_mel.sum(axis=0)
    equipment_energy = nmf_result.equipment_mel.sum(axis=0)
    feed_mask_mean = nmf_result.feed_mask.mean(axis=0)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "frame_index",
                "time_s",
                "observed_mel_energy",
                "feed_mel_energy",
                "equipment_mel_energy",
                "feed_mask_mean",
                "equipment_ratio",
                "candidate_frame",
            ]
        )
        for index, time_s in enumerate(features.times):
            writer.writerow(
                [
                    index,
                    f"{float(time_s):.4f}",
                    f"{float(observed_energy[index]):.10g}",
                    f"{float(feed_energy[index]):.10g}",
                    f"{float(equipment_energy[index]):.10g}",
                    f"{float(feed_mask_mean[index]):.6f}",
                    f"{float(nmf_result.equipment_ratio[index]):.6f}",
                    int(candidate[index]),
                ]
            )


def analyze_dataset(
    dataset_dir: str | Path,
    output_dir: str | Path,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    dataset = Path(dataset_dir).expanduser().resolve()
    output = Path(output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    separated_dir = output / "separated_audio"
    masks_dir = output / "masks"
    separated_dir.mkdir(parents=True, exist_ok=True)
    masks_dir.mkdir(parents=True, exist_ok=True)

    manifest, base_dir = load_manifest(dataset / "manifest.json")
    config = load_config(config_path)
    manifest_processing = manifest.get("processing", {})
    if isinstance(manifest_processing, dict):
        for key, value in manifest_processing.items():
            if key in {"sample_rate", "frame_length", "hop_length", "n_mels", "fmin_hz", "fmax_hz"}:
                config[key] = value
    config, warnings = resolve_frame_config(config)
    frame_config = {
        "sample_rate": int(config["sample_rate"]),
        "frame_length": int(config["frame_length"]),
        "hop_length": int(config["hop_length"]),
        "n_mels": int(config["n_mels"]),
        "fmin_hz": float(config["fmin_hz"]),
        "fmax_hz": float(config["fmax_hz"]),
    }
    warnings = list(warnings)
    records, audio_summary = _load_channel_audio(
        manifest,
        base_dir,
        int(config["sample_rate"]),
        int(config["hop_length"]),
        warnings,
    )
    if not records:
        raise RuntimeError("AQ-D008 NO_USABLE_CHANNELS: 没有可处理的录音通道")

    reference_sets, reference_report = _load_reference_mels(
        records,
        base_dir,
        int(config["sample_rate"]),
        frame_config,
        warnings,
        manifest.get("noise_devices"),
    )
    equipment_bases, device_basis_counts = build_equipment_bases(
        reference_sets,
        rank_per_device=int(config["nmf"]["equipment_components_per_device"]),
        iterations=int(config["nmf"]["iterations"]),
        floor=float(config["nmf"]["update_floor"]),
    )
    np.savez_compressed(
        output / "equipment_bases.npz",
        bases=equipment_bases,
        devices=np.asarray(list(device_basis_counts)),
        component_counts=np.asarray(
            [device_basis_counts[device] for device in device_basis_counts],
            dtype=np.int64,
        ),
    )

    channel_summaries: list[dict[str, Any]] = []
    all_channel_events: list[dict[str, Any]] = []
    for record in records:
        summary, payload, _ = _process_channel(
            record,
            equipment_bases,
            frame_config,
            config,
            separated_dir,
            masks_dir,
            warnings,
        )
        summary["references"] = reference_report.get(record.name, [])
        channel_summaries.append(summary)
        all_channel_events.extend(payload["events"])

    channel_specs = {
        str(spec.get("name")): spec for spec in manifest.get("channels", [])
    }
    accepted, review = _channel_consistency(all_channel_events, channel_specs, config)
    feeds = _load_feed_log(manifest, base_dir, warnings)
    feeding_records = _feeding_response(feeds, accepted, config)

    timeline = {
        "dataset_id": manifest.get("dataset_id", dataset.name),
        "frame_grid": {
            "sample_rate": int(config["sample_rate"]),
            "frame_length": int(config["frame_length"]),
            "hop_length": int(config["hop_length"]),
            "n_mels": int(config["n_mels"]),
        },
        "accepted_events": accepted,
        "review_events": review,
        "counts": {
            "accepted": len(accepted),
            "review_required": len(review),
            "channel_candidates": len(all_channel_events),
        },
    }
    feeding_summary = {
        "window": {
            "pre_window_s": float(config["feeding"]["pre_window_s"]),
            "post_window_s": float(config["feeding"]["post_window_s"]),
        },
        "records": feeding_records,
    }
    output_files = {
        "timeline": str(output / "timeline.json"),
        "events_csv": str(output / "events.csv"),
        "feeding_response": str(output / "feeding_response.json"),
        "feeding_response_csv": str(output / "feeding_response.csv"),
        "report_markdown": str(output / "report.md"),
        "equipment_bases": str(output / "equipment_bases.npz"),
        "masks_dir": str(masks_dir),
        "separated_dir": str(separated_dir),
    }
    _json_dump(output / "timeline.json", timeline)
    _json_dump(output / "feeding_response.json", feeding_summary)
    _write_event_csv(output / "events.csv", accepted + review)
    _write_feeding_csv(output / "feeding_response.csv", feeding_records)
    _write_markdown_report(
        output / "report.md",
        accepted,
        review,
        feeding_records,
        warnings,
        config,
    )
    run_report = {
        "status": "completed",
        "dataset_id": manifest.get("dataset_id", dataset.name),
        "dataset_dir": str(dataset),
        "output_dir": str(output),
        "config": config,
        "audio": audio_summary,
        "channels": channel_summaries,
        "equipment_bases": device_basis_counts,
        "all_channel_events": all_channel_events,
        "accepted_events": accepted,
        "review_events": review,
        "feeding_response": feeding_records,
        "warnings": warnings,
        "business_codes": sorted({warning["code"] for warning in warnings}),
        "output_files": output_files,
        "reference_report": reference_report,
        "intensity_method": {
            "gain_invariant": True,
            "definition": (
                "事件内逐帧分离后梅尔能量相对本通道低活动基线的对数比取均值，"
                "再乘以与设备干扰占比相关的可解释修正因子。"
            ),
            "interference_correction": (
                "干扰占比超过配置起点后按 penalty 线性下调，"
                "避免强掩蔽时段把残余设备能量计入摄食强度。"
            ),
        },
    }
    _json_dump(output / "run_report.json", run_report)
    return run_report
