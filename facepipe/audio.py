"""WAV track parsing, frame features, F0 interpolation and emotion conditioning."""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import FacePipeError
from .util import clip, read_json


@dataclass
class Track:
    name: str
    path: Path
    gain: float
    samples: np.ndarray
    sample_rate: int


@dataclass
class AudioAnalysis:
    frame_shift_seconds: float
    window_seconds: float
    sample_rate: int
    frame_count: int
    times: np.ndarray
    track_energies: dict[str, np.ndarray]
    track_f0_raw: dict[str, np.ndarray]
    track_log_f0_interpolated: dict[str, np.ndarray]
    combined_log_f0: np.ndarray
    combined_f0_hz: np.ndarray
    energy_norm: dict[str, np.ndarray]
    combined_energy_norm: np.ndarray
    f0_norm: np.ndarray


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frame_count = handle.getnframes()
            raw = handle.readframes(frame_count)
    except FileNotFoundError:
        raise FacePipeError("E_INPUT", "missing audio track", {"missing": [str(path)]}) from None
    except (wave.Error, OSError) as exc:
        raise FacePipeError(
            "E_INPUT", f"cannot read WAV track: {exc}", {"entry": str(path)}
        ) from None

    if sample_width == 1:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        data = (data - 128.0) / 128.0
    elif sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 3:
        bytes_data = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        signed = (
            bytes_data[:, 0].astype(np.int32)
            | (bytes_data[:, 1].astype(np.int32) << 8)
            | (bytes_data[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        data = signed.astype(np.float64) / 8388608.0
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise FacePipeError(
            "E_INPUT", f"unsupported WAV sample width: {sample_width}",
            {"entry": str(path)},
        )
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if sample_rate <= 0:
        raise FacePipeError(
            "E_INPUT", "WAV sample rate must be positive", {"entry": str(path)}
        )
    return data, sample_rate


def load_audio_tracks(audio_dir: Path, manifest_path: Path) -> tuple[list[Track], dict[str, Any]]:
    try:
        manifest = read_json(manifest_path)
    except FileNotFoundError:
        raise FacePipeError(
            "E_INPUT", "missing audio manifest", {"missing": [str(manifest_path)]}
        ) from None
    except (OSError, ValueError) as exc:
        raise FacePipeError(
            "E_INPUT", f"cannot parse audio manifest: {exc}", {"entry": str(manifest_path)}
        ) from None

    raw_tracks = manifest.get("tracks")
    if not isinstance(raw_tracks, list) or not raw_tracks:
        raise FacePipeError(
            "E_INPUT",
            "audio manifest requires a non-empty tracks array",
            {"entry": str(manifest_path)},
        )
    tracks: list[Track] = []
    seen_names: set[str] = set()
    for index, item in enumerate(raw_tracks):
        if not isinstance(item, dict):
            raise FacePipeError(
                "E_INPUT",
                f"audio track[{index}] must be an object",
                {"entry": f"{manifest_path}:tracks[{index}]"},
            )
        if "name" not in item or "path" not in item:
            raise FacePipeError(
                "E_INPUT",
                f"audio track[{index}] requires name and path",
                {"entry": f"{manifest_path}:tracks[{index}]"},
            )
        name = str(item["name"])
        if not name or name in seen_names:
            raise FacePipeError(
                "E_INPUT",
                f"audio track name is empty or duplicated: {name}",
                {"entry": f"{manifest_path}:tracks[{index}]"},
            )
        seen_names.add(name)
        relative = str(item["path"])
        path = audio_dir / relative
        if not path.is_file():
            raise FacePipeError(
                "E_INPUT", "missing audio track", {"missing": [str(path)]}
            )
        try:
            gain = float(item.get("gain", 1.0))
        except (TypeError, ValueError):
            raise FacePipeError(
                "E_INPUT", f"invalid audio track gain: {name}", {"entry": str(path)}
            ) from None
        if not math.isfinite(gain):
            raise FacePipeError(
                "E_INPUT", f"non-finite audio track gain: {name}", {"entry": str(path)}
            )
        samples, sample_rate = _read_wav(path)
        tracks.append(
            Track(
                name=name,
                path=path,
                gain=gain,
                samples=samples * gain,
                sample_rate=sample_rate,
            )
        )
    return tracks, manifest


def _frame_slice(
    samples: np.ndarray,
    sample_rate: int,
    time_seconds: float,
    window_samples: int,
) -> np.ndarray:
    center = int(round(time_seconds * sample_rate))
    start = center - window_samples // 2
    stop = start + window_samples
    output = np.zeros(window_samples, dtype=np.float64)
    source_start = max(0, start)
    source_stop = min(len(samples), stop)
    if source_stop > source_start:
        dest_start = source_start - start
        output[dest_start : dest_start + (source_stop - source_start)] = samples[
            source_start:source_stop
        ]
    return output


def _estimate_f0(frame: np.ndarray, sample_rate: int, min_hz: float, max_hz: float) -> float:
    if frame.size == 0 or float(np.sqrt(np.mean(frame * frame))) < 1e-5:
        return 0.0
    centered = frame - float(np.mean(frame))
    energy = float(np.dot(centered, centered))
    if energy <= 1e-12:
        return 0.0
    window = np.hanning(len(centered))
    weighted = centered * window
    correlation = np.correlate(weighted, weighted, mode="full")[len(weighted) - 1 :]
    if correlation[0] <= 1e-15:
        return 0.0
    correlation = correlation / correlation[0]
    min_lag = max(2, int(math.floor(sample_rate / max_hz)))
    max_lag = min(len(centered) - 2, int(math.ceil(sample_rate / min_hz)))
    if max_lag <= min_lag:
        return 0.0
    search = correlation[min_lag : max_lag + 1]
    best_offset = int(np.argmax(search))
    best_lag = min_lag + best_offset
    peak = float(search[best_offset])
    if peak < 0.30:
        return 0.0
    # Parabolic interpolation around the selected autocorrelation peak.
    if 1 <= best_lag < len(correlation) - 1:
        left, middle, right = (
            float(correlation[best_lag - 1]),
            float(correlation[best_lag]),
            float(correlation[best_lag + 1]),
        )
        denominator = left - 2.0 * middle + right
        if abs(denominator) > 1e-15:
            shift = 0.5 * (left - right) / denominator
            if abs(shift) <= 0.5:
                best_lag += shift
    return sample_rate / max(float(best_lag), 1e-9)


def _interpolate_silent_f0(raw_f0: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    log_f0 = np.zeros_like(raw_f0, dtype=np.float64)
    voiced = raw_f0 > 0.0
    log_f0[voiced] = np.log(raw_f0[voiced])
    filled = log_f0.copy()
    indices = np.flatnonzero(voiced)
    if indices.size == 0:
        return log_f0, filled
    if indices.size == 1:
        # A single voiced island has no pair to interpolate from; leave silence at zero.
        return log_f0, filled
    for left, right in zip(indices[:-1], indices[1:]):
        if right <= left + 1:
            continue
        step = (log_f0[right] - log_f0[left]) / (right - left)
        filled[left + 1 : right] = log_f0[left] + step * np.arange(1, right - left)
    return log_f0, filled


def analyze_audio(
    tracks: list[Track],
    manifest: dict[str, Any],
    *,
    frame_shift_seconds: float,
) -> AudioAnalysis:
    if not math.isfinite(frame_shift_seconds) or frame_shift_seconds <= 0.0:
        raise FacePipeError("E_INPUT", "frame shift must be a positive number", {})
    sample_rates = {track.sample_rate for track in tracks}
    if len(sample_rates) != 1:
        raise FacePipeError(
            "E_INPUT",
            "all audio tracks must share one sample rate",
            {"sample_rates": sorted(sample_rates)},
        )
    sample_rate = sample_rates.pop()
    hop_samples = int(round(frame_shift_seconds * sample_rate))
    if hop_samples <= 0:
        raise FacePipeError(
            "E_INPUT",
            "frame shift is shorter than one audio sample",
            {"sample_rate": sample_rate},
        )
    effective_shift = hop_samples / sample_rate
    try:
        window_seconds = float(manifest.get("window_seconds", 2.0 * effective_shift))
    except (TypeError, ValueError):
        raise FacePipeError(
            "E_INPUT", "audio window_seconds must be numeric", {"entry": "audio/manifest.json"}
        ) from None
    if not math.isfinite(window_seconds) or window_seconds <= 0.0:
        raise FacePipeError(
            "E_INPUT", "audio window_seconds must be positive", {"entry": "audio/manifest.json"}
        )
    window_samples = int(round(window_seconds * sample_rate))
    window_samples = max(2, window_samples)
    duration = max(len(track.samples) / sample_rate for track in tracks)
    frame_count = int(math.floor((duration - 1e-9) / effective_shift)) + 1
    if frame_count <= 0:
        raise FacePipeError("E_INPUT", "audio tracks contain no usable frames", {})
    times = np.arange(frame_count, dtype=np.float64) * effective_shift

    try:
        energy_reference = float(manifest.get("energy_reference", 0.25))
    except (TypeError, ValueError):
        raise FacePipeError(
            "E_INPUT", "audio energy_reference must be numeric", {"entry": "audio/manifest.json"}
        ) from None
    if not math.isfinite(energy_reference) or energy_reference <= 0.0:
        raise FacePipeError(
            "E_INPUT", "audio energy_reference must be positive", {"entry": "audio/manifest.json"}
        )
    min_f0 = float(manifest.get("f0_min_hz", 60.0))
    max_f0 = float(manifest.get("f0_max_hz", 400.0))
    if min_f0 <= 0.0 or max_f0 <= min_f0:
        raise FacePipeError(
            "E_INPUT", "invalid F0 search range", {"f0_min_hz": min_f0, "f0_max_hz": max_f0}
        )

    raw_f0: dict[str, np.ndarray] = {}
    interpolated: dict[str, np.ndarray] = {}
    energies: dict[str, np.ndarray] = {}
    energy_norm: dict[str, np.ndarray] = {}
    for track in tracks:
        energy = np.empty(frame_count, dtype=np.float64)
        f0 = np.empty(frame_count, dtype=np.float64)
        for frame_id, time_seconds in enumerate(times):
            frame = _frame_slice(track.samples, sample_rate, float(time_seconds), window_samples)
            energy[frame_id] = float(np.mean(frame * frame))
            f0[frame_id] = _estimate_f0(frame, sample_rate, min_f0, max_f0)
        _, filled = _interpolate_silent_f0(f0)
        raw_f0[track.name] = f0
        interpolated[track.name] = filled
        energies[track.name] = energy
        energy_norm[track.name] = np.sqrt(energy) / energy_reference

    weights = np.stack([np.sqrt(energies[track.name]) for track in tracks], axis=1)
    logs = np.stack([interpolated[track.name] for track in tracks], axis=1)
    weighted_logs = logs * weights
    weight_sum = np.sum(weights, axis=1)
    combined_log = np.zeros(frame_count, dtype=np.float64)
    valid = (weight_sum > 1e-12) & (np.any(logs > 0.0, axis=1))
    combined_log[valid] = weighted_logs[valid].sum(axis=1) / weight_sum[valid]
    _, combined_log = _interpolate_silent_f0(np.where(combined_log > 0.0, np.exp(combined_log), 0.0))
    combined_f0 = np.where(combined_log > 0.0, np.exp(combined_log), 0.0)
    combination_weights = weights / np.maximum(weight_sum[:, None], 1e-12)
    combined_energy = np.sqrt(
        np.sum(np.stack([energies[t.name] for t in tracks], axis=1) * combination_weights, axis=1)
    )
    combined_energy_norm = combined_energy / energy_reference
    f0_norm = np.zeros(frame_count, dtype=np.float64)
    voiced = combined_log > 0.0
    log_min = math.log(min_f0)
    log_span = math.log(max_f0) - log_min
    f0_norm[voiced] = np.clip((combined_log[voiced] - log_min) / log_span, 0.0, 1.0)

    return AudioAnalysis(
        frame_shift_seconds=effective_shift,
        window_seconds=window_seconds,
        sample_rate=sample_rate,
        frame_count=frame_count,
        times=times,
        track_energies=energies,
        track_f0_raw=raw_f0,
        track_log_f0_interpolated=interpolated,
        combined_log_f0=combined_log,
        combined_f0_hz=combined_f0,
        energy_norm={name: np.clip(values, 0.0, 1.0) for name, values in energy_norm.items()},
        combined_energy_norm=np.clip(combined_energy_norm, 0.0, 1.0),
        f0_norm=f0_norm,
    )


def load_emotion(
    path: Path,
    times: np.ndarray,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        emotion = read_json(path)
    except FileNotFoundError:
        raise FacePipeError(
            "E_INPUT", "missing emotion annotation file", {"missing": [str(path)]}
        ) from None
    except (OSError, ValueError) as exc:
        raise FacePipeError(
            "E_INPUT", f"cannot parse emotion annotation: {exc}", {"entry": str(path)}
        ) from None
    profiles = emotion.get("profiles")
    segments = emotion.get("segments")
    if not isinstance(profiles, dict) or not profiles:
        raise FacePipeError(
            "E_INPUT",
            "emotion file requires a non-empty profiles object",
            {"entry": str(path)},
        )
    if not isinstance(segments, list) or not segments:
        raise FacePipeError(
            "E_INPUT",
            "emotion file requires a non-empty segments array",
            {"entry": str(path)},
        )

    normalized_segments: list[dict[str, Any]] = []
    for index, segment in enumerate(segments):
        where = f"{path}:segments[{index}]"
        if not isinstance(segment, dict):
            raise FacePipeError(
                "E_INPUT", f"emotion segment must be an object: {where}", {"entry": where}
            )
        for field in ("start_sec", "end_sec", "label", "intensity"):
            if field not in segment:
                raise FacePipeError(
                    "E_INPUT", f"emotion segment missing {field}", {"entry": where}
                )
        label = str(segment["label"])
        if label not in profiles:
            raise FacePipeError(
                "E_INPUT",
                f"emotion label has no profile: {label}",
                {"entry": where},
            )
        try:
            start = float(segment["start_sec"])
            end = float(segment["end_sec"])
            intensity = float(segment["intensity"])
        except (TypeError, ValueError):
            raise FacePipeError(
                "E_INPUT", "emotion times/intensity must be numeric", {"entry": where}
            ) from None
        if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(intensity)):
            raise FacePipeError(
                "E_INPUT", "emotion times/intensity must be finite", {"entry": where}
            )
        if start < 0.0 or end < start:
            raise FacePipeError(
                "E_INPUT", "emotion segment interval is invalid", {"entry": where}
            )
        normalized_segments.append(
            {
                "start_sec": start,
                "end_sec": end,
                "label": label,
                "intensity": float(np.clip(intensity, 0.0, 1.0)),
            }
        )
    normalized_segments.sort(key=lambda item: (item["start_sec"], item["end_sec"], item["label"]))
    for previous, current in zip(normalized_segments[:-1], normalized_segments[1:]):
        if current["start_sec"] > previous["end_sec"] + 1e-9:
            raise FacePipeError(
                "E_INPUT",
                "emotion segments must be contiguous (no gaps or overlaps)",
                {
                    "entry": str(path),
                    "previous_end_sec": previous["end_sec"],
                    "next_start_sec": current["start_sec"],
                },
            )
        if current["start_sec"] < previous["end_sec"] - 1e-9:
            raise FacePipeError(
                "E_INPUT",
                "emotion segments must be contiguous (no gaps or overlaps)",
                {
                    "entry": str(path),
                    "previous_end_sec": previous["end_sec"],
                    "next_start_sec": current["start_sec"],
                },
            )
        if abs(current["start_sec"] - previous["end_sec"]) <= 1e-9:
            continue

    frame_emotions: list[dict[str, Any]] = []
    for frame, time_seconds in enumerate(times):
        segment = normalized_segments[-1]
        for candidate in normalized_segments:
            if candidate["start_sec"] <= float(time_seconds) < candidate["end_sec"]:
                segment = candidate
                break
        profile = profiles[segment["label"]]
        try:
            valence = float(profile.get("valence", 0.0))
            arousal = float(profile.get("arousal", 0.0))
        except (TypeError, ValueError):
            raise FacePipeError(
                "E_INPUT",
                f"emotion profile values must be numeric: {segment['label']}",
                {"entry": str(path)},
            ) from None
        frame_emotions.append(
            {
                "label": segment["label"],
                "intensity": segment["intensity"],
                "valence": float(np.clip(valence, -1.0, 1.0)),
                "arousal": float(np.clip(arousal, 0.0, 1.0)),
                "segment_index": normalized_segments.index(segment),
            }
        )
    return emotion, frame_emotions


def build_condition_vectors(
    analysis: AudioAnalysis,
    frame_emotions: list[dict[str, Any]],
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    track_names = list(analysis.track_energies)
    condition_size = 5 + len(track_names)
    vectors = np.zeros((analysis.frame_count, condition_size), dtype=np.float64)
    records: list[dict[str, Any]] = []
    for frame in range(analysis.frame_count):
        track_values = [float(analysis.energy_norm[name][frame]) for name in track_names]
        condition = [
            float(analysis.combined_energy_norm[frame]),
            analysis.f0_norm[frame],
            frame_emotions[frame]["valence"],
            frame_emotions[frame]["arousal"],
            frame_emotions[frame]["intensity"],
            *track_values,
        ]
        vectors[frame] = condition
        records.append(
            {
                "frame": frame,
                "time_sec": float(analysis.times[frame]),
                "track_energy_norm": {
                    name: float(analysis.energy_norm[name][frame]) for name in track_names
                },
                "track_f0_hz": {
                    name: float(analysis.track_f0_raw[name][frame]) for name in track_names
                },
                "combined_f0_hz": float(analysis.combined_f0_hz[frame]),
                "combined_log_f0": float(analysis.combined_log_f0[frame]),
                "f0_norm": float(analysis.f0_norm[frame]),
                "emotion": {
                    "label": frame_emotions[frame]["label"],
                    "intensity": float(frame_emotions[frame]["intensity"]),
                    "valence": float(frame_emotions[frame]["valence"]),
                    "arousal": float(frame_emotions[frame]["arousal"]),
                },
                "condition": condition,
            }
        )
    return vectors, records
