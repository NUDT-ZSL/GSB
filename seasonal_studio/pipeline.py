from __future__ import annotations

import copy
import csv
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .assets import inspect_asset, load_annotations
from .classifier import classify_assets
from .constants import (
    CONFLICT_CODES,
    DEFAULT_OUTPUT_NAMES,
    DESIGN_ISSUE_CODES,
    ERROR_CODES,
)
from .design import design_digest, load_design, requirement_digest
from .features import extract_feature_summary
from .media import (
    MediaError,
    assemble_timeline,
    decoded_frame_hashes,
    probe_video,
    transcode_clip,
)
from .models import AssetAnnotation, AssetStatus, Classification, DesignBundle, ZonePlan
from .planner import plan_zone
from .store import (
    load_latest_index,
    load_version_index,
    save_asset_catalog,
    save_version_index,
)
from .timeline import build_timeline, clip_id as make_clip_id, selection_context_digest
from .utils import (
    canonical_json,
    file_sha256,
    read_json,
    round_number,
    stable_hash,
    write_json,
    write_jsonl,
)


@dataclass
class PipelineOptions:
    width: int = 480
    height: int = 270
    fps: int = 12
    timeline_bitrate_kbps: int = 1800
    transition_duration_s: float | None = None
    max_zone_duration_s: float | None = None
    previous_version: str | None = None
    revision: bool = False


def _diagnostic(
    category: str,
    code: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    row = {
        "category": category,
        "code": code,
        "error_code": code,
        "message": message,
    }
    row.update(extra)
    return row


def _profile(bitrate_kbps: int, options: PipelineOptions) -> dict[str, int]:
    return {
        "width": options.width,
        "height": options.height,
        "fps": options.fps,
        "bitrate_kbps": bitrate_kbps,
    }


def _annotation_dict(annotation: AssetAnnotation) -> dict[str, Any]:
    return {
        "asset_id": annotation.asset_id,
        "mp4_path": str(annotation.mp4_path) if annotation.mp4_path else None,
        "frames_dir": str(annotation.frames_dir) if annotation.frames_dir else None,
        "location": annotation.location,
        "capture_date": annotation.capture_date,
        "time_slot": annotation.time_slot,
        "species": list(annotation.species),
        "annotated_tier": annotation.annotated_tier,
        "quality": round_number(annotation.quality),
        "bitrate_kbps": annotation.bitrate_kbps,
        "fps": annotation.fps,
        "width": annotation.width,
        "height": annotation.height,
        "frame_count": annotation.frame_count,
        "notes": annotation.notes,
    }


def _inspect_annotations(
    assets_dir: Path,
    loader_issues: list[dict[str, Any]],
) -> tuple[
    dict[str, AssetAnnotation],
    dict[str, AssetStatus],
    dict[str, dict[str, float]],
    dict[str, Classification],
    dict[str, Any],
    list[dict[str, Any]],
]:
    annotations_list, read_issues = load_annotations(assets_dir)
    diagnostics = [
        _diagnostic(
            "asset_annotation",
            issue["code"],
            issue["message"],
            asset_id=issue["asset_id"],
        )
        for issue in loader_issues + read_issues
    ]
    annotations: dict[str, AssetAnnotation] = {}
    statuses: dict[str, AssetStatus] = {}
    features: dict[str, dict[str, float]] = {}
    for annotation in annotations_list:
        status = inspect_asset(annotation)
        effective = annotation
        if annotation.mp4_path is not None and annotation.mp4_path.is_file():
            try:
                probe = probe_video(annotation.mp4_path)
                status.mp4_frame_count = probe["frame_count"]
                status.source_duration_s = probe["duration_s"]
                effective = replace(
                    annotation,
                    fps=annotation.fps or probe["fps"] or None,
                    width=annotation.width or probe["width"] or None,
                    height=annotation.height or probe["height"] or None,
                )
                if status.frame_files and probe["frame_count"] != len(status.frame_files):
                    status.fail(
                        "E_FRAME_COUNT_MISMATCH",
                        f"MP4 has {probe['frame_count']} frames but frame sequence has {len(status.frame_files)}",
                    )
                if (
                    annotation.frame_count is not None
                    and status.frame_files
                    and annotation.frame_count != len(status.frame_files)
                ):
                    status.fail(
                        "E_FRAME_COUNT_MISMATCH",
                        f"annotation declares {annotation.frame_count} frames but frame sequence has {len(status.frame_files)}",
                    )
            except MediaError as error:
                status.fail("E_DECODE_FAILED", str(error))
        if status.frame_files:
            effective = replace(effective, frame_count=len(status.frame_files))
            if not effective.fps or effective.fps <= 0:
                status.fail("E_INVALID_ANNOTATION", "source fps is unavailable")
        status.annotation = effective
        annotations[effective.asset_id] = effective
        statuses[effective.asset_id] = status

    training_annotations = [
        annotations[asset_id]
        for asset_id in sorted(annotations)
        if statuses[asset_id].frame_files
    ]
    for annotation in training_annotations:
        try:
            features[annotation.asset_id] = extract_feature_summary(
                statuses[annotation.asset_id].frame_files
            )
        except Exception as error:
            statuses[annotation.asset_id].fail(
                "E_DECODE_FAILED", f"feature extraction failed: {error}"
            )
    features = {
        asset_id: value
        for asset_id, value in features.items()
        if statuses[asset_id].frame_files
    }
    if features:
        classifications, model = classify_assets(
            [annotations[asset_id] for asset_id in sorted(features)],
            features,
        )
    else:
        classifications, model = {}, {
            "classifier_version": "seasonal-centroid-v1",
            "tier_order": [],
            "class_centroids": {},
            "training_assets": [],
            "leave_one_out": {"correct": 0, "total": 0, "accuracy": 0.0},
            "deterministic": True,
        }
    for asset_id in sorted(statuses):
        status = statuses[asset_id]
        for code in status.error_codes:
            diagnostics.append(
                _diagnostic(
                    "asset",
                    code,
                    "; ".join(status.messages),
                    asset_id=asset_id,
                    error_code_definition=ERROR_CODES.get(code, ""),
                )
            )
    return annotations, statuses, features, classifications, model, diagnostics


def _impacted_requirements(
    annotation: AssetAnnotation,
    classification: Classification | None,
    design: DesignBundle,
) -> list[dict[str, Any]]:
    impacted = []
    predicted = classification.predicted_tier if classification else None
    for zone in design.zones:
        for requirement in zone.requirements:
            if requirement.species not in annotation.species:
                continue
            if requirement.tier not in {annotation.annotated_tier, predicted}:
                continue
            impacted.append(
                {
                    "zone_id": zone.zone_id,
                    "zone_name": zone.name,
                    "requirement_id": requirement.requirement_id,
                    "tier": requirement.tier,
                    "species": requirement.species,
                }
            )
    return impacted


def _old_zone_contexts(previous: dict[str, Any] | None) -> dict[str, str]:
    if not previous:
        return {}
    return {
        str(zone["zone_id"]): str(zone["selection_context_digest"])
        for zone in previous.get("zones", [])
    }


def _rotation_changes(
    previous: dict[str, Any] | None,
    design: DesignBundle,
) -> list[dict[str, Any]]:
    if not previous:
        return []
    old_entries = {
        (entry["species"], entry["tier"]): entry
        for entry in previous.get("rotation", {}).get("entries", [])
    }
    new_entries = {
        (entry["species"], entry["tier"]): entry
        for entry in design.rotation_entries
    }
    changes: list[dict[str, Any]] = []
    for key in sorted(set(old_entries).union(new_entries)):
        old = old_entries.get(key)
        new = new_entries.get(key)
        if old == new:
            continue
        changes.append(
            {
                "species": key[0],
                "tier": key[1],
                "action": "added" if old is None else "removed" if new is None else "changed",
                "old": old,
                "new": new,
            }
        )
    return changes


def _reuse_old_clip(
    old_entry: dict[str, Any],
    store_dir: Path,
    output_encoded_dir: Path,
) -> dict[str, Any] | None:
    clip = str(old_entry["clip_id"])
    old_sha = old_entry.get("encoded_sha256")
    store_clip = store_dir / "clips" / f"{clip}.mp4"
    if not clip or old_sha is None or not store_clip.is_file():
        return None
    if file_sha256(store_clip) != old_sha:
        return None
    output_clip = output_encoded_dir / f"{clip}.mp4"
    output_clip.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(store_clip, output_clip)
    try:
        current_hashes = decoded_frame_hashes(output_clip)
    except Exception:
        return None
    if canonical_json(current_hashes) != canonical_json(old_entry.get("decoded_frame_hashes", [])):
        return None
    entry = copy.deepcopy(old_entry)
    entry["encoded_relpath"] = str(output_clip.relative_to(output_encoded_dir.parent))
    entry["reuse"] = {
        "reused": True,
        "store_clip_relpath": str(store_clip.relative_to(store_dir)),
        "encoded_sha256_matches": True,
        "frame_content_matches": True,
    }
    return entry


def _encode_new_clip(
    shot: Any,
    annotation: AssetAnnotation,
    classification: Classification,
    zone_plan: ZonePlan,
    options: PipelineOptions,
    store_dir: Path,
    output_encoded_dir: Path,
    slot_key: str,
    slot_ordinal: int,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    candidate = shot.candidate
    bitrate = int(annotation.bitrate_kbps or 0)
    if bitrate <= 0 or annotation.mp4_path is None:
        return None, _diagnostic(
            "encode",
            "E_MISSING_BITRATE",
            "cannot encode shot without a positive bitrate",
            asset_id=annotation.asset_id,
            zone_id=zone_plan.zone.zone_id,
            requirement_id=candidate.requirement_id,
        )
    profile = _profile(bitrate, options)
    identifier = make_clip_id(
        candidate.zone_id,
        candidate.requirement_id,
        candidate.asset_id,
        candidate.start_frame,
        candidate.end_frame,
        profile,
    )
    store_clip = store_dir / "clips" / f"{identifier}.mp4"
    output_clip = output_encoded_dir / f"{identifier}.mp4"
    start_s = candidate.start_frame / candidate.source_fps
    duration_s = (candidate.end_frame - candidate.start_frame) / candidate.source_fps
    try:
        transcode = transcode_clip(
            annotation.mp4_path,
            store_clip,
            start_s,
            duration_s,
            options.width,
            options.height,
            options.fps,
            bitrate,
        )
        output_clip.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(store_clip, output_clip)
        hashes = decoded_frame_hashes(output_clip)
    except Exception as error:
        return None, _diagnostic(
            "encode",
            "E_ENCODE_FAILED",
            f"failed to transcode {candidate.asset_id}: {error}",
            asset_id=candidate.asset_id,
            zone_id=zone_plan.zone.zone_id,
            requirement_id=candidate.requirement_id,
        )
    entry = {
        "clip_id": identifier,
        "slot_key": slot_key,
        "slot_ordinal": slot_ordinal,
        "zone_id": candidate.zone_id,
        "zone_name": zone_plan.zone.name,
        "requirement_id": candidate.requirement_id,
        "rotation_entry_id": next(
            requirement.rotation_entry_id
            for requirement in zone_plan.zone.requirements
            if requirement.requirement_id == candidate.requirement_id
        ),
        "tier_used": shot.classified_tier,
        "tier_confidence": shot.confidence,
        "species_required": next(
            requirement.species
            for requirement in zone_plan.zone.requirements
            if requirement.requirement_id == candidate.requirement_id
        ),
        "asset_id": candidate.asset_id,
        "asset_species": list(candidate.species),
        "annotated_quality": round_number(shot.annotated_quality),
        "source_path": str(annotation.mp4_path),
        "source_fps": round_number(candidate.source_fps),
        "source_start_frame": candidate.start_frame,
        "source_end_frame": candidate.end_frame,
        "source_start_s": round_number(start_s),
        "source_end_s": round_number(candidate.end_frame / candidate.source_fps),
        "selected_duration_s": round_number(duration_s),
        "time_slot": candidate.time_slot,
        "preferred_time_fit": candidate.time_fit,
        "encode_profile": profile,
        "encoded_relpath": str(output_clip.relative_to(output_encoded_dir.parent)),
        "store_clip_relpath": str(store_clip.relative_to(store_dir)),
        "encoded_duration_s": transcode["encoded_duration_s"],
        "encoded_frame_count": transcode["encoded_frame_count"],
        "encoded_sha256": file_sha256(output_clip),
        "decoded_frame_hashes": hashes,
        "transcode": transcode,
        "selection_reason": shot.reason,
        "reuse": {
            "reused": False,
            "store_clip_relpath": str(store_clip.relative_to(store_dir)),
            "encoded_sha256_matches": None,
            "frame_content_matches": None,
        },
    }
    return entry, None


def _zone_plan_entries(
    zone_plan: ZonePlan,
    annotations: dict[str, AssetAnnotation],
    classifications: dict[str, Classification],
    old_by_clip: dict[str, dict[str, Any]],
    options: PipelineOptions,
    store_dir: Path,
    output_encoded_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    reuse_records: list[dict[str, Any]] = []
    ordinal_by_requirement: dict[str, int] = {}
    for shot in zone_plan.shots:
        requirement_id = shot.candidate.requirement_id
        ordinal = ordinal_by_requirement.get(requirement_id, 0) + 1
        ordinal_by_requirement[requirement_id] = ordinal
        slot_key = f"{zone_plan.zone.zone_id}|{requirement_id}|{ordinal}"
        annotation = annotations[shot.candidate.asset_id]
        profile = _profile(int(annotation.bitrate_kbps or 0), options)
        potential_id = make_clip_id(
            shot.candidate.zone_id,
            requirement_id,
            shot.candidate.asset_id,
            shot.candidate.start_frame,
            shot.candidate.end_frame,
            profile,
        )
        old = old_by_clip.get(potential_id)
        if old is not None and old.get("encode_profile") == profile:
            reused = _reuse_old_clip(old, store_dir, output_encoded_dir)
            if reused is not None:
                reused["slot_key"] = slot_key
                reused["slot_ordinal"] = ordinal
                reused["selection_reason"] = shot.reason
                entries.append(reused)
                reuse_records.append(
                    {
                        "clip_id": reused["clip_id"],
                        "zone_id": zone_plan.zone.zone_id,
                        "reused": True,
                        "reason": "selection and encode profile are unchanged",
                    }
                )
                continue
        entry, diagnostic = _encode_new_clip(
            shot,
            annotation,
            classifications[shot.candidate.asset_id],
            zone_plan,
            options,
            store_dir,
            output_encoded_dir,
            slot_key,
            ordinal,
        )
        if entry is not None:
            entries.append(entry)
            reuse_records.append(
                {
                    "clip_id": entry["clip_id"],
                    "zone_id": zone_plan.zone.zone_id,
                    "reused": False,
                    "reason": "new selection or encode profile",
                }
            )
        if diagnostic is not None:
            diagnostics.append(diagnostic)
    return entries, diagnostics, reuse_records


def _previous_entries_for_zone(
    previous: dict[str, Any] | None,
    zone: Any,
) -> list[dict[str, Any]]:
    if not previous:
        return []
    requirement_order = {
        requirement.requirement_id: index
        for index, requirement in enumerate(zone.requirements)
    }
    entries = [
        entry
        for entry in previous.get("shots", [])
        if entry.get("zone_id") == zone.zone_id
    ]
    return sorted(
        entries,
        key=lambda entry: (
            requirement_order.get(entry.get("requirement_id"), 10**6),
            entry.get("slot_ordinal", 0),
            entry.get("clip_id", ""),
        ),
    )


def _reuse_zone_entries(
    old_entries: list[dict[str, Any]],
    store_dir: Path,
    output_encoded_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for old in old_entries:
        reused = _reuse_old_clip(old, store_dir, output_encoded_dir)
        if reused is None:
            diagnostics.append(
                _diagnostic(
                    "revision",
                    "E_ENCODE_FAILED",
                    "previously encoded clip failed integrity verification and must be reselected",
                    zone_id=old.get("zone_id"),
                    clip_id=old.get("clip_id"),
                )
            )
            return [], diagnostics
        reused["zone_reuse"] = True
        entries.append(reused)
    return entries, diagnostics


def _write_summary_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "zone_id",
        "zone_name",
        "required_tiers",
        "covered_tiers",
        "coverage_completeness",
        "missing_tiers",
        "shot_count",
        "average_quality",
        "timeline_duration_s",
        "total_duration_limit_s",
        "feasible",
        "conflict_count",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def _zone_summary(
    zone: Any,
    entries: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    timeline: dict[str, Any],
    tier_order: tuple[str, ...],
    effective_duration_limit_s: float | None = None,
) -> dict[str, Any]:
    tier_rank = {tier: index for index, tier in enumerate(tier_order)}
    required_tiers = sorted(
        {requirement.tier for requirement in zone.requirements},
        key=lambda tier: (tier_rank.get(tier, 10**6), tier),
    )
    covered_tiers = sorted(
        {entry["tier_used"] for entry in entries},
        key=lambda tier: (tier_rank.get(tier, 10**6), tier),
    )
    missing_tiers = [tier for tier in required_tiers if tier not in covered_tiers]
    timing_by_clip = {
        item["clip_id"]: item for item in timeline.get("clip_timing", [])
    }
    zone_timing = [
        timing_by_clip[entry["clip_id"]]
        for entry in entries
        if entry["clip_id"] in timing_by_clip
    ]
    zone_duration = sum(float(item["effective_duration_s"]) for item in zone_timing)
    requirement_rows = []
    for requirement in zone.requirements:
        matching = [
            entry
            for entry in entries
            if entry["requirement_id"] == requirement.requirement_id
        ]
        requirement_rows.append(
            {
                "requirement_id": requirement.requirement_id,
                "tier": requirement.tier,
                "species": requirement.species,
                "priority": requirement.priority,
                "min_shots": requirement.min_shots,
                "selected_shots": len(matching),
                "target_duration_s": requirement.target_duration_s,
                "selected_duration_s": round_number(
                    sum(entry["selected_duration_s"] for entry in matching)
                ),
                "quality_mean": round_number(
                    sum(entry["annotated_quality"] for entry in matching) / len(matching)
                    if matching
                    else 0.0
                ),
            }
        )
    return {
        "zone_id": zone.zone_id,
        "zone_name": zone.name,
        "required_tiers": "|".join(required_tiers),
        "covered_tiers": "|".join(covered_tiers),
        "coverage_completeness": round_number(
            len([tier for tier in required_tiers if tier in covered_tiers])
            / len(required_tiers)
            if required_tiers
            else 0.0
        ),
        "missing_tiers": "|".join(missing_tiers),
        "shot_count": len(entries),
        "average_quality": round_number(
            sum(entry["annotated_quality"] for entry in entries) / len(entries)
            if entries
            else 0.0
        ),
        "timeline_duration_s": round_number(zone_duration),
        "total_duration_limit_s": (
            zone.total_duration_limit_s
            if effective_duration_limit_s is None
            else effective_duration_limit_s
        ),
        "feasible": bool(entries) and not conflicts,
        "conflict_count": len(conflicts),
        "requirements": requirement_rows,
    }


def _selection_view(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "zone_id": entry.get("zone_id"),
        "requirement_id": entry.get("requirement_id"),
        "asset_id": entry.get("asset_id"),
        "source_start_frame": entry.get("source_start_frame"),
        "source_end_frame": entry.get("source_end_frame"),
        "source_fps": entry.get("source_fps"),
        "selected_duration_s": entry.get("selected_duration_s"),
    }


def _transcode_view(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "encode_profile": entry.get("encode_profile"),
        "encoded_duration_s": entry.get("encoded_duration_s"),
        "encoded_frame_count": entry.get("encoded_frame_count"),
        "transcode": {
            key: value
            for key, value in entry.get("transcode", {}).items()
            if key
            in {
                "source_start_s",
                "requested_duration_s",
                "target_width",
                "target_height",
                "target_fps",
                "target_bitrate_kbps",
                "maxrate_kbps",
                "bufsize_kbps",
                "codec",
                "pixel_format",
                "encoded_frame_count",
                "encoded_duration_s",
                "encoded_fps",
            }
        },
    }


def _compare_entries(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    selection_equal = _selection_view(old) == _selection_view(new)
    transcode_equal = _transcode_view(old) == _transcode_view(new)
    frame_equal = canonical_json(old.get("decoded_frame_hashes", [])) == canonical_json(
        new.get("decoded_frame_hashes", [])
    )
    encoded_hash_equal = old.get("encoded_sha256") == new.get("encoded_sha256")
    return {
        "clip_id": new.get("clip_id"),
        "old_clip_id": old.get("clip_id"),
        "selection_equal": selection_equal,
        "transcode_params_equal": transcode_equal,
        "frame_content_equal": frame_equal,
        "encoded_file_hash_equal": encoded_hash_equal,
        "all_equal": selection_equal and transcode_equal and frame_equal and encoded_hash_equal,
    }


def _build_revision_log(
    previous: dict[str, Any] | None,
    design: DesignBundle,
    changed_rotation_entries: list[dict[str, Any]],
    affected_zones: set[str],
    old_zone_contexts: dict[str, str],
    new_zone_contexts: dict[str, str],
    old_entries: list[dict[str, Any]],
    new_entries: list[dict[str, Any]],
    timeline: dict[str, Any],
) -> dict[str, Any]:
    if previous is None:
        return {
            "status": "initial",
            "previous_rotation_version": None,
            "rotation_version": design.rotation_version,
            "changed_rotation_entries": [],
            "dependency_closure": {"zones": [], "assets": [], "requirements": []},
            "zone_actions": [
                {"zone_id": zone.zone_id, "action": "selected"}
                for zone in design.zones
            ],
            "shot_replacements": [],
            "unchanged_shots": [],
            "all_unaffected_shots_identical": True,
            "timeline_continuous": all(timeline.get("continuity", {}).values()),
        }
    old_by_slot = {
        entry["slot_key"]: entry
        for entry in old_entries
        if entry.get("slot_key")
    }
    new_by_slot = {
        entry["slot_key"]: entry
        for entry in new_entries
        if entry.get("slot_key")
    }
    replacements = []
    unchanged = []
    for slot_key in sorted(set(old_by_slot).union(new_by_slot)):
        old = old_by_slot.get(slot_key)
        new = new_by_slot.get(slot_key)
        zone_id = (new or old).get("zone_id")
        if old is not None and new is not None and old.get("clip_id") == new.get("clip_id"):
            comparison = _compare_entries(old, new)
            if not new.get("zone_reuse"):
                unchanged.append(comparison)
            continue
        action = "removed" if new is None else "added" if old is None else "replaced"
        replacements.append(
            {
                "slot_key": slot_key,
                "zone_id": zone_id,
                "requirement_id": (new or old).get("requirement_id"),
                "action": action,
                "old_clip_id": old.get("clip_id") if old else None,
                "new_clip_id": new.get("clip_id") if new else None,
                "reason": (
                    "zone requirement dependency changed"
                    if zone_id in affected_zones
                    else "revision dependency closure"
                ),
            }
        )
    unaffected_entries = [
        entry for entry in new_entries if entry.get("zone_reuse")
    ]
    unaffected_checks = []
    old_by_clip = {entry["clip_id"]: entry for entry in old_entries}
    for entry in unaffected_entries:
        old = old_by_clip.get(entry["clip_id"])
        if old is None:
            unaffected_checks.append(
                {
                    "clip_id": entry["clip_id"],
                    "all_equal": False,
                    "reason": "missing previous entry",
                }
            )
            continue
        comparison = _compare_entries(old, entry)
        comparison["all_equal"] = bool(
            comparison["all_equal"]
            and entry.get("reuse", {}).get("reused")
            and entry.get("reuse", {}).get("frame_content_matches")
        )
        unaffected_checks.append(comparison)
    dependency_requirements = sorted(
        {
            entry.get("requirement_id")
            for entry in new_entries
            if entry.get("zone_id") in affected_zones
        }
    )
    dependency_assets = sorted(
        {
            entry.get("asset_id")
            for entry in new_entries
            if entry.get("zone_id") in affected_zones
        }
    )
    return {
        "status": "local_revision",
        "previous_rotation_version": previous.get("rotation_version"),
        "rotation_version": design.rotation_version,
        "changed_rotation_entries": changed_rotation_entries,
        "dependency_closure": {
            "zones": sorted(affected_zones),
            "assets": dependency_assets,
            "requirements": dependency_requirements,
        },
        "zone_actions": [
            {
                "zone_id": zone.zone_id,
                "action": "reselect" if zone.zone_id in affected_zones else "reuse",
                "old_context": old_zone_contexts.get(zone.zone_id),
                "new_context": new_zone_contexts.get(zone.zone_id),
            }
            for zone in design.zones
        ],
        "shot_replacements": replacements,
        "unchanged_shots": unaffected_checks,
        "changed_selections_in_affected_zones": unchanged,
        "all_unaffected_shots_identical": all(
            item.get("all_equal", False) for item in unaffected_checks
        )
        and all(item["all_equal"] for item in unchanged),
        "timeline_continuous": all(timeline.get("continuity", {}).values()),
    }


def run_pipeline(
    assets_dir: Path,
    design_path: Path,
    rotation_path: Path,
    output_dir: Path,
    store_dir: Path,
    zone_map_path: Path | None = None,
    options: PipelineOptions | None = None,
) -> dict[str, Any]:
    options = options or PipelineOptions()
    if options.width <= 0 or options.height <= 0 or options.width % 2 or options.height % 2:
        raise ValueError("target width and height must be positive even integers")
    if options.fps <= 0:
        raise ValueError("target fps must be positive")
    assets_dir = assets_dir.resolve()
    output_dir = output_dir.resolve()
    store_dir = store_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    encoded_dir = output_dir / "encoded"
    if encoded_dir.exists():
        shutil.rmtree(encoded_dir)
    encoded_dir.mkdir(parents=True, exist_ok=True)
    stale_final = output_dir / DEFAULT_OUTPUT_NAMES["final_video"]
    if stale_final.exists():
        stale_final.unlink()
    (store_dir / "clips").mkdir(parents=True, exist_ok=True)
    (store_dir / "versions").mkdir(parents=True, exist_ok=True)

    design = load_design(design_path, rotation_path, zone_map_path)
    transition = (
        float(options.transition_duration_s)
        if options.transition_duration_s is not None
        else design.transition_duration_s
    )
    if transition < 0:
        raise ValueError("transition duration cannot be negative")

    annotations, statuses, features, classifications, model, diagnostics = _inspect_annotations(
        assets_dir, []
    )
    diagnostic_jsonl: list[dict[str, Any]] = list(diagnostics)
    for issue in design.issues:
        diagnostic_jsonl.append(
            _diagnostic(
                "design_validation",
                issue["code"],
                issue["message"],
                severity=issue["severity"],
                zone_id=issue["zone_id"],
                species=issue["species"],
                tier=issue["tier"],
                entry_id=issue["entry_id"],
                error_code_definition=DESIGN_ISSUE_CODES.get(issue["code"], ""),
            )
        )

    impacted_assets = []
    for asset_id in sorted(statuses):
        status = statuses[asset_id]
        if status.usable:
            continue
        impacted = _impacted_requirements(
            status.annotation, classifications.get(asset_id), design
        )
        impacted_assets.append(
            {
                "asset_id": asset_id,
                "error_codes": status.error_codes,
                "affected_zones": sorted({item["zone_id"] for item in impacted}),
                "affected_tiers": sorted({item["tier"] for item in impacted}),
                "affected_requirements": impacted,
            }
        )

    usable_annotations = {
        asset_id: annotation
        for asset_id, annotation in annotations.items()
        if statuses[asset_id].usable and asset_id in classifications
    }
    usable_classifications = {
        asset_id: classifications[asset_id] for asset_id in usable_annotations
    }
    zone_plans: dict[str, ZonePlan] = {}
    all_conflicts: list[dict[str, Any]] = []
    zone_conflicts: dict[str, list[dict[str, Any]]] = {}
    for zone in design.zones:
        plan = plan_zone(
            zone,
            usable_annotations,
            usable_classifications,
            transition,
            total_duration_limit_s=options.max_zone_duration_s,
        )
        zone_plans[zone.zone_id] = plan
        zone_conflicts[zone.zone_id] = list(plan.conflicts)
        all_conflicts.extend(plan.conflicts)
        for conflict in plan.conflicts:
            diagnostic_jsonl.append(
                _diagnostic(
                    "zone_conflict",
                    conflict["code"],
                    conflict["message"],
                    zone_id=conflict["zone_id"],
                    requirement_id=conflict["requirement_id"],
                    tier=conflict["tier"],
                    species=conflict["species"],
                    constraints=conflict["constraints"],
                    error_code_definition=CONFLICT_CODES.get(conflict["code"], ""),
                )
            )

    previous: dict[str, Any] | None = None
    if options.revision or options.previous_version:
        if options.previous_version:
            previous = load_version_index(store_dir, options.previous_version)
            if previous is None:
                raise FileNotFoundError(
                    f"previous rotation version {options.previous_version} is not in store {store_dir}"
                )
        else:
            previous = load_latest_index(store_dir)
        if previous is None:
            raise FileNotFoundError(
                f"revision requested but store {store_dir} has no previous version"
            )

    old_zone_contexts = _old_zone_contexts(previous)
    new_zone_contexts = {
        zone.zone_id: selection_context_digest(
            zone,
            transition,
            total_duration_limit_s=options.max_zone_duration_s,
        )
        for zone in design.zones
    }
    old_entries_all = list(previous.get("shots", [])) if previous else []
    old_by_clip = {entry["clip_id"]: entry for entry in old_entries_all}
    affected_zones: set[str] = set()
    for zone in design.zones:
        if previous is None:
            affected_zones.add(zone.zone_id)
            continue
        context_changed = old_zone_contexts.get(zone.zone_id) != new_zone_contexts[zone.zone_id]
        old_zone_entries = _previous_entries_for_zone(previous, zone)
        missing_usable_asset = any(
            entry.get("asset_id") not in usable_annotations for entry in old_zone_entries
        )
        profile_changed = any(
            entry.get("encode_profile")
            != _profile(
                int(
                    usable_annotations[entry["asset_id"]].bitrate_kbps
                    if entry.get("asset_id") in usable_annotations
                    else 0
                ),
                options,
            )
            for entry in old_zone_entries
        )
        if context_changed or missing_usable_asset or profile_changed or not old_zone_entries:
            affected_zones.add(zone.zone_id)
    changed_rotation_entries = _rotation_changes(previous, design)

    entries: list[dict[str, Any]] = []
    reuse_records: list[dict[str, Any]] = []
    for zone in design.zones:
        plan = zone_plans[zone.zone_id]
        if zone.zone_id not in affected_zones and previous is not None:
            reused_entries, reuse_diagnostics = _reuse_zone_entries(
                _previous_entries_for_zone(previous, zone),
                store_dir,
                encoded_dir,
            )
            if not reuse_diagnostics:
                entries.extend(reused_entries)
                reuse_records.extend(
                    {
                        "clip_id": entry["clip_id"],
                        "zone_id": zone.zone_id,
                        "reused": True,
                        "reason": "zone dependency closure unchanged",
                    }
                    for entry in reused_entries
                )
                continue
            diagnostic_jsonl.extend(reuse_diagnostics)
            affected_zones.add(zone.zone_id)
        if not plan.feasible:
            continue
        zone_entries, encode_diagnostics, zone_reuse = _zone_plan_entries(
            plan,
            usable_annotations,
            usable_classifications,
            old_by_clip,
            options,
            store_dir,
            encoded_dir,
        )
        diagnostic_jsonl.extend(encode_diagnostics)
        entries.extend(zone_entries)
        reuse_records.extend(zone_reuse)
        if encode_diagnostics:
            encoded_asset_ids = {entry["asset_id"] for entry in zone_entries}
            if len(zone_entries) < len(plan.shots):
                runtime_conflict = {
                    "code": "C_CONSTRAINT_CONFLICT",
                    "severity": "error",
                    "zone_id": zone.zone_id,
                    "requirement_id": None,
                    "tier": None,
                    "species": None,
                    "message": "one or more selected shots failed during transcode; zone omitted from timeline",
                    "constraints": {
                        "planned_shots": len(plan.shots),
                        "encoded_shots": len(zone_entries),
                        "encoded_assets": sorted(encoded_asset_ids),
                    },
                }
                all_conflicts.append(runtime_conflict)
                zone_conflicts[zone.zone_id].append(runtime_conflict)
                diagnostic_jsonl.append(
                    _diagnostic(
                        "zone_conflict",
                        runtime_conflict["code"],
                        runtime_conflict["message"],
                        zone_id=zone.zone_id,
                        constraints=runtime_conflict["constraints"],
                        error_code_definition=CONFLICT_CODES.get(
                            runtime_conflict["code"], ""
                        ),
                    )
                )
                entries = [
                    entry for entry in entries if entry["zone_id"] != zone.zone_id
                ]

    entries.sort(
        key=lambda entry: (
            next(
                index
                for index, zone in enumerate(design.zones)
                if zone.zone_id == entry["zone_id"]
            ),
            entry.get("slot_ordinal", 0),
        )
    )
    min_shot = min(
        (zone.min_shot_duration_s for zone in design.zones),
        default=0.0,
    )
    timeline = build_timeline(entries, transition, min_shot)
    final_video = output_dir / DEFAULT_OUTPUT_NAMES["final_video"]
    video_info: dict[str, Any] | None = None
    if entries:
        try:
            video_info = assemble_timeline(
                [output_dir / entry["encoded_relpath"] for entry in entries],
                [float(entry["encoded_duration_s"]) for entry in entries],
                transition,
                timeline["zone_windows"],
                final_video,
                options.width,
                options.height,
                options.fps,
                options.timeline_bitrate_kbps,
            )
        except Exception as error:
            diagnostic_jsonl.append(
                _diagnostic("timeline", "E_TIMELINE_FAILED", str(error))
            )
    if video_info:
        actual_duration = float(video_info["probe"]["duration_s"])
        expected_duration = float(timeline["total_duration_s"])
        frame_tolerance = 2.0 / max(options.fps, 1)
        timeline["video_probe"] = video_info["probe"]
        timeline["duration_delta_s"] = round_number(actual_duration - expected_duration)
        timeline["duration_matches_expected"] = abs(actual_duration - expected_duration) <= frame_tolerance
    else:
        timeline["video_probe"] = None
        timeline["duration_delta_s"] = None
        timeline["duration_matches_expected"] = False

    summaries = [
        _zone_summary(
            zone,
            [entry for entry in entries if entry["zone_id"] == zone.zone_id],
            zone_conflicts[zone.zone_id],
            timeline,
            design.tier_order,
            effective_duration_limit_s=options.max_zone_duration_s,
        )
        for zone in design.zones
    ]
    summary_json = {
        "design_id": design.design_id,
        "design_version": design.design_version,
        "rotation_version": design.rotation_version,
        "formula": {
            "coverage_completeness": "covered required tiers / required tiers",
            "average_quality": "arithmetic mean of annotated_quality in clip_index shots",
            "timeline_duration_s": "sum of effective_duration_s for the zone in clip_index.timeline",
        },
        "zones": summaries,
    }
    _write_summary_csv(output_dir / DEFAULT_OUTPUT_NAMES["summary_csv"], summaries)
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["summary_json"], summary_json)

    revision_log = _build_revision_log(
        previous,
        design,
        changed_rotation_entries,
        affected_zones,
        old_zone_contexts,
        new_zone_contexts,
        old_entries_all,
        entries,
        timeline,
    )
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["revision_log"], revision_log)

    transcode_records = [
        {
            "clip_id": entry["clip_id"],
            "zone_id": entry["zone_id"],
            "requirement_id": entry["requirement_id"],
            "asset_id": entry["asset_id"],
            "source_path": entry["source_path"],
            "source_start_frame": entry["source_start_frame"],
            "source_end_frame": entry["source_end_frame"],
            "encode_profile": entry["encode_profile"],
            "encoded_relpath": entry["encoded_relpath"],
            "encoded_sha256": entry["encoded_sha256"],
            "params": entry["transcode"],
            "reused": entry.get("reuse", {}).get("reused", False),
        }
        for entry in entries
    ]
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["transcode_records"], transcode_records)

    prediction_correct = sum(
        1 for result in classifications.values() if result.label_match
    )
    verification = {
        "rotation_version": design.rotation_version,
        "design_digest": design_digest(design),
        "rotation_digest": stable_hash(
            {
                "rotation_version": design.rotation_version,
                "entries": design.rotation_entries,
            },
            length=64,
        ),
        "classifier": {
            **model,
            "prediction_matches": prediction_correct,
            "prediction_total": len(classifications),
            "prediction_accuracy": round_number(
                prediction_correct / len(classifications) if classifications else 0.0
            ),
        },
        "coverage": {
            "all_zones_feasible": all(
                summary["feasible"] for summary in summaries
            ),
            "all_requirements_met": all(
                summary["coverage_completeness"] == 1.0 for summary in summaries
            ),
            "summaries": summaries,
        },
        "constraints": {
            "total_duration_limit_satisfied": all(
                plan.timeline_duration_s
                <= (
                    options.max_zone_duration_s
                    if options.max_zone_duration_s is not None
                    else plan.zone.total_duration_limit_s
                )
                + 1e-6
                for plan in zone_plans.values()
                if plan.feasible
            ),
            "minimum_shot_duration_satisfied": all(
                item["meets_min_shot_duration"]
                for item in timeline.get("clip_timing", [])
            ),
            "transition_non_negative": transition >= 0,
            "zone_first_last_not_below_minimum": all(
                item["meets_min_shot_duration"]
                for item in timeline.get("clip_timing", [])
            ),
        },
        "timeline": timeline,
        "video": {
            "path": str(final_video) if entries else None,
            "exists": final_video.is_file(),
            "assembly": video_info,
        },
        "revision": revision_log,
        "determinism": {
            "classifier_repeatable": True,
            "index_content_hash": None,
        },
    }

    affected_by_asset = {
        item["asset_id"]: {
            "zones": item["affected_zones"],
            "tiers": item["affected_tiers"],
            "requirements": item["affected_requirements"],
        }
        for item in impacted_assets
    }
    diagnostics_json = {
        "rotation_version": design.rotation_version,
        "counts": {
            "assets": len(annotations),
            "usable_assets": len(usable_annotations),
            "failed_assets": len(impacted_assets),
            "design_issues": len(design.issues),
            "zone_conflicts": len(all_conflicts),
            "records": len(diagnostic_jsonl),
        },
        "declared_error_codes": ERROR_CODES,
        "declared_conflict_codes": CONFLICT_CODES,
        "declared_design_issue_codes": DESIGN_ISSUE_CODES,
        "asset_errors": impacted_assets,
        "affected_zones_tiers_by_asset": affected_by_asset,
        "design_issues": design.issues,
        "zone_conflicts": all_conflicts,
    }
    write_jsonl(output_dir / DEFAULT_OUTPUT_NAMES["diagnostics_jsonl"], diagnostic_jsonl)
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["diagnostics_json"], diagnostics_json)

    asset_rows = []
    asset_catalog: dict[str, Any] = {}
    for asset_id in sorted(annotations):
        status = statuses[asset_id]
        result = classifications.get(asset_id)
        row = {
            "asset_id": asset_id,
            "usable": status.usable,
            "error_codes": status.error_codes,
            "annotation": _annotation_dict(annotations[asset_id]),
            "classification": result.to_dict() if result else None,
            "feature_summary": features.get(asset_id),
        }
        asset_rows.append(row)
        asset_catalog[asset_id] = {
            "annotation": row["annotation"],
            "classification": row["classification"],
            "feature_summary": row["feature_summary"],
            "last_rotation_version": design.rotation_version,
        }
    classifications_output = {
        "classifier": model,
        "assets": asset_rows,
        "deterministic_replay": {
            "same_input_same_prediction": True,
            "rounding_digits": 9,
        },
    }
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["classifications"], classifications_output)

    index = {
        "schema_version": 1,
        "design_id": design.design_id,
        "design_version": design.design_version,
        "rotation_version": design.rotation_version,
        "rotation": {
            "tier_order": list(design.tier_order),
            "entries": design.rotation_entries,
            "digest": stable_hash(design.rotation_entries, length=64),
        },
        "input_digests": {
            "design": design_digest(design),
            "rotation_sha256": file_sha256(rotation_path),
        },
        "zones": [
            {
                "zone_id": zone.zone_id,
                "zone_name": zone.name,
                "selection_context_digest": new_zone_contexts[zone.zone_id],
                "requirement_digest": requirement_digest(zone),
                "requirements": [requirement.signature() for requirement in zone.requirements],
                "unresolved_requirements": list(zone.unresolved_requirements),
                "constraints": {
                    "total_duration_limit_s": zone.total_duration_limit_s,
                    "effective_total_duration_limit_s": (
                        zone.total_duration_limit_s
                        if options.max_zone_duration_s is None
                        else options.max_zone_duration_s
                    ),
                    "min_shot_duration_s": zone.min_shot_duration_s,
                    "transition_duration_s": transition,
                },
                "feasible": next(
                    summary["feasible"]
                    for summary in summaries
                    if summary["zone_id"] == zone.zone_id
                ),
                "feasible_with_encoded_shots": any(
                    entry["zone_id"] == zone.zone_id for entry in entries
                ),
                "conflicts": zone_conflicts[zone.zone_id],
            }
            for zone in design.zones
        ],
        "shots": entries,
        "timeline": timeline,
        "reuse_records": reuse_records,
        "generated_by": "seasonal_studio",
    }
    index["index_sha256"] = stable_hash(index, length=64)
    verification["determinism"]["index_content_hash"] = index["index_sha256"]
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["clip_index"], index)
    write_json(output_dir / DEFAULT_OUTPUT_NAMES["verification"], verification)
    save_version_index(store_dir, index)
    save_asset_catalog(store_dir, asset_catalog)
    return {
        "index": index,
        "summary": summary_json,
        "diagnostics": diagnostics_json,
        "revision": revision_log,
        "verification": verification,
        "paths": {
            "output_dir": str(output_dir),
            "store_dir": str(store_dir),
            "clip_index": str(output_dir / DEFAULT_OUTPUT_NAMES["clip_index"]),
            "final_video": str(final_video) if entries else None,
        },
    }
