from __future__ import annotations

from typing import Any

from .dataset import Dataset
from .sync import corrections_from_measurements
from .timebase import build_timebase_mapping
from .util import clean_number


def build_editorial_timeline(
    dataset: Dataset,
    starts: dict[str, float],
    corrections_result: dict[str, Any],
) -> dict[str, Any]:
    corrections = corrections_from_measurements(
        corrections_result["initial_measurements"]
    )
    evaluation_by_key = {
        (row["camera_id"], row["segment_id"]): row
        for row in corrections_result["segment_camera_results"]
    }
    mapping = build_timebase_mapping(dataset, starts)
    clips: list[dict[str, Any]] = []
    for segment in mapping["segments"]:
        segment_id = str(segment["segment_id"])
        for camera_row in segment["camera_timebase"]:
            camera_id = str(camera_row["camera_id"])
            correction = int(corrections.get((camera_id, segment_id), 0))
            evaluation = evaluation_by_key.get((camera_id, segment_id), {})
            clips.append(
                {
                    "clip_id": f"{camera_id}_{segment_id}",
                    "track_id": camera_id,
                    "track_type": "video",
                    "segment_id": segment_id,
                    "start_ms": int(segment["start_ms"]),
                    "end_ms": int(segment["end_ms"]),
                    "source_mapped_start_ms": camera_row.get("mapped_start_ms"),
                    "source_mapped_end_ms": camera_row.get("mapped_end_ms"),
                    "correction_ms": correction,
                    "corrected_start_ms": int(segment["start_ms"]) + correction,
                    "corrected_end_ms": int(segment["end_ms"]) + correction,
                    "measurable": bool(evaluation.get("measurable", False)),
                    "initial_sync_bias_ms": evaluation.get("initial_bias_ms"),
                    "recheck_error_ms": evaluation.get("recheck_error_ms"),
                }
            )
        for audio_row in segment["audio_timebase"]:
            track_id = str(audio_row["track_id"])
            clips.append(
                {
                    "clip_id": f"{track_id}_{segment_id}",
                    "track_id": track_id,
                    "track_type": "audio",
                    "segment_id": segment_id,
                    "start_ms": int(segment["start_ms"]),
                    "end_ms": int(segment["end_ms"]),
                    "source_mapped_start_ms": audio_row.get("mapped_start_ms"),
                    "source_mapped_end_ms": audio_row.get("mapped_end_ms"),
                    "correction_ms": 0,
                    "corrected_start_ms": int(segment["start_ms"]),
                    "corrected_end_ms": int(segment["end_ms"]),
                    "measurable": True,
                    "initial_sync_bias_ms": 0,
                    "recheck_error_ms": 0,
                }
            )

    tracks: list[dict[str, Any]] = []
    for camera in dataset.cameras:
        tracks.append(
            {
                "track_id": camera["id"],
                "track_type": "video",
                "fps": float(camera["fps"]),
                "resolution": list(camera["resolution"]),
            }
        )
    for track in dataset.tracks:
        tracks.append(
            {
                "track_id": track["id"],
                "track_type": "audio",
                "sample_rate": int(track["sample_rate"]),
                "channels": int(track["channels"]),
                "bit_depth": int(track["bit_depth"]),
            }
        )
    clips.sort(key=lambda row: (row["start_ms"], row["track_type"], row["track_id"]))
    return {
        "schema": "editorial_alignment_timeline",
        "schema_version": "1.0.0",
        "unit": "millisecond",
        "integer_timebase": True,
        "tracks": tracks,
        "clips": clips,
        "metadata": {
            "timebase_origin_ms": 0,
            "clips_count": len(clips),
            "corrections_are_signed_shifts": True,
            "notes": "Importable JSON exchange format; correction is applied to video clip starts.",
        },
    }


def mapping_truth_error(mapping: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for camera in mapping["cameras"]:
        rows.append(
            {
                "source_id": camera["camera_id"],
                "kind": "camera",
                "declared_start_ms": camera["declared_start_ms"],
                "effective_start_ms": camera["effective_start_exact_ms"],
                "mapped_start_ms": camera["start_ms"],
                "error_ms": clean_number(
                    abs(
                        float(camera["start_ms"])
                        - float(camera["effective_start_exact_ms"])
                    )
                ),
            }
        )
    for track in mapping["audio_tracks"]:
        rows.append(
            {
                "source_id": track["track_id"],
                "kind": "audio",
                "declared_start_ms": track["declared_start_ms"],
                "effective_start_ms": track["effective_start_exact_ms"],
                "mapped_start_ms": track["start_ms"],
                "error_ms": clean_number(
                    abs(
                        float(track["start_ms"])
                        - float(track["effective_start_exact_ms"])
                    )
                ),
            }
        )
    maximum = max((row["error_ms"] for row in rows), default=0.0)
    return {
        "rows": rows,
        "max_error_ms": clean_number(maximum),
        "within_1ms": maximum <= 1.0,
    }

