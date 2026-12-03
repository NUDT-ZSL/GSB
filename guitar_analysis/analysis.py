"""End-to-end per-note analysis pipeline."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np

from .audio_io import read_wav_mono
from .config import load_config
from .dataset import (
    GuitarDataset,
    REGISTER_NAMES,
    infer_register,
    load_dataset,
)
from .diagnosis import (
    build_feature_record,
    build_consensus_offsets,
    build_guitar_worklist,
    build_reference_profile,
    diagnose_note,
)
from .dsp import (
    amplitude_spectrum,
    average_log_spectrum,
    estimate_f0_autocorrelation,
    estimate_formants,
    harmonic_features,
    make_window,
    split_note_frames,
    spectral_centroid,
)
from .errors import BusinessError


SCHEMA_VERSION = "1.0"


def _skip(
    skipped: list[dict[str, Any]],
    guitar_id: str,
    note_id: str,
    error: BusinessError,
    stage: str,
) -> None:
    item = error.as_dict()
    item.update(
        {
            "guitar_id": guitar_id,
            "note_id": note_id,
            "stage": stage,
        }
    )
    skipped.append(item)


def _valid_note_interval(note: dict[str, Any]) -> tuple[float, float] | None:
    try:
        start = float(note["start_s"])
        end = float(note["end_s"])
    except (KeyError, TypeError, ValueError):
        return None
    if not np.isfinite(start) or not np.isfinite(end) or end <= start:
        return None
    return start, end


def _target_hz(note: dict[str, Any] | None) -> float | None:
    if not note:
        return None
    try:
        value = float(note["target_hz"])
    except (KeyError, TypeError, ValueError):
        return None
    return value if np.isfinite(value) and value > 0 else None


def _register_for_note(note: dict[str, Any], target_hz: float) -> str:
    declared = str(note.get("register", "")).lower()
    if declared in REGISTER_NAMES:
        return declared
    aliases = {
        "low": "low",
        "bass": "low",
        "低": "low",
        "低音区": "low",
        "mid": "mid",
        "middle": "mid",
        "中": "mid",
        "中音区": "mid",
        "high": "high",
        "treble": "high",
        "高": "high",
        "高音区": "high",
    }
    if declared in aliases:
        return aliases[declared]
    return infer_register(target_hz)


def _mark_unstable_frames(
    frames: list[dict[str, Any]],
    jump_threshold_cents: float,
) -> tuple[list[dict[str, Any],], list[dict[str, Any]]]:
    previous_voiced_index: int | None = None
    for index, frame in enumerate(frames):
        frame["unstable"] = False
        if not frame["voiced"] or frame["cents_from_target"] is None:
            previous_voiced_index = None
            continue
        if previous_voiced_index is not None:
            previous = frames[previous_voiced_index]
            jump = abs(
                float(frame["cents_from_target"])
                - float(previous["cents_from_target"])
            )
            frame["frame_jump_cents"] = round(float(jump), 6)
            if jump > jump_threshold_cents:
                frame["unstable"] = True
                previous["unstable"] = True
        else:
            frame["frame_jump_cents"] = None
        previous_voiced_index = index

    segments: list[dict[str, Any]] = []
    start_index: int | None = None
    for index, frame in enumerate(frames):
        if frame["unstable"] and start_index is None:
            start_index = index
        if start_index is not None and (
            not frame["unstable"] or index == len(frames) - 1
        ):
            end_index = index if frame["unstable"] else index - 1
            segments.append(
                {
                    "start_time_s": frames[start_index]["time_s"],
                    "end_time_s": frames[end_index]["time_s"],
                    "start_frame_index": start_index,
                    "end_frame_index": end_index,
                }
            )
            start_index = None
    return frames, segments


def _analyse_note(
    guitar_id: str,
    note: dict[str, Any],
    signal: np.ndarray,
    actual_sample_rate: int,
    annotation_sample_rate: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    note_id = str(note.get("note_id") or "UNNAMED")
    target_hz = _target_hz(note)
    if target_hz is None:
        raise BusinessError(
            "GDA-E001", f"{note_id} 缺少有效的 target_hz 目标音高标注"
        )
    interval = _valid_note_interval(note)
    if interval is None:
        raise BusinessError(
            "GDA-E006", f"{note_id} 的 start_s/end_s 缺失、非有限数或结束早于开始"
        )
    start_s, end_s = interval
    if end_s > len(signal) / actual_sample_rate + 1.0 / actual_sample_rate:
        raise BusinessError(
            "GDA-E006",
            f"{note_id} 的结束时刻 {end_s:.3f}s 超出录音长度 "
            f"{len(signal) / actual_sample_rate:.3f}s",
        )
    if end_s - start_s < float(config["frame"]["hop"]) / actual_sample_rate:
        raise BusinessError("GDA-E006", f"{note_id} 音段短于一个分析帧移")

    frame_length = int(config["frame"]["length"])
    hop = int(config["frame"]["hop"])
    window = make_window(frame_length, str(config["frame"]["window"]))
    frames_raw, rel_times, abs_times = split_note_frames(
        signal, actual_sample_rate, start_s, end_s, frame_length, hop
    )
    if len(frames_raw) == 0:
        raise BusinessError("GDA-E004", f"{note_id} 没有可切出的分析帧")

    frame_rows: list[dict[str, Any]] = []
    spectra: list[np.ndarray] = []
    voiced_spectra: list[np.ndarray] = []
    voiced_indices: list[int] = []
    for frame_index, (frame, rel_time, abs_time) in enumerate(
        zip(frames_raw, rel_times, abs_times)
    ):
        centred = frame - float(np.mean(frame))
        rms = float(np.sqrt(np.mean(centred * centred)))
        spectrum = amplitude_spectrum(frame, actual_sample_rate, window)
        f0_hz, confidence = estimate_f0_autocorrelation(
            frame,
            actual_sample_rate,
            config,
            target_hz,
            spectrum=spectrum,
            window=window,
        )
        voiced = bool(
            f0_hz is not None
            and rms >= float(config["pitch"]["silence_rms"])
            and confidence >= float(config["f0"]["clarity_threshold"])
        )
        cents = (
            1200.0 * np.log2(float(f0_hz) / target_hz)
            if voiced and f0_hz is not None
            else None
        )
        frame_rows.append(
            {
                "frame_index": frame_index,
                "time_s": round(float(abs_time), 6),
                "time_in_note_s": round(float(rel_time), 6),
                "rms": round(rms, 8),
                "f0_hz": round(float(f0_hz), 6) if voiced and f0_hz else None,
                "voiced": voiced,
                "confidence": round(float(confidence), 8),
                "cents_from_target": round(float(cents), 6) if cents is not None else None,
                "unstable": False,
                "frame_jump_cents": None,
            }
        )
        spectra.append(spectrum)
        if voiced:
            voiced_indices.append(frame_index)
            voiced_spectra.append(spectrum)

    if not voiced_indices:
        raise BusinessError("GDA-E004", f"{note_id} 的所有帧均被判为清音")

    jump_threshold = float(note.get("unstable_jump_cents", config["pitch"]["unstable_jump_cents"]))
    frame_rows, unstable_segments = _mark_unstable_frames(frame_rows, jump_threshold)
    stable_indices = [
        index
        for index in voiced_indices
        if not frame_rows[index]["unstable"]
    ]
    analysis_indices = stable_indices if stable_indices else voiced_indices
    analysis_spectra = [spectra[index] for index in analysis_indices]
    stable_frame_rows = [frame_rows[index] for index in analysis_indices]
    f0_values = [
        float(row["f0_hz"]) for row in stable_frame_rows if row["f0_hz"] is not None
    ]
    cents_values = [
        float(row["cents_from_target"])
        for row in stable_frame_rows
        if row["cents_from_target"] is not None
    ]
    if not f0_values:
        raise BusinessError("GDA-E004", f"{note_id} 的稳定浊音帧为空")
    mean_f0 = float(np.mean(f0_values))
    mean_cents = float(np.mean(cents_values))
    median_f0 = float(median(f0_values))

    harmonic_result = harmonic_features(
        analysis_spectra,
        actual_sample_rate,
        median_f0,
        config["harmonics"],
    )
    if not harmonic_result["success"]:
        raise BusinessError(
            "GDA-E007", f"{note_id} 的有效谐波不足，无法拟合谐波衰减斜率"
        )
    if int(harmonic_result["usable_harmonic_count"]) < int(
        config["formants"]["min_harmonics_for_tracking"]
    ):
        raise BusinessError(
            "GDA-E003",
            f"{note_id} 仅有 {harmonic_result['usable_harmonic_count']} 个有效谐波，"
            "不足以支撑三个共振峰的稳定追踪",
        )

    formants = estimate_formants(
        average_log_spectrum(analysis_spectra),
        actual_sample_rate,
        config["formants"],
        f0_hz=median_f0,
    )
    if formants is None:
        raise BusinessError(
            "GDA-E003", f"{note_id} 在 {config['formants']['grid_step_hz']} Hz "
            "频率刻度上未能追踪到三个独立共振峰"
        )

    mean_spectrum = np.mean(np.vstack(analysis_spectra), axis=0)
    harmonic_result["spectral_centroid_hz"] = round(
        spectral_centroid(mean_spectrum, actual_sample_rate), 6
    )
    harmonic_result["harmonic_centroid_hz"] = harmonic_result[
        "brightness_spectral_centroid_hz"
    ]
    harmonic_result["brightness_index"] = round(
        float(harmonic_result["harmonic_centroid_hz"]) / max(mean_f0, 1.0), 6
    )

    register = _register_for_note(note, target_hz)
    return {
        "note_id": note_id,
        "register": register,
        "register_label": REGISTER_NAMES[register],
        "target_hz": round(target_hz, 6),
        "start_s": round(start_s, 6),
        "end_s": round(end_s, 6),
        "sample_rate": actual_sample_rate,
        "declared_sample_rate": annotation_sample_rate,
        "frame_parameters": {
            "length": frame_length,
            "hop": hop,
            "window": config["frame"]["window"],
            "f0_method": "autocorrelation+parabolic",
        },
        "frame_count": len(frame_rows),
        "voiced_frame_count": len(voiced_indices),
        "stable_frame_count": len(analysis_indices),
        "unstable_jump_threshold_cents": jump_threshold,
        "unstable_segments": unstable_segments,
        "frames": frame_rows,
        "pitch": {
            "mean_f0_hz": round(mean_f0, 6),
            "median_f0_hz": round(median_f0, 6),
            "mean_cents_from_target": round(mean_cents, 6),
            "median_cents_from_target": round(float(median(cents_values)), 6),
            "std_cents": round(float(np.std(cents_values)), 6),
            "min_cents": round(float(np.min(cents_values)), 6),
            "max_cents": round(float(np.max(cents_values)), 6),
        },
        "harmonics": harmonic_result,
        "harmonic_envelope": harmonic_result,
        "formants": formants,
        "formant_tracking": {
            "method": "cepstral-lifter+peak-pick",
            "grid_min_hz": config["formants"]["grid_min_hz"],
            "grid_max_hz": config["formants"]["grid_max_hz"],
            "grid_step_hz": config["formants"]["grid_step_hz"],
            "lifter_ms": config["formants"]["lifter_ms"],
        },
        "brightness": {
            "harmonic_centroid_hz": harmonic_result["harmonic_centroid_hz"],
            "spectral_centroid_hz": harmonic_result["spectral_centroid_hz"],
            "brightness_index": harmonic_result["brightness_index"],
        },
        "success": True,
    }


def _analyse_guitar(
    dataset: GuitarDataset,
    guitar_id: str,
    config: dict[str, Any],
    reference_profile: dict[str, Any] | None,
    skipped: list[dict[str, Any]],
) -> dict[str, Any]:
    record = dataset.records.get(guitar_id)
    if not record:
        _skip(
            skipped,
            guitar_id,
            "ALL",
            BusinessError("GDA-E008", f"没有 {guitar_id} 的尺寸与材料记录"),
            "dataset",
        )
        return {"guitar_id": guitar_id, "success": False, "notes": []}
    annotation = dataset.annotations.get(guitar_id)
    if not annotation:
        _skip(
            skipped,
            guitar_id,
            "ALL",
            BusinessError(
                "GDA-E001",
                f"没有找到 {guitar_id} 的逐音标注文件 "
                f"({record.get('annotation')})",
            ),
            "annotation",
        )
        return {
            "guitar_id": guitar_id,
            "success": False,
            "record": record,
            "notes": [],
        }

    recording_path = dataset.recording_path(guitar_id, annotation)
    if recording_path is None:
        _skip(
            skipped,
            guitar_id,
            "ALL",
            BusinessError("GDA-E005", f"{guitar_id} 未声明录音文件"),
            "audio",
        )
        return {"guitar_id": guitar_id, "success": False, "notes": []}
    try:
        signal, actual_sample_rate = read_wav_mono(recording_path)
    except BusinessError as error:
        _skip(skipped, guitar_id, "ALL", error, "audio")
        return {
            "guitar_id": guitar_id,
            "success": False,
            "record": record,
            "notes": [],
        }

    reference_record = dataset.reference_record(guitar_id)
    feature_record = build_feature_record(record, reference_record)
    if reference_profile is None:
        reference_profile = build_reference_profile(None)

    notes_in_annotation = annotation.get("notes")
    if not isinstance(notes_in_annotation, list):
        _skip(
            skipped,
            guitar_id,
            "ALL",
            BusinessError("GDA-E001", f"{guitar_id} 标注文件缺少 notes 数组"),
            "annotation",
        )
        return {
            "guitar_id": guitar_id,
            "success": False,
            "record": record,
            "feature_record": feature_record,
            "notes": [],
        }

    declared_global = annotation.get("declared_sample_rate")
    results: list[dict[str, Any]] = []
    for note_index, note in enumerate(notes_in_annotation):
        note_id = str(
            note.get("note_id", f"note-{note_index + 1}")
            if isinstance(note, dict)
            else f"note-{note_index + 1}"
        )
        if not isinstance(note, dict):
            _skip(
                skipped,
                guitar_id,
                note_id,
                BusinessError("GDA-E001", "标注条目不是 JSON 对象"),
                "note",
            )
            continue
        declared = note.get("declared_sample_rate", declared_global)
        try:
            annotation_sample_rate = int(declared)
        except (TypeError, ValueError):
            _skip(
                skipped,
                guitar_id,
                note_id,
                BusinessError("GDA-E002", f"{note_id} 未声明有效采样率"),
                "sample_rate",
            )
            continue
        if annotation_sample_rate != actual_sample_rate:
            _skip(
                skipped,
                guitar_id,
                note_id,
                BusinessError(
                    "GDA-E002",
                    f"{note_id} 声明 {annotation_sample_rate} Hz，"
                    f"录音头实际 {actual_sample_rate} Hz",
                ),
                "sample_rate",
            )
            continue
        try:
            note_result = _analyse_note(
                guitar_id,
                note,
                signal,
                actual_sample_rate,
                annotation_sample_rate,
                config,
            )
        except BusinessError as error:
            _skip(skipped, guitar_id, note_id, error, "note")
            continue

        results.append(note_result)

    consensus = build_consensus_offsets(results, reference_profile, config)
    for note_result in results:
        if record.get("role") == "reference":
            note_result["diagnosis"] = {
                "status": "reference",
                "label": "基准样本",
                "formant_offsets": [],
                "offsets_summary": {},
                "evidence": [],
                "carving_score": 0.0,
                "material_score": 0.0,
                "contribution": {
                    "carving_pct_range": [0.0, 0.0],
                    "material_pct_range": [0.0, 0.0],
                },
                "consensus_formant_offsets": consensus,
            }
            note_result["suggestions"] = []
        else:
            diagnosis_and_suggestions = diagnose_note(
                note_result,
                feature_record,
                reference_profile,
                config,
                consensus=consensus,
            )
            note_result.update(diagnosis_and_suggestions)

    register_reports: dict[str, Any] = {}
    for register in ("low", "mid", "high"):
        register_notes = [note for note in results if note["register"] == register]
        statuses = Counter(note["diagnosis"]["status"] for note in register_notes)
        register_reports[register] = {
            "register": register,
            "register_label": REGISTER_NAMES[register],
            "note_count": len(register_notes),
            "status_counts": dict(sorted(statuses.items())),
            "mean_pitch_cents": (
                round(
                    float(
                        np.mean(
                            [
                                note["pitch"]["mean_cents_from_target"]
                                for note in register_notes
                            ]
                        )
                    ),
                    6,
                )
            if register_notes
            else None
            ),
            "notes": [
                {
                    "note_id": note["note_id"],
                    "target_hz": note["target_hz"],
                    "mean_cents_from_target": note["pitch"]["mean_cents_from_target"],
                    "formants_hz": [
                        formant["frequency_hz"] for formant in note["formants"]
                    ],
                    "diagnosis_status": note["diagnosis"]["status"],
                    "diagnosis_label": note["diagnosis"]["label"],
                }
                for note in register_notes
            ],
        }

    worklist = build_guitar_worklist(results)
    statuses = Counter(note["diagnosis"]["status"] for note in results)
    return {
        "guitar_id": guitar_id,
        "model": record.get("model"),
        "role": record.get("role", "sample"),
        "success": bool(results),
        "record": record,
        "feature_record": feature_record,
        "recording": str(recording_path),
        "sample_rate": actual_sample_rate,
        "notes": results,
        "registers": register_reports,
        "status_counts": dict(sorted(statuses.items())),
        "worklist": worklist,
    }


def run_analysis(
    data_dir: Path | str,
    config_path: Path | str | None = None,
    truth_dir: Path | str | None = None,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    config = load_config(Path(config_path) if config_path else data_path / "config.json")
    dataset = load_dataset(
        data_path,
        Path(truth_dir) if truth_dir else None,
    )
    skipped: list[dict[str, Any]] = []

    reference_id = dataset.reference_model_id
    if not reference_id:
        for guitar_id, record in dataset.records.items():
            if record.get("role") == "reference":
                reference_id = guitar_id
                break
    reference_result: dict[str, Any] | None = None
    if reference_id:
        reference_result = _analyse_guitar(
            dataset,
            reference_id,
            config,
            build_reference_profile(None),
            skipped,
        )
    reference_profile = build_reference_profile(reference_result)

    guitar_results: list[dict[str, Any]] = []
    for guitar_id in dataset.records.keys():
        if guitar_id == reference_id:
            if reference_result is not None:
                guitar_results.append(reference_result)
            continue
        guitar_results.append(
            _analyse_guitar(
                dataset,
                guitar_id,
                config,
                reference_profile,
                skipped,
            )
        )

    skipped_sorted = sorted(
        skipped,
        key=lambda item: (
            item["guitar_id"],
            item["note_id"],
            item["code"],
            item["detail"],
        ),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "analysis_parameters": config,
        "reference_profile": reference_profile,
        "guitars": guitar_results,
        "skipped_notes": skipped_sorted,
        "summary": {
            "guitar_count": len(guitar_results),
            "analysed_note_count": sum(
                len(guitar.get("notes", [])) for guitar in guitar_results
            ),
            "skipped_note_count": len(skipped_sorted),
            "status_counts": dict(
                sorted(
                    Counter(
                        note["diagnosis"]["status"]
                        for guitar in guitar_results
                        for note in guitar.get("notes", [])
                    ).items()
                )
            ),
        },
    }
