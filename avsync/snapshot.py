from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import DATASET_SCHEMA_VERSION, TOOL_VERSION
from .dataset import Dataset
from .util import (
    clean_number,
    dataset_fingerprint,
    files_fingerprint,
    read_json,
    write_json,
)


SNAPSHOT_SCHEMA_VERSION = "1.0.0"


def dataset_fingerprint_for(dataset: Dataset) -> str:
    return dataset_fingerprint(dataset.manifest_path, dataset.file_paths())


def media_fingerprint_for(dataset: Dataset) -> str:
    return files_fingerprint(dataset.media_paths())


def make_snapshot(
    dataset: Dataset,
    starts: dict[str, float],
    tolerance_ms: float,
    result: dict[str, Any],
    *,
    revision: dict[str, Any] | None = None,
) -> dict[str, Any]:
    generated_at = (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    manifest_starts = {
        **{
            camera["id"]: float(camera["start_ms"])
            for camera in dataset.cameras
        },
        **{
            track["id"]: float(track["start_ms"])
            for track in dataset.tracks
        },
    }
    return {
        "snapshot_schema": "avsync_measurement_snapshot",
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "snapshot_version": SNAPSHOT_SCHEMA_VERSION,
        "version": TOOL_VERSION,
        "tool_version": TOOL_VERSION,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "dataset_content_digest": dataset.manifest.get("content_digest"),
        "dataset_fingerprint": dataset_fingerprint_for(dataset),
        "media_fingerprint": media_fingerprint_for(dataset),
        "generated_at_utc": generated_at,
        "generated_at": generated_at,
        "timestamp": generated_at,
        "unit": "millisecond",
        "tolerance_ms": float(tolerance_ms),
        "manifest_start_ms": manifest_starts,
        "effective_start_ms": {key: float(value) for key, value in starts.items()},
        "revision": revision or {"active": False, "changes": []},
        "result": result,
    }


def write_snapshot(path: str | Path, snapshot: dict[str, Any]) -> None:
    write_json(path, snapshot)


def load_snapshot(path: str | Path) -> dict[str, Any] | None:
    target = Path(path)
    if not target.exists():
        return None
    try:
        return read_json(target)
    except (OSError, ValueError):
        return None


def assess_history(
    snapshot: dict[str, Any] | None,
    dataset: Dataset,
) -> dict[str, Any]:
    if snapshot is None:
        return {
            "available": False,
            "status": "no_history",
            "replacement_required": True,
            "version_changed": False,
            "dataset_changed": False,
            "reason": "未找到历史快照，先建立基线快照",
        }
    current_fingerprint = dataset_fingerprint_for(dataset)
    current_media_fingerprint = media_fingerprint_for(dataset)
    history_tool_version = snapshot.get("tool_version") or snapshot.get("version")
    history_schema_version = (
        snapshot.get("snapshot_schema_version") or snapshot.get("snapshot_version")
    )
    version_changed = (
        history_tool_version != TOOL_VERSION
        or history_schema_version != SNAPSHOT_SCHEMA_VERSION
    )
    dataset_changed = (
        snapshot.get("dataset_fingerprint") != current_fingerprint
        or snapshot.get("dataset_content_digest")
        != dataset.manifest.get("content_digest")
    )
    manifest_clock_changes: dict[str, dict[str, float]] = {}
    history_manifest_starts = snapshot.get("manifest_start_ms", {})
    current_manifest_starts = {
        **{
            camera["id"]: float(camera["start_ms"])
            for camera in dataset.cameras
        },
        **{
            track["id"]: float(track["start_ms"])
            for track in dataset.tracks
        },
    }
    for source, current_value in current_manifest_starts.items():
        previous_value = history_manifest_starts.get(source)
        if previous_value is not None and abs(float(previous_value) - current_value) > 1e-12:
            manifest_clock_changes[source] = {
                "history_manifest_start_ms": float(previous_value),
                "current_manifest_start_ms": current_value,
                "delta_ms": clean_number(current_value - float(previous_value)),
            }
    media_changed = (
        snapshot.get("media_fingerprint") is not None
        and snapshot.get("media_fingerprint") != current_media_fingerprint
    )
    missing_result = not isinstance(snapshot.get("result"), dict)
    if version_changed:
        status = "version_changed"
        reason = (
            f"历史快照版本 {history_tool_version} / "
            f"{history_schema_version} 与当前 "
            f"{TOOL_VERSION} / {SNAPSHOT_SCHEMA_VERSION} 不同，整体替换"
        )
    elif dataset_changed and not media_changed and manifest_clock_changes:
        status = "manifest_clock_revision"
        reason = "媒体文件未变，仅检测到清单起始时刻修订，允许按修订局部重算"
    elif dataset_changed:
        status = "dataset_replaced"
        reason = "数据集内容指纹变化，历史快照不可用于局部对照，整体替换"
    elif missing_result:
        status = "invalid_snapshot"
        reason = "历史快照缺少结果体，整体替换"
    else:
        status = "compatible"
        reason = "历史快照版本与数据集一致，允许局部重算"
    return {
        "available": True,
        "status": status,
        "replacement_required": status not in ("compatible", "manifest_clock_revision"),
        "version_changed": version_changed,
        "dataset_changed": dataset_changed,
        "history_tool_version": history_tool_version,
        "history_snapshot_schema_version": history_schema_version,
        "history_generated_at_utc": snapshot.get("generated_at_utc"),
        "current_tool_version": TOOL_VERSION,
        "current_snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "history_dataset_fingerprint": snapshot.get("dataset_fingerprint"),
        "current_dataset_fingerprint": current_fingerprint,
        "history_media_fingerprint": snapshot.get("media_fingerprint"),
        "current_media_fingerprint": current_media_fingerprint,
        "media_changed": media_changed,
        "manifest_clock_changes": manifest_clock_changes,
        "reason": reason,
    }

