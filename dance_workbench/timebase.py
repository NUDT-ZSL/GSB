from __future__ import annotations

from typing import Any


def map_frame_schedule(frames_doc: dict[str, Any], offset_ms: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, local_ms in enumerate(frames_doc["frame_times_ms"]):
        local = int(local_ms)
        rows.append(
            {
                "kind": "frame_sample",
                "ref_id": f"FRAME-{index:05d}",
                "frame_index": index,
                "local_ms_before": local,
                "offset_ms": int(offset_ms),
                "unified_ms_after": local + int(offset_ms),
            }
        )
    return rows


def map_beat_markers(beats_doc: dict[str, Any], offset_ms: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for beat_index, local_ms in zip(beats_doc["beat_indices"], beats_doc["beats_ms"]):
        local = int(local_ms)
        rows.append(
            {
                "kind": "beat_marker",
                "ref_id": f"BEAT-{int(beat_index):04d}",
                "beat_index": int(beat_index),
                "local_ms_before": local,
                "offset_ms": int(offset_ms),
                "unified_ms_after": local + int(offset_ms),
            }
        )
    return rows


def map_action_hits(action_hits_doc: dict[str, Any], offset_ms: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for hit in action_hits_doc["action_hits"]:
        if not hit.get("observable", False) or hit.get("local_time_ms") is None:
            rows.append(
                {
                    "kind": "action_marker",
                    "ref_id": hit["action_id"],
                    "local_ms_before": None,
                    "offset_ms": int(offset_ms),
                    "unified_ms_after": None,
                    "observable": False,
                    "reason": hit.get("reason"),
                }
            )
            continue
        local_marker = int(hit["local_time_ms"])
        rows.append(
            {
                "kind": "action_marker",
                "ref_id": hit["action_id"],
                "node_id": hit.get("node_id"),
                "local_ms_before": local_marker,
                "offset_ms": int(offset_ms),
                "unified_ms_after": local_marker + int(offset_ms),
                "frame_index": hit.get("frame_index"),
                "frame_local_ms_before": hit.get("frame_time_ms"),
                "frame_unified_ms_after": (
                    int(hit["frame_time_ms"]) + int(offset_ms)
                    if hit.get("frame_time_ms") is not None
                    else None
                ),
                "observable": True,
            }
        )
    return rows


def build_mapping_table(
    dataset: dict[str, Any],
    effective_offsets: dict[str, int],
    offset_sources: dict[str, str] | None = None,
) -> dict[str, Any]:
    camera_tables: dict[str, Any] = {}
    offset_sources = offset_sources or {}
    for cam_cfg in dataset["cfg"]["cameras"]:
        cam_id = cam_cfg["id"]
        camera_tables[cam_id] = build_camera_mapping(
            dataset,
            cam_id,
            int(effective_offsets[cam_id]),
            offset_sources.get(cam_id, "audio_xcorr_estimate"),
        )
    return {
        "schema": "dance-workbench/mapping-table/v1",
        "time_base": "unified_integer_millisecond",
        "rule": "unified_ms_after = local_ms_before + offset_used_ms（全部为整数毫秒）",
        "cameras": camera_tables,
    }


def build_camera_mapping(
    dataset: dict[str, Any],
    cam_id: str,
    offset_ms: int,
    offset_source: str = "audio_xcorr_estimate",
) -> dict[str, Any]:
    cam_cfg = next(cam for cam in dataset["cfg"]["cameras"] if cam["id"] == cam_id)
    cam_data = dataset["cameras"][cam_id]
    frame_rows = map_frame_schedule(cam_data["frames"], offset_ms)
    beat_rows = map_beat_markers(cam_data["beats"], offset_ms)
    action_rows = map_action_hits(cam_data["action_hits"], offset_ms)
    return {
        "camera_id": cam_id,
        "camera_name": cam_cfg["name"],
        "offset_used_ms": int(offset_ms),
        "offset_source": offset_source,
        "frame_row_count": len(frame_rows),
        "beat_row_count": len(beat_rows),
        "action_row_count": len(action_rows),
        "frame_schedule": frame_rows,
        "beat_schedule": beat_rows,
        "action_mapping": action_rows,
    }


def build_action_alignment(
    dataset: dict[str, Any],
    mapping_table: dict[str, Any],
    tolerance_ms: int,
    frame_tolerance_ms: int,
) -> dict[str, Any]:
    actions = dataset["score"]["action_markers"]["actions"]
    camera_ids = [cam["id"] for cam in dataset["cfg"]["cameras"]]
    rows: list[dict[str, Any]] = []
    all_within = True
    max_spread = 0

    for action in actions:
        action_id = action["action_id"]
        canonical = int(action["time_ms"])
        per_camera: dict[str, Any] = {}
        mapped_values: list[int] = []
        frame_values: list[int] = []
        observable_cameras: list[str] = []
        for cam_id in camera_ids:
            action_row = next(
                row for row in mapping_table["cameras"][cam_id]["action_mapping"] if row["ref_id"] == action_id
            )
            if action_row.get("observable"):
                mapped = int(action_row["unified_ms_after"])
                frame_mapped = action_row.get("frame_unified_ms_after")
                mapped_values.append(mapped)
                if frame_mapped is not None:
                    frame_values.append(int(frame_mapped))
                observable_cameras.append(cam_id)
                per_camera[cam_id] = {
                    "local_marker_ms": action_row["local_ms_before"],
                    "offset_ms": action_row["offset_ms"],
                    "mapped_unified_ms": mapped,
                    "minus_canonical_ms": mapped - canonical,
                    "frame_index": action_row.get("frame_index"),
                    "frame_mapped_unified_ms": frame_mapped,
                }
            else:
                per_camera[cam_id] = {
                    "observable": False,
                    "reason": action_row.get("reason"),
                }

        if len(mapped_values) >= 2:
            spread = max(mapped_values) - min(mapped_values)
            max_spread = max(max_spread, spread)
            within = spread <= tolerance_ms
            frame_spread = (max(frame_values) - min(frame_values)) if len(frame_values) >= 2 else 0
            frame_within = frame_spread <= frame_tolerance_ms
        else:
            spread = None
            within = False
            frame_spread = None
            frame_within = False
        all_within = all_within and bool(within)
        rows.append(
            {
                "action_id": action_id,
                "name": action["name"],
                "node_id": action.get("node_id"),
                "canonical_unified_ms": canonical,
                "observable_cameras": observable_cameras,
                "per_camera": per_camera,
                "cross_camera_spread_ms": spread,
                "frame_quantized_spread_ms": frame_spread,
                "within_mapping_tolerance": bool(within),
                "within_frame_tolerance": bool(frame_within),
                "tolerance_ms": tolerance_ms,
                "frame_tolerance_ms": frame_tolerance_ms,
            }
        )

    return {
        "schema": "dance-workbench/action-alignment/v1",
        "tolerance_ms": tolerance_ms,
        "frame_tolerance_ms": frame_tolerance_ms,
        "max_cross_camera_spread_ms": max_spread,
        "all_actions_within_tolerance": all_within,
        "actions": rows,
    }
