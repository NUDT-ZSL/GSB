"""Batch orchestration, validation, incremental dependency closure, and archives."""

from __future__ import annotations

import datetime as _datetime
import json
from pathlib import Path
from typing import Any

from .compare import compare_pair
from .config import (
    ConfigError,
    instrument_band_config,
    load_config,
    split_config,
)
from .features import extract_note_features
from .io_utils import (
    WavReadError,
    estimate_pitch_hz,
    file_sha256,
    find_manifest,
    find_table,
    first_present,
    load_records,
    normalize_variant,
    parse_int,
    read_json,
    read_mono_pcm16,
    resolve_audio_path,
    stable_hash,
    write_csv,
    write_json,
)


SCHEMA_VERSION = 1
STATE_VERSION = 1


class AnalysisError(RuntimeError):
    """A fatal batch-level problem that prevents any useful analysis."""


def _utc_now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat()


def _safe_batch_directory(batch_id: str) -> str:
    cleaned = batch_id.replace("/", "_").replace("\\", "_").strip()
    cleaned = cleaned.replace("..", "_")
    return cleaned or "batch"


def _manifest_int(
    manifest: dict[str, Any], keys: tuple[str, ...], default: int
) -> int:
    value = first_present(manifest, keys)
    if value is None:
        return default
    try:
        return parse_int(value)
    except (TypeError, ValueError) as exc:
        raise AnalysisError(f"manifest {keys[0]} 必须是整数: {exc}") from exc


def _new_error(
    scope: str,
    code: str,
    message: str,
    *,
    note_id: str | None = None,
    pair_id: str | None = None,
    audio_file: str | None = None,
    field: str | None = None,
) -> dict[str, Any]:
    return {
        "scope": scope,
        "code": code,
        "message": message,
        "note_id": note_id,
        "pair_id": pair_id,
        "audio_file": audio_file,
        "field": field,
    }


def _record_note_error(
    note: dict[str, Any], errors: list[dict[str, Any]], code: str, message: str, field: str | None
) -> None:
    error = _new_error(
        "note",
        code,
        message,
        note_id=note.get("note_id"),
        pair_id=note.get("pair_id"),
        audio_file=note.get("audio_file"),
        field=field,
    )
    note.setdefault("errors", []).append(error)
    errors.append(error)


def _record_pair_error(
    pair: dict[str, Any], errors: list[dict[str, Any]], code: str, message: str, field: str | None
) -> None:
    error = _new_error(
        "pair",
        code,
        message,
        note_id=None,
        pair_id=pair.get("pair_id"),
        field=field,
    )
    pair.setdefault("errors", []).append(error)
    errors.append(error)


def _normalize_note_row(
    row: dict[str, Any], row_index: int, batch_dir: Path, audio_dir: Path
) -> dict[str, Any]:
    note_id_value = first_present(row, ("note_id", "id", "note"))
    note_id = str(note_id_value).strip() if note_id_value is not None else ""
    audio_value = first_present(
        row, ("audio_file", "audio", "wav_file", "wav", "file")
    )
    audio_text = str(audio_value).strip() if audio_value is not None else ""
    start_value = first_present(
        row, ("start_sample", "start", "start_sample_index", "begin")
    )
    end_value = first_present(
        row, ("end_sample", "end", "end_sample_index", "finish")
    )
    performer_value = first_present(
        row, ("performer", "performer_id", "player", "musician")
    )
    instrument_value = first_present(row, ("instrument", "instrument_name"))
    pair_value = first_present(row, ("pair_id", "pair", "comparison_id"))
    variant_value = first_present(row, ("variant", "version", "improvement_stage"))

    note: dict[str, Any] = {
        "_row_index": row_index,
        "note_id": note_id,
        "audio_file": audio_text,
        "audio_path": None,
        "start_sample": None,
        "end_sample": None,
        "pitch_hz": None,
        "performer": str(performer_value).strip() if performer_value is not None else "",
        "instrument": (
            str(instrument_value).strip() if instrument_value is not None else ""
        ),
        "pair_id": str(pair_value).strip() if pair_value is not None else "",
        "variant": normalize_variant(variant_value),
        "errors": [],
        "analysis_valid": True,
    }

    if not note_id:
        _record_note_error(
            note, note["errors"], "missing_note_id", "标注缺少 note_id", "note_id"
        )
        note["analysis_valid"] = False
    try:
        note["start_sample"] = parse_int(start_value)
    except (TypeError, ValueError) as exc:
        _record_note_error(
            note,
            note["errors"],
            "invalid_start_sample",
            f"起止采样点 start 无效: {exc}",
            "start_sample",
        )
        note["analysis_valid"] = False
    try:
        note["end_sample"] = parse_int(end_value)
    except (TypeError, ValueError) as exc:
        _record_note_error(
            note,
            note["errors"],
            "invalid_end_sample",
            f"起止采样点 end 无效: {exc}",
            "end_sample",
        )
        note["analysis_valid"] = False
    try:
        pitch, pitch_error = estimate_pitch_hz(row)
        if pitch is None:
            raise ValueError(pitch_error or "音高无效")
        note["pitch_hz"] = pitch
    except (TypeError, ValueError) as exc:
        _record_note_error(
            note,
            note["errors"],
            "invalid_pitch",
            f"音高无效: {exc}",
            "pitch_hz",
        )
        note["analysis_valid"] = False

    if not audio_text:
        _record_note_error(
            note,
            note["errors"],
            "missing_audio_file",
            "标注缺少音频文件",
            "audio_file",
        )
        note["analysis_valid"] = False
    else:
        note["audio_path"] = resolve_audio_path(batch_dir, audio_dir, audio_text)
    if not note["instrument"]:
        _record_note_error(
            note,
            note["errors"],
            "missing_instrument",
            "标注缺少乐器",
            "instrument",
        )
        note["analysis_valid"] = False
    if not note["performer"]:
        _record_note_error(
            note,
            note["errors"],
            "missing_performer",
            "标注缺少演奏者",
            "performer",
        )
    if note["variant"] not in {None, "before", "after"}:
        _record_note_error(
            note,
            note["errors"],
            "invalid_variant",
            f"variant 必须为 before/after，实际为 {note['variant']}",
            "variant",
        )
        note["variant"] = None
    return note


def _normalize_pair_row(row: dict[str, Any], row_index: int) -> dict[str, Any]:
    pair_value = first_present(row, ("pair_id", "pair", "comparison_id"))
    before_value = first_present(
        row, ("before_note_id", "before", "before_id", "original_note_id")
    )
    after_value = first_present(
        row, ("after_note_id", "after", "after_id", "modified_note_id")
    )
    return {
        "_row_index": row_index,
        "pair_id": str(pair_value).strip() if pair_value is not None else "",
        "before_note_id": (
            str(before_value).strip() if before_value is not None else ""
        ),
        "after_note_id": (
            str(after_value).strip() if after_value is not None else ""
        ),
        "errors": [],
    }


def _discover_inputs(
    batch_dir: Path,
) -> tuple[Path, dict[str, Any], Path, Path | None, Path, int, int]:
    manifest_path, manifest = find_manifest(batch_dir)
    notes_path = find_table(
        batch_dir,
        manifest,
        ("notes_file", "notes", "annotation_file", "annotations"),
        ("notes.json", "notes.csv", "annotations.json", "annotations.csv"),
    )
    if notes_path is None:
        raise AnalysisError(f"批次目录缺少 notes.json/notes.csv: {batch_dir}")
    pairs_path = find_table(
        batch_dir,
        manifest,
        ("pairs_file", "pairs", "pairing_file", "comparisons"),
        ("pairs.json", "pairs.csv", "pairing.json", "pairing.csv"),
    )
    sample_rate = _manifest_int(
        manifest, ("expected_sample_rate", "sample_rate", "sample_rate_hz"), 48000
    )
    channels = _manifest_int(
        manifest, ("expected_channels", "channels", "channel_count"), 1
    )
    if sample_rate <= 0:
        raise AnalysisError("expected_sample_rate 必须为正整数")
    if channels <= 0:
        raise AnalysisError("expected_channels 必须为正整数")

    audio_value = first_present(manifest, ("audio_dir", "wav_dir", "audio_root"))
    if audio_value is not None:
        audio_dir = (batch_dir / str(audio_value)).resolve()
    else:
        candidate = batch_dir / "audio"
        audio_dir = candidate.resolve() if candidate.is_dir() else batch_dir
    if not audio_dir.is_dir():
        raise AnalysisError(f"音频目录不存在: {audio_dir}")
    return manifest_path or batch_dir, manifest, notes_path, pairs_path, audio_dir, sample_rate, channels


def _load_audio_cache(
    notes: list[dict[str, Any]],
    sample_rate: int,
    channels: int,
    errors: list[dict[str, Any]],
) -> dict[Path, dict[str, Any]]:
    cache: dict[Path, dict[str, Any]] = {}
    for note in notes:
        path = note.get("audio_path")
        if path is None:
            continue
        if path not in cache:
            entry: dict[str, Any] = {
                "samples": None,
                "metadata": None,
                "digest": None,
                "error": None,
            }
            if not path.is_file():
                entry["error"] = f"音频文件不存在: {path}"
            else:
                try:
                    entry["digest"] = file_sha256(path)
                    samples, metadata = read_mono_pcm16(path, sample_rate, channels)
                    entry["samples"] = samples
                    entry["metadata"] = metadata
                except (OSError, WavReadError) as exc:
                    entry["error"] = str(exc)
            cache[path] = entry
        entry = cache[path]
        if entry["error"]:
            _record_note_error(
                note,
                errors,
                "invalid_audio",
                entry["error"],
                "audio_file",
            )
            note["analysis_valid"] = False
            continue
        metadata = entry["metadata"]
        if note["end_sample"] is not None and note["end_sample"] > metadata["frame_count"]:
            _record_note_error(
                note,
                errors,
                "annotation_out_of_bounds",
                (
                    f"标注区间 [{note['start_sample']}, {note['end_sample']}) "
                    f"越过音频长度 {metadata['frame_count']} 采样点"
                ),
                "end_sample",
            )
            note["analysis_valid"] = False
        if (
            note["start_sample"] is not None
            and note["end_sample"] is not None
            and note["start_sample"] >= note["end_sample"]
        ):
            _record_note_error(
                note,
                errors,
                "invalid_note_interval",
                "起音采样点必须小于结束采样点",
                "start_sample",
            )
            note["analysis_valid"] = False
        if note["start_sample"] is not None and note["start_sample"] < 0:
            _record_note_error(
                note,
                errors,
                "negative_start_sample",
                "起音采样点不能为负数",
                "start_sample",
            )
            note["analysis_valid"] = False
        if (
            note["pitch_hz"] is not None
            and note["pitch_hz"] * 2.0 >= metadata["sample_rate"]
        ):
            _record_note_error(
                note,
                errors,
                "pitch_above_nyquist",
                "标注音高超过奈奎斯特频率",
                "pitch_hz",
            )
            note["analysis_valid"] = False
        note["_audio_digest"] = entry["digest"]
    return cache


def _deduplicate_note_ids(
    notes: list[dict[str, Any]], errors: list[dict[str, Any]]
) -> None:
    counts: dict[str, int] = {}
    for note in notes:
        if note["note_id"]:
            counts[note["note_id"]] = counts.get(note["note_id"], 0) + 1
    for note in notes:
        if note["note_id"] and counts[note["note_id"]] > 1:
            _record_note_error(
                note,
                errors,
                "duplicate_note_id",
                f"note_id 重复: {note['note_id']}",
                "note_id",
            )
            note["analysis_valid"] = False


def _infer_note_pairing(
    notes: list[dict[str, Any]], pairs: list[dict[str, Any]], errors: list[dict[str, Any]]
) -> None:
    notes_by_id = {note["note_id"]: note for note in notes if note["note_id"]}
    for pair in pairs:
        before = notes_by_id.get(pair["before_note_id"])
        after = notes_by_id.get(pair["after_note_id"])
        if before is not None:
            if not before["pair_id"]:
                before["pair_id"] = pair["pair_id"]
            if not before["variant"]:
                before["variant"] = "before"
        if after is not None:
            if not after["pair_id"]:
                after["pair_id"] = pair["pair_id"]
            if not after["variant"]:
                after["variant"] = "after"

    for note in notes:
        if note["variant"] in {"before", "after"}:
            continue
        if not note["pair_id"]:
            continue
        same_pair = [
            candidate
            for candidate in notes
            if candidate["pair_id"] == note["pair_id"]
        ]
        before_candidates = [
            candidate for candidate in same_pair if candidate["variant"] == "before"
        ]
        after_candidates = [
            candidate for candidate in same_pair if candidate["variant"] == "after"
        ]
        if len(before_candidates) == 1 and len(after_candidates) == 1:
            if note is before_candidates[0]:
                note["variant"] = "before"
            elif note is after_candidates[0]:
                note["variant"] = "after"

    for note in notes:
        if not note["pair_id"]:
            _record_note_error(
                note,
                errors,
                "missing_pair_id",
                "标注缺少配对编号",
                "pair_id",
            )
        if not note["variant"]:
            _record_note_error(
                note,
                errors,
                "missing_variant",
                "标注缺少改良前/后 variant",
                "variant",
            )


def _validate_pairing(
    notes: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
    errors: list[dict[str, Any]],
    warnings: list[str],
    pairs_file_found: bool,
) -> dict[str, dict[str, Any]]:
    notes_by_id = {note["note_id"]: note for note in notes if note["note_id"]}
    pair_ids: dict[str, list[dict[str, Any]]] = {}
    for pair in pairs:
        pair_ids.setdefault(pair["pair_id"], []).append(pair)

    if not pairs_file_found:
        warnings.append("未找到配对清单，已按 note.pair_id/variant 推断配对")
        inferred: list[dict[str, Any]] = []
        grouped: dict[str, list[dict[str, Any]]] = {}
        for note in notes:
            if note["pair_id"]:
                grouped.setdefault(note["pair_id"], []).append(note)
        for pair_id, members in sorted(grouped.items()):
            before = [note for note in members if note["variant"] == "before"]
            after = [note for note in members if note["variant"] == "after"]
            if len(before) == 1 and len(after) == 1:
                inferred.append(
                    {
                        "_row_index": len(inferred),
                        "pair_id": pair_id,
                        "before_note_id": before[0]["note_id"],
                        "after_note_id": after[0]["note_id"],
                        "errors": [],
                    }
                )
        pairs.extend(inferred)
        pair_ids = {}
        for pair in pairs:
            pair_ids.setdefault(pair["pair_id"], []).append(pair)

    valid_pairs: dict[str, dict[str, Any]] = {}
    referenced_notes: dict[str, str] = {}
    for pair in pairs:
        pair_id = pair["pair_id"]
        if not pair_id:
            _record_pair_error(
                pair, errors, "missing_pair_id", "配对清单缺少 pair_id", "pair_id"
            )
            continue
        if not pair["before_note_id"] or not pair["after_note_id"]:
            _record_pair_error(
                pair,
                errors,
                "incomplete_pair",
                "配对清单必须同时给出 before_note_id 与 after_note_id",
                "before_note_id",
            )
            continue
        if len(pair_ids.get(pair_id, [])) > 1:
            _record_pair_error(
                pair,
                errors,
                "duplicate_pair_id",
                f"配对编号重复: {pair_id}",
                "pair_id",
            )
            continue
        for role, note_id in (
            ("before", pair["before_note_id"]),
            ("after", pair["after_note_id"]),
        ):
            if note_id in referenced_notes:
                _record_pair_error(
                    pair,
                    errors,
                    "note_reused_in_pairs",
                    f"音符 {note_id} 同时出现在配对 {referenced_notes[note_id]} 与 {pair_id}",
                    f"{role}_note_id",
                )
            referenced_notes[note_id] = pair_id

        before = notes_by_id.get(pair["before_note_id"])
        after = notes_by_id.get(pair["after_note_id"])
        if before is None:
            _record_pair_error(
                pair,
                errors,
                "missing_before_note",
                f"配对 {pair_id} 的改良前音符 {pair['before_note_id']} 不存在",
                "before_note_id",
            )
        if after is None:
            _record_pair_error(
                pair,
                errors,
                "missing_after_note",
                f"配对 {pair_id} 的改良后音符 {pair['after_note_id']} 不存在",
                "after_note_id",
            )
        if before is None or after is None:
            continue
        if before["variant"] != "before":
            _record_pair_error(
                pair,
                errors,
                "before_variant_mismatch",
                f"音符 {before['note_id']} 的 variant 不是 before",
                "before_note_id",
            )
        if after["variant"] != "after":
            _record_pair_error(
                pair,
                errors,
                "after_variant_mismatch",
                f"音符 {after['note_id']} 的 variant 不是 after",
                "after_note_id",
            )
        if before["pair_id"] != pair_id or after["pair_id"] != pair_id:
            _record_pair_error(
                pair,
                errors,
                "pair_id_mismatch",
                "配对清单与音符标注中的 pair_id 不一致",
                "pair_id",
            )
        if before["instrument"].casefold() != after["instrument"].casefold():
            _record_pair_error(
                pair,
                errors,
                "instrument_mismatch",
                "同一配对的乐器不一致",
                "instrument",
            )
        if before["performer"] != after["performer"]:
            _record_pair_error(
                pair,
                errors,
                "performer_mismatch",
                "同一配对必须来自同一演奏者",
                "performer",
            )
        if before["pitch_hz"] is not None and after["pitch_hz"] is not None:
            pitch_tolerance = max(1.0, 0.005 * before["pitch_hz"])
            if abs(before["pitch_hz"] - after["pitch_hz"]) > pitch_tolerance:
                _record_pair_error(
                    pair,
                    errors,
                    "pitch_mismatch",
                    "同一配对必须对应同一音符音高",
                    "pitch_hz",
                )
        if (
            not before["analysis_valid"]
            or not after["analysis_valid"]
            or pair["errors"]
        ):
            continue
        valid_pairs[pair_id] = pair

    notes_by_pair: dict[str, list[dict[str, Any]]] = {}
    for note in notes:
        if note["pair_id"]:
            notes_by_pair.setdefault(note["pair_id"], []).append(note)
    for pair_id, members in notes_by_pair.items():
        matching = pair_ids.get(pair_id, [])
        if not matching:
            for note in members:
                if "missing_pair_entry" not in {
                    error["code"] for error in note.get("errors", [])
                }:
                    _record_note_error(
                        note,
                        errors,
                        "missing_pair_entry",
                        f"配对编号 {pair_id} 未出现在配对清单中",
                        "pair_id",
                    )
            continue
        if len(members) != 2:
            for note in members:
                if "pair_member_count" not in {
                    error["code"] for error in note.get("errors", [])
                }:
                    _record_note_error(
                        note,
                        errors,
                        "pair_member_count",
                        f"配对编号 {pair_id} 应恰有两个音符，实际为 {len(members)} 个",
                        "pair_id",
                    )
        variants = sorted(note["variant"] for note in members if note["variant"])
        if variants != ["after", "before"]:
            for note in members:
                if "pair_variant_structure" not in {
                    error["code"] for error in note.get("errors", [])
                }:
                    _record_note_error(
                        note,
                        errors,
                        "pair_variant_structure",
                        f"配对编号 {pair_id} 必须包含一个 before 与一个 after",
                        "variant",
                    )

    for pair_id, matching in pair_ids.items():
        if len(matching) == 1 and pair_id not in notes_by_pair:
            pair = matching[0]
            _record_pair_error(
                pair,
                errors,
                "orphan_pair",
                f"配对清单中的 {pair_id} 没有对应音符标注",
                "pair_id",
            )
    return valid_pairs


def _note_fingerprint(
    note: dict[str, Any],
    analysis_config_hash: str,
    expected_sample_rate: int,
    expected_channels: int,
) -> str:
    return stable_hash(
        {
            "state_version": STATE_VERSION,
            "analysis_config": analysis_config_hash,
            "expected_sample_rate": expected_sample_rate,
            "expected_channels": expected_channels,
            "note_id": note["note_id"],
            "audio_digest": note.get("_audio_digest"),
            "start_sample": note["start_sample"],
            "end_sample": note["end_sample"],
            "pitch_hz": note["pitch_hz"],
            "instrument": note["instrument"].casefold(),
        }
    )


def _refresh_feature_metadata(
    feature: dict[str, Any], note: dict[str, Any]
) -> dict[str, Any]:
    refreshed = json.loads(json.dumps(feature, ensure_ascii=False))
    refreshed.update(
        {
            "note_id": note["note_id"],
            "audio_file": note["audio_file"],
            "start_sample": int(note["start_sample"]),
            "end_sample": int(note["end_sample"]),
            "pitch_hz": float(note["pitch_hz"]),
            "performer": note["performer"],
            "instrument": note["instrument"],
            "pair_id": note["pair_id"],
            "variant": note["variant"],
        }
    )
    return refreshed


def _feature_row_for_csv(feature: dict[str, Any]) -> dict[str, Any]:
    decay = feature.get("decay_constants", {})
    return {
        "note_id": feature["note_id"],
        "pair_id": feature["pair_id"],
        "variant": feature["variant"],
        "performer": feature["performer"],
        "instrument": feature["instrument"],
        "audio_file": feature["audio_file"],
        "start_sample": feature["start_sample"],
        "end_sample": feature["end_sample"],
        "pitch_hz": feature["pitch_hz"],
        "f0_hz": feature.get("f0_hz"),
        "harmonic_count": feature.get("harmonic_count"),
        "onset_slope_db_per_s": feature.get("onset_slope_db_per_s"),
        "transient_centroid_ms": feature.get("transient_centroid_ms"),
        "rise_time_ms": feature.get("rise_time_ms"),
        "body_resonance_energy_ratio_db": feature.get(
            "body_resonance_energy_ratio_db"
        ),
        "bow_noise_ratio_db": feature.get("bow_noise_ratio_db"),
        "resonance_peak_hz": feature.get("resonance_peak_hz"),
        "resonance_centroid_hz": feature.get("resonance_centroid_hz"),
        "resonance_strength_db": feature.get("resonance_strength_db"),
        "resonance_peak_band_energy_ratio_db": feature.get(
            "resonance_peak_band_energy_ratio_db"
        ),
        "median_decay_time_constant_s": feature.get(
            "median_decay_time_constant_s"
        ),
        "weighted_decay_time_constant_s": feature.get(
            "weighted_decay_time_constant_s"
        ),
        "mean_early_reflection_energy_ratio": feature.get(
            "mean_early_reflection_energy_ratio"
        ),
        "valid_decay_harmonics": decay.get("valid_harmonic_count"),
        "residual_over_limit_harmonics": ";".join(
            str(value) for value in decay.get("residual_over_limit_harmonics", [])
        ),
        "warnings": ";".join(feature.get("warnings", [])),
    }


def _comparison_row_for_csv(comparison: dict[str, Any]) -> dict[str, Any]:
    return {
        "pair_id": comparison["pair_id"],
        "before_note_id": comparison["before_note_id"],
        "after_note_id": comparison["after_note_id"],
        "instrument": comparison["instrument"],
        "performer": comparison["performer"],
        "pitch_hz": comparison["pitch_hz"],
        "significant": comparison["significant"],
        "attribution": comparison["attribution"]["primary"],
        "significant_regions": ";".join(comparison["significant_regions"]),
        "onset_slope_delta_db_per_s": comparison["onset_slope_delta_db_per_s"],
        "transient_centroid_delta_ms": comparison["transient_centroid_delta_ms"],
        "bow_noise_ratio_delta_db": comparison["bow_noise_ratio_delta_db"],
        "body_resonance_energy_delta_db": comparison[
            "body_resonance_energy_delta_db"
        ],
        "resonance_peak_band_energy_delta_db": comparison[
            "resonance_peak_band_energy_delta_db"
        ],
        "resonance_peak_shift_hz": comparison["resonance_peak_shift_hz"],
        "review_items": ";".join(comparison["review_items"]),
    }


def _build_offset_notes(
    comparisons: list[dict[str, Any]], features_by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    offsets: list[dict[str, Any]] = []
    for comparison in comparisons:
        if not comparison["significant"]:
            continue
        for role, note_id in (
            ("before", comparison["before_note_id"]),
            ("after", comparison["after_note_id"]),
        ):
            feature = features_by_id.get(note_id, {})
            offsets.append(
                {
                    "note_id": note_id,
                    "role": role,
                    "pair_id": comparison["pair_id"],
                    "instrument": comparison["instrument"],
                    "performer": comparison["performer"],
                    "audio_file": feature.get("audio_file"),
                    "start_sample": feature.get("start_sample"),
                    "end_sample": feature.get("end_sample"),
                    "pitch_hz": feature.get("pitch_hz"),
                    "attribution": comparison["attribution"]["primary"],
                    "significant_regions": comparison["significant_regions"],
                    "significant_harmonics": comparison[
                        "significant_harmonics"
                    ],
                    "review_items": comparison["review_items"],
                }
            )
    return offsets


def _group_summary(
    features: list[dict[str, Any]],
    comparisons: list[dict[str, Any]],
    key: str,
) -> dict[str, Any]:
    by_value: dict[str, dict[str, Any]] = {}
    for feature in features:
        value = str(feature[key])
        stats = by_value.setdefault(
            value,
            {
                "note_count": 0,
                "paired_note_ids": set(),
                "significant_pairs": 0,
                "significant_note_ids": set(),
                "attribution_distribution": {},
            },
        )
        stats["note_count"] += 1
    for comparison in comparisons:
        value = str(comparison[key])
        stats = by_value.setdefault(
            value,
            {
                "note_count": 0,
                "paired_note_ids": set(),
                "significant_pairs": 0,
                "significant_note_ids": set(),
                "attribution_distribution": {},
            },
        )
        stats["paired_note_ids"].add(comparison["before_note_id"])
        stats["paired_note_ids"].add(comparison["after_note_id"])
        if comparison["significant"]:
            stats["significant_pairs"] += 1
            stats["significant_note_ids"].add(comparison["before_note_id"])
            stats["significant_note_ids"].add(comparison["after_note_id"])
            primary = comparison["attribution"]["primary"]
            distribution = stats["attribution_distribution"]
            distribution[primary] = distribution.get(primary, 0) + 1
    for stats in by_value.values():
        paired_count = len(stats["paired_note_ids"])
        stats["paired_note_count"] = paired_count
        stats["significant_note_count"] = len(stats["significant_note_ids"])
        stats["significant_pair_ratio"] = (
            stats["significant_pairs"] / (paired_count / 2)
            if paired_count
            else 0.0
        )
        stats["significant_note_ratio"] = (
            stats["significant_note_count"] / stats["note_count"]
            if stats["note_count"]
            else 0.0
        )
        stats["paired_note_ids"] = sorted(stats["paired_note_ids"])
        stats["significant_note_ids"] = sorted(stats["significant_note_ids"])
    return by_value


def _build_summary(
    features: list[dict[str, Any]],
    comparisons: list[dict[str, Any]],
    errors: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    features_by_id = {feature["note_id"]: feature for feature in features}
    significant = [comparison for comparison in comparisons if comparison["significant"]]
    attribution_distribution: dict[str, int] = {}
    for comparison in significant:
        primary = comparison["attribution"]["primary"]
        attribution_distribution[primary] = (
            attribution_distribution.get(primary, 0) + 1
        )
    by_instrument = _group_summary(features, comparisons, "instrument")
    by_performer = _group_summary(features, comparisons, "performer")
    anomalies = []
    for comparison in significant:
        positions = {}
        for role, note_id in (
            ("before", comparison["before_note_id"]),
            ("after", comparison["after_note_id"]),
        ):
            feature = features_by_id.get(note_id, {})
            positions[role] = {
                "note_id": note_id,
                "audio_file": feature.get("audio_file"),
                "start_sample": feature.get("start_sample"),
                "end_sample": feature.get("end_sample"),
                "pitch_hz": feature.get("pitch_hz"),
            }
        anomalies.append(
            {
                "pair_id": comparison["pair_id"],
                "note_ids": [
                    comparison["before_note_id"],
                    comparison["after_note_id"],
                ],
                "instrument": comparison["instrument"],
                "performer": comparison["performer"],
                "attribution": comparison["attribution"]["primary"],
                "significant_regions": comparison["significant_regions"],
                "positions": positions,
            }
        )
    review_items: list[str] = []
    if errors:
        review_items.append(f"处理 {len(errors)} 条输入业务错误后继续分析")
    totally_unpaired = [
        note["note_id"]
        for note in features
        if note["pair_id"] and note["note_id"] not in {
            item
            for comparison in comparisons
            for item in (
                comparison["before_note_id"],
                comparison["after_note_id"],
            )
        }
    ]
    if totally_unpaired:
        review_items.append(
            "未形成有效配对的音符: " + ",".join(sorted(set(totally_unpaired)))
        )
    mixed = [
        comparison["pair_id"]
        for comparison in significant
        if comparison["attribution"]["primary"] == "bow+body"
    ]
    if mixed:
        review_items.append(
            "建议控制弓法复录的混合归因配对: " + ",".join(mixed)
        )
    body_pairs = [
        comparison["pair_id"]
        for comparison in significant
        if comparison["attribution"]["body_related"]
    ]
    if body_pairs:
        review_items.append(
            "建议琴体复查的配对: " + ",".join(body_pairs)
        )
    residual_notes = [
        feature["note_id"]
        for feature in features
        if feature.get("decay_constants", {}).get(
            "residual_over_limit_harmonics", []
        )
    ]
    if residual_notes:
        review_items.append(
            "衰减拟合残差超限的音符: " + ",".join(sorted(set(residual_notes)))
        )
    if warnings:
        review_items.extend(warnings)
    return {
        "batch_note_count": len(features),
        "valid_pair_count": len(comparisons),
        "significant_pair_count": len(significant),
        "significant_note_count": len(
            {
                note_id
                for comparison in significant
                for note_id in (
                    comparison["before_note_id"],
                    comparison["after_note_id"],
                )
            }
        ),
        "significant_pair_ratio": (
            len(significant) / len(comparisons) if comparisons else 0.0
        ),
        "error_count": len(errors),
        "attribution_distribution": attribution_distribution,
        "by_instrument": by_instrument,
        "by_performer": by_performer,
        "anomalies": anomalies,
        "suggested_review_items": review_items,
    }


def _load_state(archive_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    path = archive_dir / "archive_state.json"
    if not path.is_file():
        return None, None
    try:
        state = read_json(path)
        if (
            not isinstance(state, dict)
            or state.get("state_version") != STATE_VERSION
            or not isinstance(state.get("notes"), dict)
            or not isinstance(state.get("pairs"), dict)
        ):
            return None, "增量状态版本或结构不兼容，已执行全量分析"
        return state, None
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"增量状态读取失败，已执行全量分析: {exc}"


def _write_archive(
    archive_dir: Path,
    report: dict[str, Any],
    state: dict[str, Any],
) -> None:
    archive_dir.mkdir(parents=True, exist_ok=True)
    features = report["features"]
    comparisons = report["pair_comparisons"]
    offsets = report["offset_notes"]
    write_json(archive_dir / "notes_features.json", {
        "schema_version": SCHEMA_VERSION,
        "batch_id": report["batch_id"],
        "features": features,
    })
    write_json(archive_dir / "pair_differences.json", {
        "schema_version": SCHEMA_VERSION,
        "batch_id": report["batch_id"],
        "pairs": comparisons,
    })
    write_json(archive_dir / "offset_notes.json", {
        "schema_version": SCHEMA_VERSION,
        "batch_id": report["batch_id"],
        "offset_notes": offsets,
    })
    write_json(archive_dir / "batch_summary.json", report["summary"])
    write_json(archive_dir / "run_report.json", report["run_report"])
    write_json(archive_dir / "config_snapshot.json", report["config"])
    write_json(archive_dir / "input_snapshot.json", report["inputs"])
    write_json(archive_dir / "analysis_report.json", report)
    write_json(archive_dir / "archive_state.json", state)
    write_csv(
        archive_dir / "notes_features.csv",
        [_feature_row_for_csv(feature) for feature in features],
        list(_feature_row_for_csv(features[0]).keys())
        if features
        else [
            "note_id",
            "pair_id",
            "variant",
            "performer",
            "instrument",
            "audio_file",
        ],
    )
    write_csv(
        archive_dir / "pair_differences.csv",
        [_comparison_row_for_csv(item) for item in comparisons],
        list(_comparison_row_for_csv(comparisons[0]).keys())
        if comparisons
        else ["pair_id", "before_note_id", "after_note_id"],
    )
    offset_fields = [
        "note_id",
        "role",
        "pair_id",
        "instrument",
        "performer",
        "audio_file",
        "start_sample",
        "end_sample",
        "pitch_hz",
        "attribution",
        "significant_regions",
        "significant_harmonics",
        "review_items",
    ]
    offset_csv_rows = []
    for item in offsets:
        row = dict(item)
        row["significant_regions"] = ";".join(item["significant_regions"])
        row["significant_harmonics"] = ";".join(
            str(value) for value in item["significant_harmonics"]
        )
        row["review_items"] = ";".join(item["review_items"])
        offset_csv_rows.append(row)
    write_csv(archive_dir / "offset_notes.csv", offset_csv_rows, offset_fields)


def run_analysis(
    batch_dir: str | Path,
    output_dir: str | Path = "archives",
    config_path: str | Path | None = None,
    *,
    incremental: bool = True,
    force_full: bool = False,
) -> dict[str, Any]:
    """Run one batch and persist a re-readable archive.

    ``output_dir`` is an archive root; the batch archive is written beneath it
    using the manifest's ``batch_id``.
    """
    batch_path = Path(batch_dir).resolve()
    if not batch_path.is_dir():
        raise AnalysisError(f"批次目录不存在: {batch_path}")
    output_root = Path(output_dir).resolve()
    try:
        manifest_path, manifest, notes_path, pairs_path, audio_dir, sample_rate, channels = (
            _discover_inputs(batch_path)
        )
    except (OSError, json.JSONDecodeError, ConfigError) as exc:
        raise AnalysisError(f"批次输入发现失败: {exc}") from exc

    try:
        config = load_config(config_path, manifest.get("config"))
    except ConfigError as exc:
        raise AnalysisError(f"配置无效: {exc}") from exc
    analysis_config, comparison_config = split_config(config)
    analysis_config_hash = stable_hash(analysis_config)
    comparison_config_hash = stable_hash(comparison_config)

    try:
        note_records = load_records(notes_path, "notes")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise AnalysisError(f"音符标注读取失败: {exc}") from exc
    try:
        pair_records = load_records(pairs_path, "pairs") if pairs_path else []
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise AnalysisError(f"配对清单读取失败: {exc}") from exc

    errors: list[dict[str, Any]] = []
    warnings: list[str] = []
    notes = [
        _normalize_note_row(row, index, batch_path, audio_dir)
        for index, row in enumerate(note_records)
    ]
    pairs = [_normalize_pair_row(row, index) for index, row in enumerate(pair_records)]
    _deduplicate_note_ids(notes, errors)
    _infer_note_pairing(notes, pairs, errors)
    audio_cache = _load_audio_cache(notes, sample_rate, channels, errors)

    valid_pair_map = _validate_pairing(
        notes, pairs, errors, warnings, pairs_file_found=pairs_path is not None
    )
    for note in notes:
        if not note["analysis_valid"]:
            continue
        if (
            note["start_sample"] is None
            or note["end_sample"] is None
            or note["start_sample"] < 0
        ):
            note["analysis_valid"] = False
            continue
        if note["end_sample"] - note["start_sample"] < int(
            float(config["analysis"]["min_note_ms"]) * sample_rate / 1000.0
        ):
            _record_note_error(
                note,
                errors,
                "note_too_short",
                (
                    f"音符长度 {note['end_sample'] - note['start_sample']} 采样点 "
                    f"小于最小分析长度"
                ),
                "end_sample",
            )
            note["analysis_valid"] = False

    batch_id = str(manifest.get("batch_id") or batch_path.name).strip()
    archive_dir = output_root / _safe_batch_directory(batch_id)
    previous_state, state_warning = (None, None)
    if incremental and not force_full:
        previous_state, state_warning = _load_state(archive_dir)
    if state_warning:
        warnings.append(state_warning)
    previous_notes = (
        previous_state.get("notes", {}) if isinstance(previous_state, dict) else {}
    )
    previous_pairs = (
        previous_state.get("pairs", {}) if isinstance(previous_state, dict) else {}
    )

    features: list[dict[str, Any]] = []
    features_by_id: dict[str, dict[str, Any]] = {}
    note_fingerprints: dict[str, str] = {}
    recomputed_notes: list[str] = []
    reused_notes: list[str] = []
    invalidation_reasons: dict[str, str] = {}
    feature_errors: list[dict[str, Any]] = []

    for note in notes:
        if not note["analysis_valid"]:
            continue
        fingerprint = _note_fingerprint(
            note, analysis_config_hash, sample_rate, channels
        )
        note_fingerprints[note["note_id"]] = fingerprint
        cached = previous_notes.get(note["note_id"])
        cached_feature = None
        if (
            isinstance(cached, dict)
            and cached.get("feature_fingerprint") == fingerprint
            and isinstance(cached.get("feature"), dict)
        ):
            cached_feature = cached["feature"]
        if cached_feature is not None:
            feature = _refresh_feature_metadata(cached_feature, note)
            reused_notes.append(note["note_id"])
        else:
            audio_entry = audio_cache.get(note["audio_path"])
            if not audio_entry or audio_entry["samples"] is None:
                _record_note_error(
                    note,
                    errors,
                    "audio_unavailable",
                    "无法取得用于分析的音频采样",
                    "audio_file",
                )
                note["analysis_valid"] = False
                continue
            samples = audio_entry["samples"][
                int(note["start_sample"]) : int(note["end_sample"])
            ]
            band_config = instrument_band_config(config, note["instrument"])
            try:
                feature = extract_note_features(
                    samples,
                    sample_rate,
                    note,
                    band_config,
                    config["analysis"],
                    float(config["tolerances"]["fit_residual_db"]),
                )
            except (ValueError, RuntimeError, FloatingPointError) as exc:
                error = _new_error(
                    "note",
                    "feature_extraction_failed",
                    f"特征提取失败: {exc}",
                    note_id=note["note_id"],
                    pair_id=note["pair_id"],
                    audio_file=note["audio_file"],
                )
                errors.append(error)
                feature_errors.append(error)
                note["analysis_valid"] = False
                invalidation_reasons[note["note_id"]] = "feature_extraction_failed"
                continue
            recomputed_notes.append(note["note_id"])
            if isinstance(cached, dict):
                invalidation_reasons[note["note_id"]] = (
                    "annotation_audio_or_analysis_parameter_changed"
                )
            else:
                invalidation_reasons[note["note_id"]] = "new_note_or_no_cache"
        features.append(feature)
        features_by_id[note["note_id"]] = feature

    comparisons: list[dict[str, Any]] = []
    comparison_by_pair: dict[str, dict[str, Any]] = {}
    recomputed_pairs: list[str] = []
    reused_pairs: list[str] = []
    for pair_id in sorted(valid_pair_map):
        pair = valid_pair_map[pair_id]
        before = features_by_id.get(pair["before_note_id"])
        after = features_by_id.get(pair["after_note_id"])
        if before is None or after is None:
            warnings.append(f"配对 {pair_id} 因音符特征不可用而跳过")
            continue
        pair_fingerprint = stable_hash(
            {
                "state_version": STATE_VERSION,
                "comparison_config": comparison_config_hash,
                "pair_id": pair_id,
                "before_note_id": pair["before_note_id"],
                "after_note_id": pair["after_note_id"],
                "before_feature": note_fingerprints.get(pair["before_note_id"]),
                "after_feature": note_fingerprints.get(pair["after_note_id"]),
                "before_performer": before["performer"],
                "after_performer": after["performer"],
                "before_instrument": before["instrument"],
                "after_instrument": after["instrument"],
            }
        )
        cached = previous_pairs.get(pair_id)
        if (
            isinstance(cached, dict)
            and cached.get("comparison_fingerprint") == pair_fingerprint
            and isinstance(cached.get("comparison"), dict)
            and incremental
            and not force_full
        ):
            comparison = cached["comparison"]
            reused_pairs.append(pair_id)
        else:
            comparison = compare_pair(
                pair, before, after, config["tolerances"]
            )
            recomputed_pairs.append(pair_id)
        comparisons.append(comparison)
        comparison_by_pair[pair_id] = comparison

    features.sort(key=lambda item: (item["pair_id"], item["variant"], item["note_id"]))
    comparisons.sort(key=lambda item: item["pair_id"])
    offsets = _build_offset_notes(comparisons, features_by_id)
    summary = _build_summary(features, comparisons, errors, warnings)
    summary = {
        "batch_id": batch_id,
        "status": "partial" if errors else "ok",
        **summary,
    }
    state_notes = {
        feature["note_id"]: {
            "feature_fingerprint": note_fingerprints[feature["note_id"]],
            "feature": feature,
        }
        for feature in features
    }
    state_pairs = {
        comparison["pair_id"]: {
            "comparison_fingerprint": stable_hash(
                {
                    "comparison_config": comparison_config_hash,
                    "comparison": comparison,
                    "before_feature": note_fingerprints.get(
                        comparison["before_note_id"]
                    ),
                    "after_feature": note_fingerprints.get(
                        comparison["after_note_id"]
                    ),
                }
            ),
            "comparison": comparison,
        }
        for comparison in comparisons
    }
    # Pair cache must match the dependency key used before recalculation.
    for pair_id, pair in valid_pair_map.items():
        comparison = comparison_by_pair.get(pair_id)
        if comparison is None:
            continue
        dependency_key = stable_hash(
            {
                "state_version": STATE_VERSION,
                "comparison_config": comparison_config_hash,
                "pair_id": pair_id,
                "before_note_id": pair["before_note_id"],
                "after_note_id": pair["after_note_id"],
                "before_feature": note_fingerprints.get(pair["before_note_id"]),
                "after_feature": note_fingerprints.get(pair["after_note_id"]),
                "before_performer": features_by_id[pair["before_note_id"]]["performer"],
                "after_performer": features_by_id[pair["after_note_id"]]["performer"],
                "before_instrument": features_by_id[pair["before_note_id"]]["instrument"],
                "after_instrument": features_by_id[pair["after_note_id"]]["instrument"],
            }
        )
        state_pairs[pair_id]["comparison_fingerprint"] = dependency_key

    state = {
        "state_version": STATE_VERSION,
        "batch_id": batch_id,
        "analysis_config_hash": analysis_config_hash,
        "comparison_config_hash": comparison_config_hash,
        "expected_sample_rate": sample_rate,
        "expected_channels": channels,
        "notes": state_notes,
        "pairs": state_pairs,
    }
    status = "partial" if errors else "ok"
    run_report = {
        "status": status,
        "generated_at": _utc_now(),
        "batch_dir": str(batch_path),
        "manifest_file": str(manifest_path),
        "notes_file": str(notes_path),
        "pairs_file": str(pairs_path) if pairs_path else None,
        "audio_dir": str(audio_dir),
        "expected_sample_rate": sample_rate,
        "expected_channels": channels,
        "input_note_rows": len(note_records),
        "input_pair_rows": len(pair_records),
        "analyzed_note_count": len(features),
        "valid_pair_count": len(comparisons),
        "significant_pair_count": summary["significant_pair_count"],
        "significant_pair_ratio": summary["significant_pair_ratio"],
        "attribution_distribution": summary["attribution_distribution"],
        "error_count": len(errors),
        "errors": errors,
        "warnings": warnings,
        "incremental": {
            "enabled": bool(incremental and not force_full),
            "force_full": bool(force_full),
            "reused_notes": sorted(reused_notes),
            "recomputed_notes": sorted(recomputed_notes),
            "reused_pairs": sorted(reused_pairs),
            "recomputed_pairs": sorted(recomputed_pairs),
            "invalidation_reasons": invalidation_reasons,
            "closure_rule": (
                "音符特征依赖音频内容、起止采样点、音高、乐器与分析参数；"
                "配对差值依赖两音符特征指纹与比较参数；汇总只依赖有效配对结果。"
            ),
        },
        "input_error_rows": [
            error for error in errors if error.get("scope") in {"note", "pair"}
        ],
    }
    inputs = {
        "manifest": {
            "path": str(manifest_path),
            "sha256": file_sha256(manifest_path)
            if manifest_path.is_file()
            else None,
        },
        "notes": {"path": str(notes_path), "sha256": file_sha256(notes_path)},
        "pairs": (
            {"path": str(pairs_path), "sha256": file_sha256(pairs_path)}
            if pairs_path and pairs_path.is_file()
            else None
        ),
        "audio": {
            str(path.relative_to(batch_path)) if path.is_relative_to(batch_path) else str(path): {
                "sha256": entry["digest"],
                "error": entry["error"],
            }
            for path, entry in sorted(
                audio_cache.items(), key=lambda item: str(item[0])
            )
        },
    }
    report = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "status": status,
        "archive_dir": str(archive_dir),
        "analyzed_note_count": len(features),
        "valid_pair_count": len(comparisons),
        "significant_pair_count": summary["significant_pair_count"],
        "significant_pair_ratio": summary["significant_pair_ratio"],
        "attribution_distribution": summary["attribution_distribution"],
        "error_count": len(errors),
        "generated_at": _utc_now(),
        "config": config,
        "inputs": inputs,
        "validation": {
            "errors": errors,
            "warnings": warnings,
        },
        "features": features,
        "pair_comparisons": comparisons,
        "offset_notes": offsets,
        "summary": summary,
        "run_report": run_report,
    }
    _write_archive(archive_dir, report, state)
    return {
        "batch_id": batch_id,
        "status": status,
        "archive_dir": str(archive_dir),
        "analyzed_note_count": len(features),
        "valid_pair_count": len(comparisons),
        "significant_pair_count": summary["significant_pair_count"],
        "offset_note_count": len(offsets),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "incremental": run_report["incremental"],
        "summary": summary,
    }


def load_archive(archive_path: str | Path) -> dict[str, Any]:
    """Load a previously written report from an archive or archive root."""
    path = Path(archive_path)
    report_path = path / "analysis_report.json"
    if not report_path.is_file() and path.is_dir():
        candidates = sorted(path.glob("*/analysis_report.json"))
        if len(candidates) == 1:
            report_path = candidates[0]
    if not report_path.is_file():
        raise AnalysisError(f"找不到可读取的批次档案: {archive_path}")
    payload = read_json(report_path)
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        raise AnalysisError(f"批次档案版本不兼容: {report_path}")
    return payload
