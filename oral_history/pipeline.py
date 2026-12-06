"""End-to-end processing with round-level recovery and incremental reuse."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .audio import Recording, read_wav, validate_audio_format
from .config import config_digest, parameter_group_digest
from .detector import assign_interval_ids, detect_round_pulses, detection_signature
from .errors import EXIT_DATA, EXIT_OK, EXIT_PARAMETER, BusinessError, truth_error
from .metrics import compare_cues, compare_pulses
from .quality import assess_round, snr_after, snr_snapshot
from .records import load_turn_records
from .repair import repair_interval
from .segmenter import build_cues, load_truth_cues


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate_paths(directory: Path, stem: str, suffixes: list[str]) -> list[Path]:
    return [directory / f"{stem}{suffix}" for suffix in suffixes]


def discover_recordings(
    data_dir: str | Path,
    config: dict[str, Any],
    explicit_paths: list[str] | None = None,
) -> list[dict[str, Any]]:
    data_dir = Path(data_dir)
    if explicit_paths:
        descriptors = []
        for raw in explicit_paths:
            path = Path(raw)
            if not path.is_absolute():
                data_relative = data_dir / path
                path = data_relative if data_relative.exists() else path
            descriptors.append(_descriptor_for_path(path))
        return descriptors
    manifest_path = data_dir / "dataset.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise truth_error(f"无法读取数据集清单: {exc}", path=str(manifest_path)) from exc
        descriptors = []
        for record in manifest.get("recordings", []):
            recording_path = data_dir / record["recording"]
            descriptors.append(
                {
                    "recording": recording_path,
                    "turns": data_dir / record["turns"] if record.get("turns") else None,
                    "truth": data_dir / record["truth"] if record.get("truth") else None,
                    "clean": data_dir / record["clean"] if record.get("clean") else None,
                    "file_id": record.get("file_id", recording_path.stem),
                }
            )
        if descriptors:
            return descriptors
    glob_pattern = config["batch"]["recording_glob"]
    excludes = tuple(config["batch"].get("exclude_name_suffixes", []))
    descriptors = []
    for path in sorted(data_dir.glob(glob_pattern)):
        if excludes and path.name.endswith(excludes):
            continue
        descriptors.append(_descriptor_for_path(path))
    return descriptors


def _descriptor_for_path(path: Path) -> dict[str, Any]:
    stem = path.stem
    directory = path.parent
    turns = next(
        (candidate for candidate in _candidate_paths(directory, stem, [".turns.json", "_turns.json", ".speaker.json"]) if candidate.exists()),
        None,
    )
    truth = next(
        (candidate for candidate in _candidate_paths(directory, stem, [".truth.json", "_truth.json"]) if candidate.exists()),
        None,
    )
    clean = directory / f"{stem}_clean.wav"
    return {
        "recording": path,
        "turns": turns,
        "truth": truth,
        "clean": clean if clean.exists() else None,
        "file_id": stem,
    }


def _load_truth(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise truth_error(f"无法读取真值文件: {exc}", path=str(path)) from exc
    if not isinstance(payload, dict):
        raise truth_error("真值文件根节点必须是对象", path=str(path))
    return payload


def _resolve_clean(descriptor: dict[str, Any], truth: dict[str, Any] | None, recording_path: Path) -> Path | None:
    clean = descriptor.get("clean")
    if clean and Path(clean).exists():
        return Path(clean)
    if truth and truth.get("clean_audio"):
        candidate = recording_path.parent / truth["clean_audio"]
        if candidate.exists():
            return candidate
    return None


def _truth_pulses(truth: dict[str, Any] | None, rounds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not truth:
        return []
    pulses = truth.get("pulses", [])
    if not isinstance(pulses, list):
        raise truth_error("真值 pulses 必须是数组")
    normalized: list[dict[str, Any]] = []
    for index, pulse in enumerate(pulses, start=1):
        if not isinstance(pulse, dict):
            raise truth_error("真值脉冲条目必须是对象", index=index)
        try:
            start = int(pulse["start_sample"])
            end = int(pulse["end_sample"])
        except (KeyError, TypeError, ValueError) as exc:
            raise truth_error("真值脉冲缺少有效起止采样点", index=index) from exc
        if start < 0 or end <= start:
            raise truth_error("真值脉冲区间无效", index=index, start=start, end=end)
        round_id = pulse.get("round_id")
        if not round_id:
            round_id = next(
                (
                    item["round_id"]
                    for item in rounds
                    if item["start_sample"] <= start < item["end_sample"]
                ),
                None,
            )
        normalized.append(
            {
                **pulse,
                "pulse_id": pulse.get("pulse_id", f"P{index}"),
                "start_sample": start,
                "end_sample": end,
                "round_id": round_id,
            }
        )
    return normalized


def _truth_snr_map(truth: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not truth:
        return {}
    entries = truth.get("snr_truth", [])
    if not isinstance(entries, list):
        return {}
    return {
        str(entry.get("round_id")): entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("round_id") is not None
    }


def _load_previous_file(
    previous_result: dict[str, Any] | None,
    previous_result_path: Path | None,
    file_id: str,
) -> tuple[dict[str, Any] | None, Recording | None]:
    if not previous_result:
        return None, None
    for file_state in previous_result.get("files", []):
        if file_state.get("file_id") != file_id and file_state.get("recording") != file_id:
            continue
        repaired_path = file_state.get("outputs", {}).get("repaired_audio")
        if not repaired_path:
            return file_state, None
        candidate = Path(repaired_path)
        if not candidate.is_absolute():
            base = previous_result_path.parent if previous_result_path else Path(previous_result.get("output_dir", "."))
            candidate = base / candidate
        if not candidate.exists():
            return file_state, None
        try:
            return file_state, read_wav(candidate)
        except BusinessError:
            return file_state, None
    return None, None


def _previous_round_map(previous_file: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not previous_file:
        return {}
    return {
        str(round_result["round_id"]): round_result
        for round_result in previous_file.get("rounds", [])
    }


def _copy_previous_segment(
    repaired: Recording,
    previous_repaired: Recording,
    start: int,
    end: int,
) -> None:
    if (
        previous_repaired.sample_rate != repaired.sample_rate
        or previous_repaired.channel_count != repaired.channel_count
        or previous_repaired.frame_count < end
    ):
        raise ValueError("previous repaired audio is incompatible")
    for channel_index, channel in enumerate(repaired.channels):
        previous_channel = previous_repaired.channels[channel_index]
        channel[start:end] = previous_channel[start:end]


def _round_truth_pulses(pulses: list[dict[str, Any]], round_id: str) -> list[dict[str, Any]]:
    return [pulse for pulse in pulses if pulse.get("round_id") == round_id]


def compute_recording(
    descriptor: dict[str, Any],
    config: dict[str, Any],
    *,
    previous_file: dict[str, Any] | None = None,
    previous_repaired: Recording | None = None,
    previous_audio_sha256: str | None = None,
) -> dict[str, Any]:
    recording_path = Path(descriptor["recording"])
    if not recording_path.exists():
        raise truth_error("录音文件不存在", path=str(recording_path))
    recording = read_wav(recording_path)
    validate_audio_format(recording, config, recording_path)
    turns_path = descriptor.get("turns")
    if turns_path is None:
        raise truth_error("缺少逐轮次说话人归属记录", path=str(recording_path))
    rounds = load_turn_records(turns_path, recording)
    truth = _load_truth(descriptor.get("truth"))
    clean_path = _resolve_clean(descriptor, truth, recording_path)
    clean = read_wav(clean_path) if clean_path else None
    if clean is not None and (clean.sample_rate != recording.sample_rate or clean.channel_count != recording.channel_count):
        raise truth_error(
            "清洁参考与录音的采样率或声道数不一致",
            path=str(clean_path),
            clean_sample_rate=clean.sample_rate,
            recording_sample_rate=recording.sample_rate,
            clean_channels=clean.channel_count,
            recording_channels=recording.channel_count,
        )
    if clean is not None and clean.frame_count != recording.frame_count:
        raise truth_error(
            "清洁参考与录音时长不一致",
            clean_samples=clean.frame_count,
            recording_samples=recording.frame_count,
        )
    truth_pulses = _truth_pulses(truth, rounds)
    truth_snr = _truth_snr_map(truth)
    audio_sha256 = _sha256_file(recording_path)
    mono_original = recording.mono()
    repaired = recording.copy()
    previous_rounds = _previous_round_map(previous_file)
    can_reuse_source = bool(
        previous_file
        and previous_repaired is not None
        and previous_audio_sha256 == audio_sha256
    )
    repair_digest = parameter_group_digest(config, "repair")
    previous_repair_digest = (previous_file or {}).get("parameter_digests", {}).get("repair")
    round_results: list[dict[str, Any]] = []
    initial_rounds: list[dict[str, Any]] = []
    round_error: BusinessError | None = None
    completed_round_ids: list[str] = []

    for round_record in rounds:
        round_id = round_record["round_id"]
        initial = snr_snapshot(recording, clean, round_record, truth_snr.get(round_id))
        initial["speaker"] = round_record["speaker"]
        initial["start_time_sec"] = round(round_record["start_sample"] / recording.sample_rate, 6)
        initial["end_time_sec"] = round(round_record["end_sample"] / recording.sample_rate, 6)
        initial_rounds.append(initial)
        try:
            detection = detect_round_pulses(
                mono_original,
                recording.sample_rate,
                round_record["start_sample"],
                round_record["end_sample"],
                config,
                round_id=round_id,
            )
            assign_interval_ids([detection])
            current_signature = detection_signature(detection)
            previous_round = previous_rounds.get(round_id)
            previous_signature = None
            if previous_round and isinstance(previous_round.get("detection"), dict):
                previous_signature = tuple(
                    (int(item["start_sample"]), int(item["end_sample"]))
                    for item in previous_round["detection"].get("intervals", [])
                )
            has_intervals = bool(detection["intervals"])
            reusable = bool(
                can_reuse_source
                and previous_round
                and previous_signature == current_signature
                and (not has_intervals or previous_repair_digest == repair_digest)
            )
            if reusable:
                _copy_previous_segment(
                    repaired,
                    previous_repaired,
                    round_record["start_sample"],
                    round_record["end_sample"],
                )
                repair_result = dict(previous_round.get("repair", {}))
                reused = True
            else:
                round_repairs: list[dict[str, Any]] = []
                for interval in detection["intervals"]:
                    interval_repair = repair_interval(
                        repaired,
                        mono_original,
                        int(interval["start_sample"]),
                        int(interval["end_sample"]),
                        round_record["start_sample"],
                        round_record["end_sample"],
                        config,
                    )
                    interval.update(
                        {
                            "selected_method": interval_repair["method"],
                            "residual_energy": interval_repair["residual_energy"],
                            "residual_mean_energy": interval_repair["residual_mean_energy"],
                            "method_scores": interval_repair["method_scores"],
                        }
                    )
                    round_repairs.append(interval_repair)
                repair_result = snr_after(repaired, clean, round_record, initial)
                repair_result["selected_methods"] = [
                    item["method"] for item in round_repairs
                ]
                repair_result["total_residual_energy"] = round(
                    sum(float(item["residual_energy"]) for item in round_repairs),
                    6,
                )
                reused = False
            round_result = {
                "round_id": round_id,
                "speaker": round_record["speaker"],
                "start_sample": round_record["start_sample"],
                "end_sample": round_record["end_sample"],
                "sample_count": round_record["sample_count"],
                "initial_snr": initial,
                "detection": detection,
                "repair": repair_result,
                "truth_pulses": _round_truth_pulses(truth_pulses, round_id),
                "reused_from_previous_run": reused,
                "was_recomputed": not reused,
            }
            round_results.append(round_result)
            completed_round_ids.append(round_id)
        except BusinessError as exc:
            round_error = exc
            round_results.append(
                {
                    "round_id": round_id,
                    "speaker": round_record["speaker"],
                    "start_sample": round_record["start_sample"],
                    "end_sample": round_record["end_sample"],
                    "sample_count": round_record["sample_count"],
                    "initial_snr": initial,
                    "status": "error",
                    "error": exc.as_dict(),
                }
            )
            break

    repaired_mono = repaired.mono()
    cues, segmentation_diagnostics = build_cues(repaired_mono, recording.sample_rate, rounds, config)
    truth_cues = load_truth_cues(truth, recording.sample_rate) if truth else []
    tolerance_samples = int(
        round(float(config["quality"]["boundary_tolerance_ms"]) * recording.sample_rate / 1000.0)
    )
    cue_comparison = (
        compare_cues(cues, truth_cues, tolerance_samples=tolerance_samples)
        if truth and truth_cues
        else None
    )
    if cue_comparison is not None and cue_comparison["max_abs_boundary_bias_samples"] is not None:
        cue_comparison["max_abs_boundary_bias_ms"] = round(
            cue_comparison["max_abs_boundary_bias_samples"] * 1000.0 / recording.sample_rate,
            3,
        )
    detected_intervals = [
        interval
        for round_result in round_results
        if isinstance(round_result.get("detection"), dict)
        for interval in round_result["detection"]["intervals"]
    ]
    pulse_comparison = (
        compare_pulses(
            detected_intervals,
            truth_pulses,
            tolerance_samples=int(config["detector"]["match_tolerance_samples"]),
        )
        if truth
        else None
    )
    if pulse_comparison is not None:
        for round_result in round_results:
            if not isinstance(round_result.get("detection"), dict):
                continue
            round_id = round_result["round_id"]
            round_result["pulse_match_summary"] = {
                "truth_count": len(_round_truth_pulses(truth_pulses, round_id)),
                "hit_count": sum(
                    1 for pair in pulse_comparison["pairs"] if pair.get("round_id") == round_id
                ),
                "miss_count": sum(
                    1 for miss in pulse_comparison["misses"] if miss.get("round_id") == round_id
                ),
                "false_alarm_count": sum(
                    1
                    for alarm in pulse_comparison["false_alarms"]
                    if alarm.get("round_id") == round_id
                ),
            }
    for round_result in round_results:
        if not isinstance(round_result.get("detection"), dict):
            continue
        round_id = round_result["round_id"]
        quality = assess_round(
            round_result,
            truth_pulses=_round_truth_pulses(truth_pulses, round_id),
            pulse_comparison=pulse_comparison or {
                "pairs": [],
                "misses": [],
                "false_alarms": [],
            },
            cue_comparison=cue_comparison,
            sample_rate=recording.sample_rate,
            config=config,
        )
        round_result["quality"] = quality

    file_status = "ok"
    errors: list[dict[str, Any]] = []
    if round_error is not None:
        file_status = "partial"
        errors.append({**round_error.as_dict(), "stage": "round_processing"})
    failed_rounds = [
        {
            "round_id": round_result["round_id"],
            "status": "error",
            "reasons": [round_result["error"]],
            "triggering_truth_pulse_ids": [],
            "triggering_interval_ids": [],
        }
        for round_result in round_results
        if round_result.get("status") == "error"
    ] + [
        {
            "round_id": round_result["round_id"],
            "status": "fail",
            "reasons": round_result["quality"]["reasons"],
            "triggering_truth_pulse_ids": round_result["quality"]["triggering_truth_pulse_ids"],
            "triggering_interval_ids": round_result["quality"]["triggering_interval_ids"],
            "max_abs_boundary_bias_samples": round_result["quality"]["max_abs_boundary_bias_samples"],
            "max_abs_boundary_bias_ms": round_result["quality"]["max_abs_boundary_bias_ms"],
        }
        for round_result in round_results
        if isinstance(round_result.get("quality"), dict)
        and round_result["quality"]["status"] == "fail"
    ]
    quality_summary = {
        "pass_count": sum(
            1
            for round_result in round_results
            if isinstance(round_result.get("quality"), dict)
            and round_result["quality"]["status"] == "pass"
        ),
        "fail_count": len(failed_rounds),
        "failed_rounds": failed_rounds,
    }
    if pulse_comparison is not None:
        quality_config = config["quality"]
        if pulse_comparison["recall"] < float(quality_config["min_detection_hit_rate"]):
            file_status = "partial" if file_status == "ok" else file_status
            errors.append(
                {
                    "code": "E3001_DETECTION_HIT_RATE_LOW",
                    "category": "quality",
                    "message": (
                        f"脉冲命中率 {pulse_comparison['recall']:.3f} 低于门限 "
                        f"{float(quality_config['min_detection_hit_rate']):.3f}"
                    ),
                    "exit_code": 0,
                }
            )
        if pulse_comparison["precision"] < float(quality_config["min_detection_precision"]):
            errors.append(
                {
                    "code": "E3002_DETECTION_PRECISION_LOW",
                    "category": "quality",
                    "message": (
                        f"脉冲检测精确率 {pulse_comparison['precision']:.3f} 低于门限 "
                        f"{float(quality_config['min_detection_precision']):.3f}"
                    ),
                    "exit_code": 0,
                }
            )
    recomputed = [item["round_id"] for item in round_results if item.get("was_recomputed")]
    reused = [item["round_id"] for item in round_results if item.get("reused_from_previous_run")]
    result = {
        "file_id": descriptor.get("file_id", recording_path.stem),
        "recording": recording_path.name,
        "recording_path": str(recording_path),
        "turns_path": str(turns_path),
        "truth_path": str(descriptor.get("truth")) if descriptor.get("truth") else None,
        "clean_path": str(clean_path) if clean_path else None,
        "status": file_status,
        "truth_available": truth is not None,
        "audio": {
            "sample_rate": recording.sample_rate,
            "channels": recording.channel_count,
            "total_samples": recording.frame_count,
            "duration_sec": round(recording.frame_count / recording.sample_rate, 6),
            "sha256": audio_sha256,
        },
        "round_manifest": initial_rounds,
        "rounds": round_results,
        "cues": cues,
        "truth_cues": truth_cues,
        "cue_comparison": cue_comparison,
        "pulse_comparison": pulse_comparison,
        "segmentation_diagnostics": segmentation_diagnostics,
        "quality": quality_summary,
        "recomputed_rounds": recomputed,
        "reused_rounds": reused,
        "completed_round_ids": completed_round_ids,
        "errors": errors,
        "parameter_digests": {
            "detector": parameter_group_digest(config, "detector"),
            "repair": repair_digest,
            "segmentation": parameter_group_digest(config, "segmentation"),
            "quality": parameter_group_digest(config, "quality"),
        },
    }
    return {
        "result": result,
        "repaired": repaired,
        "repaired_mono": repaired_mono,
    }


def _first_audio_mismatch(
    left: Recording,
    right: Recording,
) -> dict[str, Any] | None:
    if left.sample_rate != right.sample_rate:
        return {
            "kind": "sample_rate",
            "left": left.sample_rate,
            "right": right.sample_rate,
        }
    if left.channel_count != right.channel_count:
        return {
            "kind": "channel_count",
            "left": left.channel_count,
            "right": right.channel_count,
        }
    frame_count = min(left.frame_count, right.frame_count)
    for channel in range(min(left.channel_count, right.channel_count)):
        left_channel = left.channels[channel]
        right_channel = right.channels[channel]
        for index in range(frame_count):
            if left_channel[index] != right_channel[index]:
                return {
                    "kind": "sample",
                    "channel": channel,
                    "sample_index": index,
                    "left": left_channel[index],
                    "right": right_channel[index],
                }
    if left.frame_count != right.frame_count:
        return {
            "kind": "frame_count",
            "left": left.frame_count,
            "right": right.frame_count,
        }
    return None


def _first_cue_mismatch(
    left_cues: list[dict[str, Any]],
    right_cues: list[dict[str, Any]],
) -> dict[str, Any] | None:
    keys = ("speaker", "start_sample", "end_sample")
    common = min(len(left_cues), len(right_cues))
    for index in range(common):
        left = {key: left_cues[index].get(key) for key in keys}
        right = {key: right_cues[index].get(key) for key in keys}
        if left != right:
            return {
                "kind": "cue",
                "cue_index": index,
                "left": left,
                "right": right,
            }
    if len(left_cues) != len(right_cues):
        return {
            "kind": "cue_count",
            "left_count": len(left_cues),
            "right_count": len(right_cues),
            "cue_index": common,
            "left": left_cues[common] if common < len(left_cues) else None,
            "right": right_cues[common] if common < len(right_cues) else None,
        }
    return None


def verify_incremental_against_full(
    incremental_result: dict[str, Any],
    incremental_repaired: Recording,
    full_result: dict[str, Any],
    full_repaired: Recording,
) -> dict[str, Any]:
    audio_mismatch = _first_audio_mismatch(incremental_repaired, full_repaired)
    cue_mismatch = _first_cue_mismatch(incremental_result["cues"], full_result["cues"])
    round_method_mismatches = []
    full_rounds = {item["round_id"]: item for item in full_result["rounds"]}
    for round_result in incremental_result["rounds"]:
        round_id = round_result["round_id"]
        full_round = full_rounds.get(round_id)
        if not full_round:
            round_method_mismatches.append(
                {"round_id": round_id, "left": "present", "right": "missing"}
            )
            continue
        left_methods = round_result.get("repair", {}).get("selected_methods")
        right_methods = full_round.get("repair", {}).get("selected_methods")
        if left_methods != right_methods:
            round_method_mismatches.append(
                {
                    "round_id": round_id,
                    "kind": "selected_methods",
                    "left": left_methods,
                    "right": right_methods,
                }
            )
    all_equal = audio_mismatch is None and cue_mismatch is None and not round_method_mismatches
    return {
        "all_equal": all_equal,
        "confirmed": (
            "增量复用结果与全量重算结果逐样本、逐字幕条完全一致"
            if all_equal
            else "增量复用结果与全量重算结果存在差异"
        ),
        "audio": {
            "all_equal": audio_mismatch is None,
            "first_mismatch": audio_mismatch,
        },
        "cues": {
            "all_equal": cue_mismatch is None,
            "first_mismatch": cue_mismatch,
        },
        "rounds": {
            "all_equal": not round_method_mismatches,
            "first_mismatch": round_method_mismatches[0] if round_method_mismatches else None,
            "mismatch_count": len(round_method_mismatches),
        },
    }


def exit_code_for_files(files: list[dict[str, Any]]) -> int:
    errors = [
        error
        for file_result in files
        for error in file_result.get("errors", [])
        if error.get("category") in {"parameter", "data"}
    ]
    if any(error.get("category") == "parameter" for error in errors):
        return EXIT_PARAMETER
    if any(error.get("category") == "data" for error in errors):
        return EXIT_DATA
    return EXIT_OK


def process_dataset(
    data_dir: str | Path,
    config: dict[str, Any],
    output_dir: str | Path,
    *,
    previous_result: dict[str, Any] | None = None,
    previous_result_path: Path | None = None,
    verify_full: bool = False,
    explicit_recordings: list[str] | None = None,
    write_outputs: bool = True,
) -> dict[str, Any]:
    from .reporting import write_result_assets

    data_dir = Path(data_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    descriptors = discover_recordings(data_dir, config, explicit_recordings)
    file_results: list[dict[str, Any]] = []
    repaired_recordings: dict[str, Recording] = {}
    for descriptor in descriptors:
        recording_path = Path(descriptor["recording"])
        file_id = descriptor.get("file_id", recording_path.stem)
        previous_file, previous_repaired = _load_previous_file(
            previous_result, previous_result_path, file_id
        )
        previous_audio_sha = (
            previous_file.get("audio", {}).get("sha256")
            if previous_file
            else None
        )
        try:
            computed = compute_recording(
                descriptor,
                config,
                previous_file=previous_file,
                previous_repaired=previous_repaired,
                previous_audio_sha256=previous_audio_sha,
            )
            file_result = computed["result"]
            repaired = computed["repaired"]
            repaired_recordings[file_id] = repaired
            if verify_full:
                full_computed = compute_recording(descriptor, config)
                consistency = verify_incremental_against_full(
                    file_result,
                    repaired,
                    full_computed["result"],
                    full_computed["repaired"],
                )
                file_result["incremental_full_consistency"] = consistency
            file_results.append(file_result)
        except BusinessError as exc:
            file_results.append(
                {
                    "file_id": file_id,
                    "recording": recording_path.name,
                    "recording_path": str(recording_path),
                    "status": "failed",
                    "truth_available": descriptor.get("truth") is not None,
                    "rounds": [],
                    "cues": [],
                    "errors": [{**exc.as_dict(), "stage": "file_processing"}],
                    "recomputed_rounds": [],
                    "reused_rounds": [],
                }
            )
        if write_outputs:
            partial = {
                "schema_version": 1,
                "kind": "incremental" if previous_result else "full",
                "config": config,
                "config_digest": config_digest(config),
                "data_dir": str(data_dir.resolve()),
                "output_dir": str(output_dir.resolve()),
                "previous_result": str(previous_result_path) if previous_result_path else None,
                "files": file_results,
                "partial": True,
            }
            write_result_assets(output_dir, partial, repaired_recordings, config)
    state = {
        "schema_version": 1,
        "kind": "incremental" if previous_result else "full",
        "config": config,
        "config_digest": config_digest(config),
        "data_dir": str(data_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "previous_result": str(previous_result_path) if previous_result_path else None,
        "files": file_results,
        "exit_code": exit_code_for_files(file_results),
        "summary": summarize_files(file_results),
        "partial": False,
    }
    if write_outputs:
        write_result_assets(output_dir, state, repaired_recordings, config)
    return state


def summarize_files(files: list[dict[str, Any]]) -> dict[str, Any]:
    summary = {
        "file_count": len(files),
        "ok_files": 0,
        "failed_files": 0,
        "partial_files": 0,
        "rounds_processed": 0,
        "rounds_reused": 0,
        "rounds_recomputed": 0,
        "failed_rounds": 0,
        "pulse_hits": 0,
        "pulse_misses": 0,
        "pulse_false_alarms": 0,
        "truth_pulses": 0,
        "cues_generated": 0,
        "cue_missing": 0,
        "cue_extra": 0,
        "consistency_confirmed": 0,
        "consistency_failed": 0,
    }
    for file_result in files:
        status = file_result.get("status")
        if status == "ok":
            summary["ok_files"] += 1
        elif status == "partial":
            summary["partial_files"] += 1
        else:
            summary["failed_files"] += 1
        summary["rounds_processed"] += len(
            [item for item in file_result.get("rounds", []) if item.get("detection")]
        )
        summary["rounds_reused"] += len(file_result.get("reused_rounds", []))
        summary["rounds_recomputed"] += len(file_result.get("recomputed_rounds", []))
        summary["failed_rounds"] += int(file_result.get("quality", {}).get("fail_count", 0))
        pulse_comparison = file_result.get("pulse_comparison")
        if pulse_comparison:
            summary["truth_pulses"] += pulse_comparison.get("truth_count", 0)
            summary["pulse_hits"] += pulse_comparison.get("hit_count", 0)
            summary["pulse_misses"] += pulse_comparison.get("miss_count", 0)
            summary["pulse_false_alarms"] += pulse_comparison.get("false_alarm_count", 0)
        summary["cues_generated"] += len(file_result.get("cues", []))
        cue_comparison = file_result.get("cue_comparison")
        if cue_comparison:
            summary["cue_missing"] += cue_comparison.get("missing_count", 0)
            summary["cue_extra"] += cue_comparison.get("extra_count", 0)
        consistency = file_result.get("incremental_full_consistency")
        if consistency:
            if consistency["all_equal"]:
                summary["consistency_confirmed"] += 1
            else:
                summary["consistency_failed"] += 1
    return summary
