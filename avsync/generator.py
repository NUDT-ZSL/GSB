from __future__ import annotations

import math
import shutil
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import DATASET_SCHEMA_VERSION, UNIFIED_TIMEBASE_UNIT
from .util import clean_number, dumps_canonical, safe_relpath, write_json, write_jsonl


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261203
    cameras: int = 3
    segments: int = 4
    fps: tuple[float, ...] = (25.0, 30.0, 24.0)
    offset_min_ms: float = 0.0
    offset_max_ms: float = 600.0
    audio_tracks: int = 3
    sample_rate: int = 48000
    segment_duration_ms: int = 3000
    show_start_ms: int = 1000
    pre_tail_ms: int = 1200
    anchors_per_segment: int = 4
    anchor_spacing_ms: int = 700
    anchor_first_ms: int = 600
    bias_max_ms: int = 28
    discrete_camera_index: int = 1
    discrete_segment_index: int = 2
    discrete_amplitude_ms: int = 32

    def fps_tuple(self) -> tuple[float, ...]:
        if not self.fps:
            return (25.0,)
        return self.fps

    def normalized(self) -> "GeneratorConfig":
        if self.cameras < 1:
            raise ValueError("cameras must be >= 1")
        if self.segments < 1:
            raise ValueError("segments must be >= 1")
        if self.audio_tracks < 1:
            raise ValueError("audio_tracks must be >= 1")
        if self.sample_rate < 8000:
            raise ValueError("sample_rate must be >= 8000")
        if self.segment_duration_ms < 500:
            raise ValueError("segment_duration_ms must be >= 500")
        if self.offset_min_ms > self.offset_max_ms:
            raise ValueError("offset_min_ms must be <= offset_max_ms")
        if self.anchors_per_segment < 1:
            raise ValueError("anchors_per_segment must be >= 1")
        fps = tuple(float(v) for v in self.fps_tuple() if v > 0)
        if not fps:
            raise ValueError("at least one positive frame rate is required")
        return GeneratorConfig(
            seed=int(self.seed),
            cameras=int(self.cameras),
            segments=int(self.segments),
            fps=fps,
            offset_min_ms=float(self.offset_min_ms),
            offset_max_ms=float(self.offset_max_ms),
            audio_tracks=int(self.audio_tracks),
            sample_rate=int(self.sample_rate),
            segment_duration_ms=int(self.segment_duration_ms),
            show_start_ms=int(self.show_start_ms),
            pre_tail_ms=int(self.pre_tail_ms),
            anchors_per_segment=int(self.anchors_per_segment),
            anchor_spacing_ms=int(self.anchor_spacing_ms),
            anchor_first_ms=int(self.anchor_first_ms),
            bias_max_ms=int(self.bias_max_ms),
            discrete_camera_index=int(self.discrete_camera_index),
            discrete_segment_index=int(self.discrete_segment_index),
            discrete_amplitude_ms=int(self.discrete_amplitude_ms),
        )


def _uniform_ms(rng: np.random.Generator, low: float, high: float) -> float:
    if high <= low:
        return clean_number(low)
    return clean_number(float(rng.uniform(low, high)))


def _segment_definitions(config: GeneratorConfig) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for segment_index in range(config.segments):
        start_ms = config.show_start_ms + segment_index * config.segment_duration_ms
        end_ms = start_ms + config.segment_duration_ms
        anchors: list[float] = []
        for anchor_index in range(config.anchors_per_segment):
            anchor_ms = (
                start_ms
                + config.anchor_first_ms
                + anchor_index * config.anchor_spacing_ms
            )
            if anchor_ms < end_ms - 80:
                anchors.append(float(anchor_ms))
        segments.append(
            {
                "id": f"seg{segment_index}",
                "index": segment_index,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "anchor_beats_ms": anchors,
            }
        )
    return segments


def _camera_visual_offsets(
    rng: np.random.Generator,
    config: GeneratorConfig,
    camera_index: int,
    segment_index: int,
    beat_count: int,
) -> tuple[float, list[float]]:
    if config.bias_max_ms <= 0:
        base_bias = 0.0
    else:
        base_bias = clean_number(float(rng.uniform(-config.bias_max_ms, config.bias_max_ms)))
    jitter = [0.0] * beat_count
    if (
        camera_index == config.discrete_camera_index
        and segment_index == config.discrete_segment_index
        and beat_count > 1
        and config.discrete_amplitude_ms > 0
    ):
        amplitude = float(config.discrete_amplitude_ms)
        pattern = [-amplitude, amplitude]
        jitter = [pattern[i % 2] for i in range(beat_count)]
    offsets = [clean_number(base_bias + value) for value in jitter]
    effective = clean_number(float(np.mean(offsets))) if offsets else base_bias
    return effective, offsets


def _synthesize_audio(
    config: GeneratorConfig,
    rng: np.random.Generator,
    start_ms: float,
    duration_ms: float,
    beats_ms: list[float],
) -> tuple[np.ndarray, np.ndarray]:
    sample_rate = config.sample_rate
    sample_count = max(1, int(math.ceil(duration_ms / 1000.0 * sample_rate)))
    signal = rng.standard_normal(sample_count).astype(np.float64) * 0.0012
    slow = np.arange(sample_count, dtype=np.float64) / sample_rate
    signal += 0.0025 * np.sin(2.0 * np.pi * 37.0 * slow)
    signal += 0.0018 * np.sin(2.0 * np.pi * 113.0 * slow + 0.7)

    transient_length = max(8, int(0.070 * sample_rate))
    tau = np.arange(transient_length, dtype=np.float64) / sample_rate
    attack = 1.0 - np.exp(-tau / 0.00055)
    decay = np.exp(-tau / 0.018)
    tonal = (
        0.62 * np.sin(2.0 * np.pi * 165.0 * tau)
        + 0.31 * np.sin(2.0 * np.pi * 92.0 * tau + 0.4)
        + 0.16 * np.sin(2.0 * np.pi * 355.0 * tau + 1.1)
    )
    burst = rng.standard_normal(transient_length) * np.exp(-tau / 0.0032) * 0.20
    transient = (tonal * decay + burst) * attack

    for beat_ms in beats_ms:
        local_ms = beat_ms - start_ms
        if local_ms < 0 or local_ms >= duration_ms:
            continue
        onset = int(round(local_ms / 1000.0 * sample_rate))
        if onset >= sample_count:
            continue
        length = min(transient_length, sample_count - onset)
        signal[onset : onset + length] += transient[:length]

    peak = float(np.max(np.abs(signal))) if signal.size else 0.0
    if peak > 0:
        signal = signal * (0.82 / peak)
    pcm = np.clip(np.rint(signal * 32767.0), -32768, 32767).astype("<i2")
    return pcm, signal


def _write_wav(path: Path, config: GeneratorConfig, pcm: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(config.sample_rate)
        handle.writeframes(pcm.tobytes())


def _frame_rows(
    config: GeneratorConfig,
    rng: np.random.Generator,
    camera_index: int,
    start_ms: float,
    end_ms: float,
    fps: float,
    segment_offsets: dict[str, list[float]],
    segment_beats: dict[str, list[float]],
) -> list[dict[str, Any]]:
    period_ms = 1000.0 / fps
    frame_count = max(1, int(math.floor((end_ms - start_ms) / period_ms)) + 1)
    local_times = np.arange(frame_count, dtype=np.float64) * period_ms
    absolute_times = start_ms + local_times

    brightness = (
        0.48
        + 0.018 * np.sin(2.0 * np.pi * 0.13 * local_times / 1000.0)
        + 0.006 * np.sin(2.0 * np.pi * 0.47 * local_times / 1000.0 + camera_index)
    )
    brightness += rng.standard_normal(frame_count) * 0.0022
    action_x = (
        0.50
        + 0.035 * np.sin(2.0 * np.pi * 0.09 * local_times / 1000.0 + camera_index * 0.8)
        + rng.standard_normal(frame_count) * 0.002
    )
    action_y = (
        0.50
        + 0.028 * np.cos(2.0 * np.pi * 0.11 * local_times / 1000.0 + camera_index * 0.5)
        + rng.standard_normal(frame_count) * 0.002
    )
    action_w = 0.30 + 0.004 * np.sin(2.0 * np.pi * 0.05 * local_times / 1000.0)
    action_h = 0.26 + 0.003 * np.cos(2.0 * np.pi * 0.07 * local_times / 1000.0 + 0.4)

    sigma_ms = 20.0
    for segment_id, offsets in segment_offsets.items():
        for beat_ms, offset_ms in zip(segment_beats[segment_id], offsets):
            event_ms = beat_ms + offset_ms
            delta_ms = absolute_times - event_ms
            bump = np.exp(-0.5 * np.square(delta_ms / sigma_ms))
            brightness += 0.27 * bump
            action_x += 0.014 * bump
            action_y -= 0.010 * bump
            action_w += 0.018 * bump
            action_h += 0.012 * bump

    rows: list[dict[str, Any]] = []
    for index in range(frame_count):
        x = float(action_x[index])
        y = float(action_y[index])
        w = float(action_w[index])
        h = float(action_h[index])
        rows.append(
            {
                "frame": index,
                "pts_ms": clean_number(local_times[index]),
                "absolute_ms": clean_number(absolute_times[index]),
                "brightness": clean_number(brightness[index]),
                "action_bbox": [
                    clean_number(x - w / 2.0),
                    clean_number(y - h / 2.0),
                    clean_number(w),
                    clean_number(h),
                ],
            }
        )
    return rows


def generate_dataset(out_dir: str | Path, config: GeneratorConfig) -> dict[str, Any]:
    config = config.normalized()
    target = Path(out_dir)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(config.seed)
    segments = _segment_definitions(config)
    show_end_ms = segments[-1]["end_ms"]
    recording_end_ms = show_end_ms + config.pre_tail_ms
    beats_ms = [
        float(beat)
        for segment in segments
        for beat in segment["anchor_beats_ms"]
    ]

    camera_records: list[dict[str, Any]] = []
    video_dir = target / "video"
    video_dir.mkdir(parents=True, exist_ok=True)
    for camera_index in range(config.cameras):
        fps = float(config.fps_tuple()[camera_index % len(config.fps_tuple())])
        start_ms = _uniform_ms(rng, config.offset_min_ms, config.offset_max_ms)
        duration_ms = recording_end_ms - start_ms
        frame_count = max(1, int(math.floor(duration_ms / (1000.0 / fps))) + 1)
        end_ms = start_ms + (frame_count - 1) * (1000.0 / fps)
        segment_offsets: dict[str, list[float]] = {}
        segment_biases: dict[str, float] = {}
        segment_beats: dict[str, list[float]] = {}
        for segment in segments:
            beats = [float(value) for value in segment["anchor_beats_ms"]]
            effective, offsets = _camera_visual_offsets(
                rng, config, camera_index, int(segment["index"]), len(beats)
            )
            segment_beats[str(segment["id"])] = beats
            segment_offsets[str(segment["id"])] = offsets
            segment_biases[str(segment["id"])] = effective

        camera_id = f"cam{camera_index}"
        rows = _frame_rows(
            config,
            rng,
            camera_index,
            start_ms,
            end_ms,
            fps,
            segment_offsets,
            segment_beats,
        )
        frame_file = video_dir / f"{camera_id}_frames.jsonl"
        write_jsonl(frame_file, rows)
        clapper_truth: list[dict[str, Any]] = []
        for segment in segments:
            segment_id = str(segment["id"])
            for anchor_index, (beat, offset) in enumerate(
                zip(segment_beats[segment_id], segment_offsets[segment_id])
            ):
                clapper_truth.append(
                    {
                        "camera_id": camera_id,
                        "segment_id": segment_id,
                        "beat_index": anchor_index,
                        "time_ms": clean_number(beat + offset),
                        "declared_segment_bias_ms": segment_biases[segment_id],
                    }
                )
        resolution = [640, 360]
        camera_records.append(
            {
                "id": camera_id,
                "index": camera_index,
                "fps": fps,
                "resolution": resolution,
                "start_ms": start_ms,
                "end_ms": clean_number(end_ms),
                "frame_count": frame_count,
                "frame_metadata": safe_relpath(target, frame_file),
                "segment_bias_ms": segment_biases,
                "anchor_offsets_ms": segment_offsets,
                "clapper_truth": clapper_truth,
            }
        )

    audio_dir = target / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    audio_records: list[dict[str, Any]] = []
    audio_annotations: list[dict[str, Any]] = []
    for track_index in range(config.audio_tracks):
        start_ms = _uniform_ms(rng, config.offset_min_ms, config.offset_max_ms)
        duration_ms = recording_end_ms - start_ms
        track_rng = np.random.default_rng(config.seed + 10007 * (track_index + 1))
        pcm, _signal = _synthesize_audio(
            config, track_rng, start_ms, duration_ms, beats_ms
        )
        track_id = f"track{track_index}"
        wav_path = audio_dir / f"{track_id}.wav"
        _write_wav(wav_path, config, pcm)
        sample_count = int(pcm.size)
        end_ms = start_ms + sample_count * 1000.0 / config.sample_rate
        audio_records.append(
            {
                "id": track_id,
                "index": track_index,
                "file": safe_relpath(target, wav_path),
                "sample_rate": config.sample_rate,
                "channels": 1,
                "bit_depth": 16,
                "encoding": "PCM",
                "start_ms": start_ms,
                "end_ms": clean_number(end_ms),
                "sample_count": sample_count,
            }
        )
        for beat_index, beat_ms in enumerate(beats_ms):
            segment_id = next(
                str(segment["id"])
                for segment in segments
                if float(segment["start_ms"]) <= beat_ms < float(segment["end_ms"])
            )
            audio_annotations.append(
                {
                    "track_id": track_id,
                    "beat_index": beat_index,
                    "segment_id": segment_id,
                    "time_ms": clean_number(beat_ms),
                    "annotation_type": "human_beat",
                }
            )

    annotation_file = target / "annotations" / "audio_beats.json"
    write_json(
        annotation_file,
        {
            "schema": "audio_beat_annotations",
            "schema_version": DATASET_SCHEMA_VERSION,
            "unit": UNIFIED_TIMEBASE_UNIT,
            "beats": audio_annotations,
        },
    )
    clapper_truth_file = target / "annotations" / "clapper_truth.json"
    write_json(
        clapper_truth_file,
        {
            "schema": "clapper_ground_truth",
            "schema_version": DATASET_SCHEMA_VERSION,
            "unit": UNIFIED_TIMEBASE_UNIT,
            "events": [
                event
                for camera in camera_records
                for event in camera["clapper_truth"]
            ],
            "note": "Ground truth only; the analyzer does not read this file.",
        },
    )

    fingerprint_input = {
        "seed": config.seed,
        "cameras": camera_records,
        "audio_tracks": audio_records,
        "segments": segments,
        "beats_ms": beats_ms,
    }
    version_digest = __import__("hashlib").sha256(
        dumps_canonical(fingerprint_input).encode("utf-8")
    ).hexdigest()

    manifest = {
        "schema": "multicamera_show_dataset",
        "schema_version": DATASET_SCHEMA_VERSION,
        "unit": UNIFIED_TIMEBASE_UNIT,
        "generator": {
            "name": "avsync deterministic sample generator",
            "seed": config.seed,
            "config": {
                "cameras": config.cameras,
                "segments": config.segments,
                "fps": list(config.fps_tuple()),
                "offset_range_ms": [config.offset_min_ms, config.offset_max_ms],
                "audio_tracks": config.audio_tracks,
                "sample_rate": config.sample_rate,
                "segment_duration_ms": config.segment_duration_ms,
                "show_start_ms": config.show_start_ms,
                "pre_tail_ms": config.pre_tail_ms,
                "anchors_per_segment": config.anchors_per_segment,
                "anchor_spacing_ms": config.anchor_spacing_ms,
                "anchor_first_ms": config.anchor_first_ms,
                "bias_max_ms": config.bias_max_ms,
                "discrete_camera_index": config.discrete_camera_index,
                "discrete_segment_index": config.discrete_segment_index,
                "discrete_amplitude_ms": config.discrete_amplitude_ms,
            },
        },
        "content_digest": version_digest,
        "show": {
            "start_ms": config.show_start_ms,
            "end_ms": show_end_ms,
        },
        "segments": [
            {
                "id": segment["id"],
                "index": segment["index"],
                "start_ms": segment["start_ms"],
                "end_ms": segment["end_ms"],
                "anchor_beats_ms": segment["anchor_beats_ms"],
            }
            for segment in segments
        ],
        "cameras": [
            {
                key: value
                for key, value in camera.items()
                if key != "clapper_truth"
            }
            for camera in camera_records
        ],
        "audio_tracks": audio_records,
        "annotations": {
            "audio_beats": safe_relpath(target, annotation_file),
            "clapper_truth": safe_relpath(target, clapper_truth_file),
        },
        "truth": {
            "camera_start_ms": {
                camera["id"]: camera["start_ms"] for camera in camera_records
            },
            "audio_start_ms": {
                track["id"]: track["start_ms"] for track in audio_records
            },
            "segment_bias_ms": {
                camera["id"]: camera["segment_bias_ms"]
                for camera in camera_records
            },
            "anchor_offsets_ms": {
                camera["id"]: camera["anchor_offsets_ms"]
                for camera in camera_records
            },
        },
    }
    manifest_path = target / "manifest.json"
    write_json(manifest_path, manifest)
    return manifest

