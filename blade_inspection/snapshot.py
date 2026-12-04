from __future__ import annotations

import copy
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .errors import GeometryError, SchemaError, VersionError
from .sample_gen import _compute_displacements
from .schema import validate_sample
from .util import digest_json, read_json, write_json


def snapshot_dir(out_dir: str | Path, version: int) -> Path:
    return Path(out_dir) / "snapshots" / f"v{version:04d}"


def list_snapshot_versions(out_dir: str | Path) -> list[int]:
    root = Path(out_dir) / "snapshots"
    if not root.exists():
        return []
    versions = []
    for path in root.iterdir():
        if not path.is_dir() or not path.name.startswith("v"):
            continue
        suffix = path.name[1:]
        if suffix.isdigit() and (path / "snapshot.json").exists():
            versions.append(int(suffix))
    return sorted(versions)


def validate_version_request(
    out_dir: str | Path, requested: int, *, has_adjustment: bool
) -> int:
    existing = list_snapshot_versions(out_dir)
    if requested < 1:
        raise VersionError(
            "snapshot version must be a positive integer",
            details={"requested_version": requested, "available_versions": existing},
        )
    if not existing:
        if has_adjustment:
            raise VersionError(
                "a local adjustment needs a previous snapshot",
                missing_versions=[1] if requested >= 2 else [],
                details={"requested_version": requested, "available_versions": []},
            )
        if requested != 1:
            raise VersionError(
                "the first snapshot must have version 1",
                missing_versions=list(range(1, requested)),
                details={"requested_version": requested, "available_versions": []},
            )
        return 0
    latest = existing[-1]
    expected_existing = list(range(1, latest + 1))
    if existing != expected_existing:
        missing = [value for value in expected_existing if value not in existing]
        raise VersionError(
            "existing snapshot versions are incomplete",
            missing_versions=missing,
            details={"available_versions": existing, "latest_version": latest},
        )
    if requested <= latest:
        raise VersionError(
            "snapshot versions are out of order",
            details={
                "requested_version": requested,
                "available_versions": existing,
                "latest_version": latest,
            },
        )
    if requested != latest + 1:
        missing = list(range(latest + 1, requested))
        raise VersionError(
            "snapshot versions cannot be skipped",
            missing_versions=missing,
            details={
                "requested_version": requested,
                "available_versions": existing,
                "latest_version": latest,
            },
        )
    return latest


def load_snapshot(out_dir: str | Path, version: int) -> dict[str, Any]:
    path = snapshot_dir(out_dir, version) / "snapshot.json"
    if not path.exists():
        raise VersionError(
            f"snapshot version {version} is missing",
            missing_versions=[version],
            details={"requested_version": version, "path": str(path)},
        )
    try:
        snapshot = read_json(path)
    except (OSError, ValueError) as exc:
        raise VersionError(
            f"snapshot version {version} cannot be loaded",
            details={"requested_version": version, "path": str(path), "error": str(exc)},
        ) from exc
    if int(snapshot.get("snapshot_version", -1)) != version:
        raise VersionError(
            "snapshot version metadata does not match its directory",
            details={
                "requested_version": version,
                "metadata_version": snapshot.get("snapshot_version"),
            },
        )
    return snapshot


def _snapshot_payload(
    *,
    version: int,
    sample,
    analysis: dict[str, Any],
    adjustments: dict[str, Any] | None,
    affected: dict[str, Any] | None,
    incremental_validation: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "snapshot_version": int(version),
        "schema_version": "1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sample_digest": sample.sample_digest,
        "sample_id": sample.data["sample_id"],
        "adjustments": copy.deepcopy(adjustments),
        "affected_sections": copy.deepcopy(affected),
        "input_state": copy.deepcopy(sample.data),
        "analysis": copy.deepcopy(analysis),
        "incremental_validation": copy.deepcopy(incremental_validation),
    }


def save_snapshot(
    out_dir: str | Path,
    *,
    version: int,
    sample,
    analysis: dict[str, Any],
    adjustments: dict[str, Any] | None = None,
    affected: dict[str, Any] | None = None,
    incremental_validation: dict[str, Any] | None = None,
) -> Path:
    payload = _snapshot_payload(
        version=version,
        sample=sample,
        analysis=analysis,
        adjustments=adjustments,
        affected=affected,
        incremental_validation=incremental_validation,
    )
    target = snapshot_dir(out_dir, version)
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / "snapshot.json", payload)
    write_json(
        target / "manifest.json",
        {
            "snapshot_version": version,
            "sample_digest": sample.sample_digest,
            "created_at": payload["created_at"],
            "affected_segments": (affected or {}).get("affected_segments", []),
            "incremental": incremental_validation is not None,
            "files": ["snapshot.json", "manifest.json"],
        },
    )
    return target


def _find_path_point(state: dict[str, Any], point_index: int) -> dict[str, Any]:
    for record in state["path"]["points"]:
        if int(record.get("index", -1)) == int(point_index):
            return record
    raise GeometryError(
        f"path point index {point_index} is missing",
        region="all",
        path_segment_index=0,
        field_path="path.points",
    )


def apply_adjustments(
    previous_state: dict[str, Any], adjustments: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(adjustments, dict):
        raise SchemaError("adjustments", "adjustment payload must be an object")
    state = copy.deepcopy(previous_state)
    hints: dict[str, Any] = {
        "path_point_indices": [],
        "changed_vertex_indices": [],
        "regions": [],
        "width_segment_indices": [],
        "all_segments": False,
    }
    path_updates = adjustments.get("path_point_updates", [])
    if not isinstance(path_updates, list):
        raise SchemaError("adjustments.path_point_updates")
    for ordinal, update in enumerate(path_updates):
        field = f"adjustments.path_point_updates[{ordinal}]"
        if not isinstance(update, dict) or "index" not in update:
            raise SchemaError(field)
        point = _find_path_point(state, int(update["index"]))
        if "position" in update:
            position = np.asarray(update["position"], dtype=float)
            if position.shape != (3,) or not np.all(np.isfinite(position)):
                raise GeometryError(
                    "adjusted path point position is invalid",
                    region=str(point.get("region", "all")),
                    path_segment_index=max(0, int(update["index"]) - 1),
                    field_path=f"{field}.position",
                )
            point["position"] = [float(v) for v in position]
        if "param" in update:
            point["param"] = copy.deepcopy(update["param"])
        hints["path_point_indices"].append(int(update["index"]))

    region_updates = adjustments.get(
        "deformation_region_updates",
        adjustments.get("region_deformation_updates", []),
    )
    if not isinstance(region_updates, list):
        raise SchemaError("adjustments.deformation_region_updates")
    deformation_updated = False
    for ordinal, update in enumerate(region_updates):
        field = f"adjustments.deformation_region_updates[{ordinal}]"
        if not isinstance(update, dict) or "region" not in update:
            raise SchemaError(field)
        region = str(update["region"])
        model_regions = state.get("deformation", {}).get("model", {}).get("regions", {})
        if region not in model_regions:
            raise GeometryError(
                "region deformation update references an unknown region",
                region=region,
                path_segment_index=0,
                field_path=f"{field}.region",
            )
        values = update.get("set", update.get("values", {}))
        if not isinstance(values, dict):
            raise SchemaError(f"{field}.set")
        for key, value in values.items():
            if key not in model_regions[region]:
                raise SchemaError(f"{field}.set.{key}")
            try:
                numeric = float(value)
            except (TypeError, ValueError) as exc:
                raise SchemaError(f"{field}.set.{key}") from exc
            model_regions[region][key] = numeric
        hints["regions"].append(region)
        deformation_updated = True

    if deformation_updated:
        mesh = state["mesh"]
        model = state["deformation"]["model"]
        all_displacements, all_regions = _compute_displacements(mesh, model)
        regions = {
            str(item["region"]): tuple(float(v) for v in item["x_range"])
            for item in mesh["regions"]
        }
        changed = []
        for index, region_name in enumerate(all_regions):
            if region_name in hints["regions"]:
                state["deformation"]["vertex_displacements"][index] = [
                    float(v) for v in all_displacements[index]
                ]
                changed.append(index)
        hints["changed_vertex_indices"].extend(changed)

    vertex_updates = adjustments.get("vertex_displacement_updates", [])
    if not isinstance(vertex_updates, list):
        raise SchemaError("adjustments.vertex_displacement_updates")
    vertex_count = len(state["mesh"]["vertices"])
    for ordinal, update in enumerate(vertex_updates):
        field = f"adjustments.vertex_displacement_updates[{ordinal}]"
        if not isinstance(update, dict) or "index" not in update:
            raise SchemaError(field)
        index = int(update["index"])
        if index < 0 or index >= vertex_count:
            raise GeometryError(
                "vertex displacement update index is out of range",
                region="all",
                path_segment_index=0,
                field_path=f"{field}.index",
            )
        current = np.asarray(
            state["deformation"]["vertex_displacements"][index], dtype=float
        )
        if "delta" in update:
            delta = np.asarray(update["delta"], dtype=float)
            if delta.shape != (3,) or not np.all(np.isfinite(delta)):
                raise GeometryError(
                    "vertex displacement delta is invalid",
                    region="all",
                    path_segment_index=0,
                    field_path=f"{field}.delta",
                )
            current = current + delta
        elif "set" in update:
            current = np.asarray(update["set"], dtype=float)
            if current.shape != (3,) or not np.all(np.isfinite(current)):
                raise GeometryError(
                    "vertex displacement set value is invalid",
                    region="all",
                    path_segment_index=0,
                    field_path=f"{field}.set",
                )
        else:
            raise SchemaError(f"{field}.delta")
        state["deformation"]["vertex_displacements"][index] = [
            float(v) for v in current
        ]
        hints["changed_vertex_indices"].append(index)

    width_updates = adjustments.get(
        "width_segment_updates", adjustments.get("width_updates", [])
    )
    if not isinstance(width_updates, list):
        raise SchemaError("adjustments.width_segment_updates")
    width_profile = state.setdefault("stroke", {}).setdefault("width_profile", {})
    profiles = width_profile.setdefault("segments", [])
    by_segment = {
        int(profile.get("segment_index", index)): profile
        for index, profile in enumerate(profiles)
    }
    for ordinal, update in enumerate(width_updates):
        field = f"adjustments.width_segment_updates[{ordinal}]"
        if not isinstance(update, dict) or "segment_index" not in update:
            raise SchemaError(field)
        segment_index = int(update["segment_index"])
        if segment_index < 0 or segment_index >= len(state["path"]["connections"]):
            raise GeometryError(
                "width update references an unknown path segment",
                region="all",
                path_segment_index=segment_index,
                field_path=f"{field}.segment_index",
            )
        profile = by_segment.get(segment_index)
        if profile is None:
            profile = {"segment_index": segment_index, "start_scale": 1.0, "end_scale": 1.0}
            profiles.append(profile)
            by_segment[segment_index] = profile
        for key in ("start_scale", "end_scale"):
            if key in update:
                value = float(update[key])
                if not np.isfinite(value) or value <= 0.0:
                    raise GeometryError(
                        "width profile scale must be positive",
                        region="all",
                        path_segment_index=segment_index,
                        field_path=f"{field}.{key}",
                    )
                profile[key] = value
        hints["width_segment_indices"].append(segment_index)

    stroke_parameters = adjustments.get("stroke_parameter_updates", {})
    if stroke_parameters:
        if not isinstance(stroke_parameters, dict):
            raise SchemaError("adjustments.stroke_parameter_updates")
        for key, value in stroke_parameters.items():
            target = state.get("stroke", {})
            parts = key.split(".")
            for part in parts[:-1]:
                if not isinstance(target.get(part), dict):
                    raise SchemaError(f"adjustments.stroke_parameter_updates.{key}")
                target = target[part]
            target[parts[-1]] = value
            hints["all_segments"] = True

    if adjustments.get("force_full_recompute"):
        hints["all_segments"] = True
    state.pop("sample_digest", None)
    state["sample_digest"] = digest_json(state)
    hints["changed_vertex_indices"] = sorted(set(hints["changed_vertex_indices"]))
    hints["path_point_indices"] = sorted(set(hints["path_point_indices"]))
    hints["regions"] = sorted(set(hints["regions"]))
    hints["width_segment_indices"] = sorted(set(hints["width_segment_indices"]))
    return state, hints


def identify_affected_segments(
    previous_snapshot: dict[str, Any],
    sample,
    hints: dict[str, Any],
    *,
    influence_radius: float = 0.60,
) -> dict[str, Any]:
    centerline = previous_snapshot["analysis"]["centerline_after"]
    affected: set[int] = set()
    reasons: dict[int, list[str]] = {}

    def add(index: int, reason: str) -> None:
        if 0 <= index < len(centerline["segments"]):
            affected.add(index)
            reasons.setdefault(index, []).append(reason)

    if hints.get("all_segments"):
        for index in range(len(centerline["segments"])):
            add(index, "global parameter update")
    for point_index in hints.get("path_point_indices", []):
        for index, connection in enumerate(sample.connections):
            if int(point_index) in {int(connection[0]), int(connection[1])}:
                add(index, f"path point {point_index} update")
    for segment_index in hints.get("width_segment_indices", []):
        add(int(segment_index), "width profile update")
    for region in hints.get("regions", []):
        for index, segment in enumerate(centerline["segments"]):
            if segment["region"] == region:
                add(index, f"deformation region {region} update")

    changed_vertices = set(int(v) for v in hints.get("changed_vertex_indices", []))
    if changed_vertices:
        previous_state = previous_snapshot["input_state"]
        vertices_before = np.asarray(previous_state["mesh"]["vertices"], dtype=float)
        displacements = np.asarray(
            previous_state["deformation"]["vertex_displacements"], dtype=float
        )
        changed_positions = vertices_before[list(changed_vertices)] + displacements[
            list(changed_vertices)
        ]
        for index, segment in enumerate(centerline["segments"]):
            if segment["failed_projection"]:
                continue
            positions = np.asarray(
                [record["position"] for record in segment["samples"]], dtype=float
            )
            if len(positions) == 0:
                continue
            distances = np.linalg.norm(
                positions[:, None, :] - changed_positions[None, :, :], axis=2
            )
            if float(np.min(distances)) <= influence_radius:
                add(
                    index,
                    f"deformation vertex update within radius {influence_radius}",
                )

    if not affected and not hints.get("all_segments"):
        affected = set(range(len(centerline["segments"])))
        for index in affected:
            reasons.setdefault(index, []).append("no localized impact detected; full recompute")

    expanded = set(affected)
    for index in list(affected):
        if index - 1 >= 0:
            expanded.add(index - 1)
        if index + 1 < len(centerline["segments"]):
            expanded.add(index + 1)
    for index in expanded:
        if index not in affected:
            reasons.setdefault(index, []).append("adjacent join affected")

    affected_regions = sorted(
        {
            centerline["segments"][index]["region"]
            for index in expanded
        }
    )
    return {
        "affected_segments": sorted(expanded),
        "directly_affected_segments": sorted(affected),
        "affected_regions": affected_regions,
        "reasons": {str(index): reasons[index] for index in sorted(expanded)},
        "influence_radius": float(influence_radius),
    }


def prepare_adjusted_sample(
    previous_snapshot: dict[str, Any], adjustments: dict[str, Any]
) -> tuple:
    state, hints = apply_adjustments(previous_snapshot["input_state"], adjustments)
    sample = validate_sample(state)
    affected = identify_affected_segments(previous_snapshot, sample, hints)
    affected["hints"] = hints
    return sample, affected
