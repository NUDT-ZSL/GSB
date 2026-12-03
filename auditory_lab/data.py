"""Deterministic sample generation and experiment loading."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .bands import DEFAULT_BARK_EDGES_HZ
from .masking import MaskingModelConfig
from .transforms import TRANSFORMS


DEFAULT_EXPERIMENT = {
    "schema_version": "1.0",
    "experiment_id": "lab_mix_v1",
    "description": "Known 1 kHz / 5 kHz tones, broadband noise, and a short pulse.",
    "sample_file": "data/lab_mix_v1.npz",
    "sample_id": "lab_mix_v1",
    "sample_rate_hz": 48000,
    "duration_seconds": 2.048,
    "sample_dtype": "int16",
    "generator_seed": 20261204,
    "full_scale_spl_db": 100.0,
    "events": [
        {
            "id": "tone_1000hz",
            "kind": "pure_tone",
            "frequency_hz": 1000.0,
            "start_seconds": 0.512,
            "end_seconds": 0.768,
            "amplitude": 0.080,
            "phase_radians": 0.0,
        },
        {
            "id": "tone_5000hz",
            "kind": "pure_tone",
            "frequency_hz": 5000.0,
            "start_seconds": 1.024,
            "end_seconds": 1.280,
            "amplitude": 0.050,
            "phase_radians": 0.0,
        },
        {
            "id": "broadband_noise",
            "kind": "broadband_noise",
            "start_seconds": 0.0,
            "end_seconds": 2.048,
            "rms_amplitude": 0.004,
        },
        {
            "id": "short_pulse",
            "kind": "short_pulse",
            "start_seconds": 1.536,
            "amplitude": 0.90,
            "width_samples": 1,
        },
    ],
    "model": MaskingModelConfig().as_dict(),
    "candidates": [
        {
            "id": "fft_n128_48k",
            "transform": "int_fft_lifting",
            "frame_length": 128,
            "target_bitrate_bps": 48000,
        },
        {
            "id": "fft_n256_64k",
            "transform": "int_fft_lifting",
            "frame_length": 256,
            "target_bitrate_bps": 64000,
        },
        {
            "id": "fft_n512_96k",
            "transform": "int_fft_lifting",
            "frame_length": 512,
            "target_bitrate_bps": 96000,
        },
        {
            "id": "wht_n128_48k",
            "transform": "int_wht_sequency",
            "frame_length": 128,
            "target_bitrate_bps": 48000,
        },
        {
            "id": "wht_n256_64k",
            "transform": "int_wht_sequency",
            "frame_length": 256,
            "target_bitrate_bps": 64000,
        },
        {
            "id": "wht_n512_96k",
            "transform": "int_wht_sequency",
            "frame_length": 512,
            "target_bitrate_bps": 96000,
        },
    ],
}


def write_default_experiment(path: Path, overwrite: bool = False) -> Path:
    """Write the bundled deterministic experiment definition."""

    if path.exists() and not overwrite:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(DEFAULT_EXPERIMENT, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def load_experiment(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        experiment = json.load(handle)
    validate_experiment(experiment)
    return experiment


def validate_experiment(experiment: dict[str, Any]) -> None:
    required = {
        "schema_version",
        "experiment_id",
        "sample_file",
        "sample_id",
        "sample_rate_hz",
        "duration_seconds",
        "events",
        "model",
        "candidates",
    }
    missing = sorted(required - set(experiment))
    if missing:
        raise ValueError(f"experiment is missing required fields: {missing}")
    sample_rate = int(experiment["sample_rate_hz"])
    duration = float(experiment["duration_seconds"])
    sample_count = duration * sample_rate
    if abs(sample_count - round(sample_count)) > 1e-9:
        raise ValueError("duration_seconds must correspond to an integer sample count")
    MaskingModelConfig.from_dict(experiment["model"])
    candidates = experiment["candidates"]
    if not candidates:
        raise ValueError("at least one candidate configuration is required")
    seen_ids: set[str] = set()
    for candidate in candidates:
        required_candidate = {"id", "transform", "frame_length", "target_bitrate_bps"}
        missing_candidate = sorted(required_candidate - set(candidate))
        if missing_candidate:
            raise ValueError(
                f"candidate {candidate.get('id', '?')} is missing {missing_candidate}"
            )
        if candidate["id"] in seen_ids:
            raise ValueError(f"duplicate candidate id {candidate['id']!r}")
        seen_ids.add(candidate["id"])
        frame_length = int(candidate["frame_length"])
        if frame_length <= 0 or frame_length & (frame_length - 1):
            raise ValueError("frame_length must be a positive power of two")
        if candidate["transform"] not in TRANSFORMS:
            raise ValueError(
                f"candidate {candidate['id']!r} uses unsupported transform "
                f"{candidate['transform']!r}"
            )
        if int(candidate["target_bitrate_bps"]) <= 0:
            raise ValueError("target_bitrate_bps must be positive")
    for event in experiment["events"]:
        if event.get("kind") not in {"pure_tone", "broadband_noise", "short_pulse"}:
            raise ValueError(f"unsupported event kind {event.get('kind')!r}")
        for field in ("start_seconds", "end_seconds"):
            if field in event and abs(
                event[field] * sample_rate - round(event[field] * sample_rate)
            ) > 1e-9:
                raise ValueError(f"{event.get('id')} {field} is not sample-aligned")
    if int(round(sample_count)) <= 0:
        raise ValueError("sample duration must be positive")


def _event_sample_bounds(event: dict[str, Any], sample_rate: int) -> tuple[int, int]:
    start = int(round(float(event["start_seconds"]) * sample_rate))
    end = int(round(float(event.get("end_seconds", event["start_seconds"])) * sample_rate))
    return start, end


def generate_sample(experiment: dict[str, Any]) -> np.ndarray:
    """Generate the experiment's deterministic int16 waveform."""

    sample_rate = int(experiment["sample_rate_hz"])
    sample_count = int(round(float(experiment["duration_seconds"]) * sample_rate))
    rng = np.random.default_rng(int(experiment.get("generator_seed", 0)))
    signal = np.zeros(sample_count, dtype=np.float64)
    for event in experiment["events"]:
        kind = event["kind"]
        start, end = _event_sample_bounds(event, sample_rate)
        if kind == "broadband_noise":
            desired_rms = float(event["rms_amplitude"])
            noise = rng.normal(0.0, 1.0, max(end - start, 0))
            if noise.size:
                noise *= desired_rms / max(float(np.sqrt(np.mean(noise**2))), 1e-15)
                signal[start:end] += noise
        elif kind == "pure_tone":
            frequency = float(event["frequency_hz"])
            amplitude = float(event["amplitude"])
            phase = float(event.get("phase_radians", 0.0))
            times = np.arange(start, end, dtype=np.float64) / sample_rate
            signal[start:end] += amplitude * np.sin(
                2.0 * np.pi * frequency * times + phase
            )
        elif kind == "short_pulse":
            width = max(int(event.get("width_samples", 1)), 1)
            signal[start : min(start + width, sample_count)] += float(event["amplitude"])
    samples = np.rint(np.clip(signal, -1.0, 1.0) * 32767.0).astype(np.int16)
    return samples


def sample_fingerprint(
    samples: np.ndarray, sample_rate: int, events: list[dict[str, Any]]
) -> str:
    digest = hashlib.sha256()
    digest.update(np.asarray(samples, dtype=np.int16).tobytes())
    digest.update(str(int(sample_rate)).encode("ascii"))
    digest.update(
        json.dumps(
            events, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    )
    return digest.hexdigest()


def save_sample(path: Path, experiment: dict[str, Any]) -> dict[str, Any]:
    samples = generate_sample(experiment)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        samples=samples,
        sample_rate_hz=np.asarray(int(experiment["sample_rate_hz"]), dtype=np.int64),
        sample_id=np.asarray(str(experiment["sample_id"])),
    )
    return {
        "path": str(path),
        "sample_id": str(experiment["sample_id"]),
        "sample_rate_hz": int(experiment["sample_rate_hz"]),
        "sample_count": int(samples.size),
        "sample_dtype": "int16",
        "fingerprint_sha256": sample_fingerprint(
            samples, int(experiment["sample_rate_hz"]), experiment["events"]
        ),
    }


def ensure_sample_file(
    experiment: dict[str, Any], root: Path
) -> tuple[np.ndarray, dict[str, Any]]:
    """Load the sample, generating it deterministically when absent."""

    sample_path = root / str(experiment["sample_file"])
    if not sample_path.exists():
        save_sample(sample_path, experiment)
    with np.load(sample_path, allow_pickle=False) as archive:
        samples = np.asarray(archive["samples"], dtype=np.int16)
        sample_rate = int(archive["sample_rate_hz"])
        sample_id = str(archive["sample_id"])
    expected_rate = int(experiment["sample_rate_hz"])
    if sample_rate != expected_rate:
        raise ValueError(
            f"sample rate mismatch: file={sample_rate}, experiment={expected_rate}"
        )
    if sample_id != str(experiment["sample_id"]):
        raise ValueError("sample id does not match the experiment definition")
    metadata = {
        "path": str(sample_path),
        "sample_id": sample_id,
        "sample_rate_hz": sample_rate,
        "sample_count": int(samples.size),
        "sample_dtype": "int16",
        "fingerprint_sha256": sample_fingerprint(
            samples, sample_rate, experiment["events"]
        ),
    }
    return samples, metadata


def candidate_signature(
    experiment: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, Any]:
    return {
        "experiment_id": experiment["experiment_id"],
        "candidate_id": candidate["id"],
        "transform": candidate["transform"],
        "frame_length": int(candidate["frame_length"]),
        "target_bitrate_bps": int(candidate["target_bitrate_bps"]),
        "sample_rate_hz": int(experiment["sample_rate_hz"]),
        "model": MaskingModelConfig.from_dict(experiment["model"]).as_dict(),
        "critical_band_edges_hz": list(DEFAULT_BARK_EDGES_HZ),
    }

