from __future__ import annotations

from typing import Any

from .dataset import Dataset
from .util import clean_number, round_ms


def _camera_time_ms(camera: dict[str, Any], frame: dict[str, Any], start_ms: float) -> float:
    return start_ms + float(frame["pts_ms"])


def _segment_for_time(
    time_ms: float, segments: list[dict[str, Any]]
) -> str | None:
    for segment in segments:
        if float(segment["start_ms"]) <= time_ms < float(segment["end_ms"]):
            return str(segment["id"])
    return None


def build_timebase_mapping(
    dataset: Dataset, starts: dict[str, float]
) -> dict[str, Any]:
    segments = dataset.segments
    camera_rows: list[dict[str, Any]] = []
    for camera in dataset.cameras:
        start_ms = float(starts[camera["id"]])
        frames = dataset.frames[camera["id"]]
        first = frames[0]
        last = frames[-1]
        start_exact = _camera_time_ms(camera, first, start_ms)
        end_exact = _camera_time_ms(camera, last, start_ms)
        camera_rows.append(
            {
                "camera_id": camera["id"],
                "fps": float(camera["fps"]),
                "resolution": list(camera["resolution"]),
                "frame_count": len(frames),
                "start_exact_ms": clean_number(start_exact),
                "end_exact_ms": clean_number(end_exact),
                "start_ms": round_ms(start_exact),
                "end_ms": round_ms(end_exact),
                "mapping_error_ms": clean_number(abs(round_ms(start_exact) - start_exact)),
                "declared_start_ms": clean_number(float(camera["start_ms"])),
                "effective_start_exact_ms": clean_number(start_ms),
                "start_revision_ms": clean_number(start_ms - float(camera["start_ms"])),
            }
        )

    audio_rows: list[dict[str, Any]] = []
    for track in dataset.tracks:
        start_ms = float(starts[track["id"]])
        sample_rate = int(track["sample_rate"])
        sample_count = int(track["sample_count"])
        duration_ms = sample_count * 1000.0 / sample_rate
        end_exact = start_ms + duration_ms
        audio_rows.append(
            {
                "track_id": track["id"],
                "sample_rate": sample_rate,
                "channels": int(track["channels"]),
                "bit_depth": int(track["bit_depth"]),
                "sample_count": sample_count,
                "start_exact_ms": clean_number(start_ms),
                "end_exact_ms": clean_number(end_exact),
                "start_ms": round_ms(start_ms),
                "end_ms": round_ms(end_exact),
                "mapping_error_ms": clean_number(abs(round_ms(start_ms) - start_ms)),
                "declared_start_ms": clean_number(float(track["start_ms"])),
                "effective_start_exact_ms": clean_number(start_ms),
                "start_revision_ms": clean_number(start_ms - float(track["start_ms"])),
            }
        )

    segment_rows: list[dict[str, Any]] = []
    for segment in segments:
        seg_start = int(round_ms(float(segment["start_ms"])))
        seg_end = int(round_ms(float(segment["end_ms"])))
        camera_segments: list[dict[str, Any]] = []
        for camera in dataset.cameras:
            start_ms = float(starts[camera["id"]])
            frames = dataset.frames[camera["id"]]
            indices = [
                index
                for index, frame in enumerate(frames)
                if seg_start <= _camera_time_ms(camera, frame, start_ms) < seg_end
            ]
            if not indices:
                camera_segments.append(
                    {
                        "camera_id": camera["id"],
                        "segment_start_ms": seg_start,
                        "segment_end_ms": seg_end,
                        "frame_start": None,
                        "frame_end": None,
                        "mapped_start_ms": None,
                        "mapped_end_ms": None,
                        "segment_frame_coverage": False,
                    }
                )
                continue
            first = frames[indices[0]]
            last = frames[indices[-1]]
            exact_start = _camera_time_ms(camera, first, start_ms)
            exact_end = _camera_time_ms(camera, last, start_ms)
            camera_segments.append(
                {
                    "camera_id": camera["id"],
                    "segment_start_ms": seg_start,
                    "segment_end_ms": seg_end,
                    "fps": float(camera["fps"]),
                    "frame_start": int(indices[0]),
                    "frame_end": int(indices[-1]),
                    "mapped_start_ms": round_ms(exact_start),
                    "mapped_end_ms": round_ms(exact_end),
                    "exact_start_ms": clean_number(exact_start),
                    "exact_end_ms": clean_number(exact_end),
                    "boundary_error_ms": clean_number(abs(round_ms(exact_start) - exact_start)),
                    "segment_frame_coverage": True,
                }
            )
        audio_segments: list[dict[str, Any]] = []
        for track in dataset.tracks:
            start_ms = float(starts[track["id"]])
            sample_rate = int(track["sample_rate"])
            first_index = max(0, int(round((seg_start - start_ms) / 1000.0 * sample_rate)))
            last_index = min(
                int(track["sample_count"]) - 1,
                int(round((seg_end - start_ms) / 1000.0 * sample_rate)) - 1,
            )
            if last_index < first_index:
                first_index = last_index = None
            if first_index is None:
                audio_segments.append(
                    {
                        "track_id": track["id"],
                        "segment_start_ms": seg_start,
                        "segment_end_ms": seg_end,
                        "sample_start": None,
                        "sample_end": None,
                        "mapped_start_ms": None,
                        "mapped_end_ms": None,
                    }
                )
            else:
                exact_start = start_ms + first_index * 1000.0 / sample_rate
                exact_end = start_ms + last_index * 1000.0 / sample_rate
                audio_segments.append(
                    {
                        "track_id": track["id"],
                        "segment_start_ms": seg_start,
                        "segment_end_ms": seg_end,
                        "sample_start": int(first_index),
                        "sample_end": int(last_index),
                        "mapped_start_ms": round_ms(exact_start),
                        "mapped_end_ms": round_ms(exact_end),
                        "exact_start_ms": clean_number(exact_start),
                        "exact_end_ms": clean_number(exact_end),
                    }
                )
        segment_rows.append(
            {
                "segment_id": segment["id"],
                "start_ms": seg_start,
                "end_ms": seg_end,
                "duration_ms": seg_end - seg_start,
                "camera_timebase": camera_segments,
                "audio_timebase": audio_segments,
            }
        )

    return {
        "schema": "unified_timebase_mapping",
        "unit": "millisecond",
        "base_ticks_per_second": 1000,
        "cameras": camera_rows,
        "audio_tracks": audio_rows,
        "segments": segment_rows,
    }


def assign_segment(time_ms: float, segments: list[dict[str, Any]]) -> str | None:
    return _segment_for_time(time_ms, segments)

