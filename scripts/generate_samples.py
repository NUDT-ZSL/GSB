#!/usr/bin/env python3
"""Generate deterministic guitar-like recordings, records, annotations and truth."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from guitar_analysis.audio_io import write_wav_mono_pcm16  # noqa: E402


SEED = 20261204
SAMPLE_RATE = 48000


def _body_gain(
    frequencies: np.ndarray,
    formants_hz: list[float],
    bandwidths_hz: list[float],
    strengths: list[float] | None = None,
) -> np.ndarray:
    gain = np.ones_like(frequencies, dtype=np.float64) * 0.75
    strengths = strengths or [3.0, 3.4, 2.6]
    for centre, bandwidth, strength in zip(formants_hz, bandwidths_hz, strengths):
        half_bw = max(float(bandwidth), 8.0) * 0.5
        gain += float(strength) / (
            1.0 + ((frequencies - float(centre)) / half_bw) ** 2
        )
    return gain


def _colored_noise(
    rng: np.random.Generator,
    sample_rate: int,
    length: int,
    formants_hz: list[float],
    bandwidths_hz: list[float],
) -> np.ndarray:
    white = rng.normal(0.0, 1.0, length)
    frequencies = np.fft.rfftfreq(length, 1.0 / sample_rate)
    shaped = np.fft.irfft(
        np.fft.rfft(white) * _body_gain(frequencies, formants_hz, bandwidths_hz),
        n=length,
    )
    rms = float(np.sqrt(np.mean(shaped * shaped)))
    return shaped / max(rms, 1e-12)


def _synthesize_note(
    rng: np.random.Generator,
    sample_rate: int,
    target_hz: float,
    cents_offset: float,
    duration_s: float,
    formants_hz: list[float],
    bandwidths_hz: list[float],
    decay_db_per_harmonic: float,
    register_gain_db: float,
    vibrato_cents: float = 0.0,
    vibrato_hz: float = 5.0,
    pitch_step_cents: float = 0.0,
    silent: bool = False,
    sparse_tones: bool = False,
) -> np.ndarray:
    length = int(round(duration_s * sample_rate))
    if silent:
        return np.zeros(length, dtype=np.float64) + rng.normal(
            0.0, 1.0e-5, length
        )

    if sparse_tones:
        time_axis = np.arange(length, dtype=np.float64) / sample_rate
        frequency = target_hz * 2.0 ** (cents_offset / 1200.0)
        signal = (
            0.35 * np.sin(2.0 * np.pi * frequency * time_axis)
            + 0.25 * np.sin(2.0 * np.pi * 2.0 * frequency * time_axis)
        )
        attack = min(length, int(0.02 * sample_rate))
        if attack > 0:
            signal[:attack] *= np.linspace(0.0, 1.0, attack)
        return signal

    true_f0 = target_hz * 2.0 ** (cents_offset / 1200.0)
    time_axis = np.arange(length, dtype=np.float64) / sample_rate
    instantaneous_f0 = np.full(length, true_f0, dtype=np.float64)
    if vibrato_cents > 0:
        instantaneous_f0 *= 2.0 ** (
            vibrato_cents * np.sin(2.0 * np.pi * vibrato_hz * time_axis) / 1200.0
        )
    if pitch_step_cents != 0:
        instantaneous_f0 *= np.where(
            time_axis >= duration_s * 0.55,
            2.0 ** (pitch_step_cents / 1200.0),
            1.0,
        )
    phase = 2.0 * np.pi * np.cumsum(instantaneous_f0) / sample_rate

    harmonic = np.zeros(length, dtype=np.float64)
    fundamental_gain = float(
        _body_gain(np.asarray([true_f0]), formants_hz, bandwidths_hz)[0]
    )
    max_harmonic = min(
        int(sample_rate * 0.46 / true_f0),
        int(22.0 * 1200.0 / max(decay_db_per_harmonic, 0.1)),
        40,
    )
    for harmonic_number in range(1, max_harmonic + 1):
        frequency = harmonic_number * true_f0
        if frequency >= sample_rate * 0.46:
            break
        decay_amplitude = 10.0 ** (
            -(harmonic_number - 1) * decay_db_per_harmonic / 20.0
        )
        body_amplitude_raw = float(
            _body_gain(
                np.asarray([frequency]), formants_hz, bandwidths_hz
            )[0]
        ) / fundamental_gain
        # Keep body resonances observable in the broadband transient/noise floor
        # while preserving the declared harmonic-decay slope as an independent
        # calibration parameter.
        body_amplitude = 1.0 + 0.05 * (body_amplitude_raw - 1.0)
        amplitude = decay_amplitude * body_amplitude
        initial_phase = float(rng.uniform(0.0, 2.0 * np.pi))
        harmonic += amplitude * np.sin(harmonic_number * phase + initial_phase)

    attack = 0.035
    release = 0.08
    envelope = np.ones(length, dtype=np.float64)
    attack_samples = min(length, int(attack * sample_rate))
    release_samples = min(length, int(release * sample_rate))
    if attack_samples > 0:
        envelope[:attack_samples] = np.linspace(0.0, 1.0, attack_samples) ** 1.5
    if release_samples > 0:
        envelope[-release_samples:] = np.linspace(1.0, 0.0, release_samples) ** 1.2
    harmonic *= envelope
    harmonic_rms = float(np.sqrt(np.mean(harmonic * harmonic)))
    harmonic = harmonic / max(harmonic_rms, 1e-12) * 0.14

    transient_length = int(0.075 * sample_rate)
    transient = _colored_noise(
        rng, sample_rate, transient_length, formants_hz, bandwidths_hz
    )
    transient_envelope = np.exp(
        -np.arange(transient_length, dtype=np.float64)
        / (0.020 * sample_rate)
    )
    transient *= transient_envelope * 0.09
    transient_pad = np.zeros(length, dtype=np.float64)
    transient_pad[:transient_length] = transient[:length]

    floor_noise = _colored_noise(rng, sample_rate, length, formants_hz, bandwidths_hz)
    floor_noise *= 0.025
    register_gain = 10.0 ** (register_gain_db / 20.0)
    signal = harmonic * register_gain + transient_pad + floor_noise
    peak = float(np.max(np.abs(signal)))
    if peak > 0:
        signal = signal / peak * 0.72
    return signal


def _note_specs(cents: list[float], targets: list[float], durations: list[float]) -> list[dict[str, Any]]:
    notes = []
    cursor = 0.32
    registers = ["low", "low", "mid", "mid", "high", "high"]
    for index, (target, cents_offset, duration) in enumerate(
        zip(targets, cents, durations)
    ):
        note_id = f"{index + 1:02d}-{target:.2f}".replace(".", "p")
        start = cursor
        end = start + duration
        notes.append(
            {
                "note_id": note_id,
                "start_s": round(start, 6),
                "end_s": round(end, 6),
                "target_hz": target,
                "register": registers[index % len(registers)],
                "cents_offset": cents_offset,
                "duration_s": duration,
            }
        )
        cursor = end + 0.22
    return notes


def _annotations(
    singer: str,
    recording: str,
    notes: list[dict[str, Any]],
    declared_sample_rate: int = SAMPLE_RATE,
) -> dict[str, Any]:
    return {
        "guitar_id": singer,
        "recording": recording,
        "declared_sample_rate": declared_sample_rate,
        "notes": [
            {
                "note_id": note["note_id"],
                "start_s": note["start_s"],
                "end_s": note["end_s"],
                "target_hz": note["target_hz"],
                "register": note["register"],
            }
            for note in notes
        ],
    }


def _base_record(
    guitar_id: str,
    model: str,
    role: str,
    reference_id: str | None,
    panel_thickness: float,
    back_thickness: float,
    panel_moisture: float,
    back_moisture: float,
    panel_density: float,
    back_density: float,
) -> dict[str, Any]:
    return {
        "guitar_id": guitar_id,
        "model": model,
        "role": role,
        "reference_id": reference_id,
        "recording": f"audio/{guitar_id}.wav",
        "annotation": f"annotations/{guitar_id}.json",
        "panel": {
            "thickness_mm": panel_thickness,
            "thickness_by_region_mm": {
                "upper_bout": round(panel_thickness + 0.03, 3),
                "waist": round(panel_thickness - 0.04, 3),
                "lower_bout": round(panel_thickness + 0.01, 3),
            },
            "density_kg_m3": panel_density,
            "moisture_pct": panel_moisture,
        },
        "back": {
            "thickness_mm": back_thickness,
            "thickness_by_region_mm": {
                "upper_bout": round(back_thickness + 0.02, 3),
                "lower_bout": round(back_thickness - 0.01, 3),
            },
            "density_kg_m3": back_density,
            "moisture_pct": back_moisture,
        },
        "body": {
            "body_length_mm": 495.0,
            "upper_bout_width_mm": 285.0,
            "waist_width_mm": 238.0,
            "lower_bout_width_mm": 386.0,
            "body_depth_mm": 105.0,
            "scale_length_mm": 645.0,
        },
        "resonance_owners": {
            "F1": "panel",
            "F2": "panel",
            "F3": "back",
        },
    }


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def generate(out_dir: Path, seed: int = SEED) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = [82.41, 110.00, 146.83, 196.00, 246.94, 329.63]
    durations = [1.45, 1.40, 1.35, 1.30, 1.25, 1.20]

    scenarios: dict[str, dict[str, Any]] = {
        "REF-OM": {
            "model": "OM",
            "role": "reference",
            "reference_id": None,
            "formants": [105.0, 315.0, 630.0],
            "bandwidths": [58.0, 70.0, 90.0],
            "decay": [6.00, 6.05, 6.10, 6.18, 6.25, 6.30],
            "cents": [-1.5, 1.0, 0.5, -1.0, 1.5, 0.0],
            "register_gain_db": [0.0, 0.0, 0.5, 0.7, 1.0, 1.2],
            "panel": [3.20, 2.20, 6.50, 6.40, 390.0, 435.0],
        },
        "SYN-001": {
            "model": "SYN-OM",
            "role": "calibration",
            "reference_id": None,
            "formants": [112.0, 330.0, 650.0],
            "bandwidths": [52.0, 64.0, 82.0],
            "decay": [5.80, 5.95, 6.10, 6.25, 6.40, 6.55],
            "cents": [-4.0, 2.0, 5.0, -3.0, 4.0, -2.0],
            "register_gain_db": [0.0, 0.2, 0.7, 1.0, 1.5, 2.0],
            "panel": [3.20, 2.20, 6.50, 6.40, 390.0, 435.0],
        },
        "G-001": {
            "model": "OM",
            "role": "sample",
            "reference_id": "REF-OM",
            "formants": [109.0, 324.5, 638.0],
            "bandwidths": [62.0, 74.0, 94.0],
            "decay": [7.50, 7.55, 7.60, 7.68, 7.75, 7.82],
            "cents": [1.0, 2.0, 3.5, 2.5, 4.0, 5.5],
            "register_gain_db": [1.5, 2.0, 3.0, 4.0, 5.5, 6.5],
            "panel": [2.72, 2.20, 6.60, 6.50, 389.0, 434.0],
        },
        "G-002-moist": {
            "model": "OM",
            "role": "sample",
            "reference_id": "REF-OM",
            "formants": [100.0, 302.0, 610.0],
            "bandwidths": [66.0, 78.0, 96.0],
            "decay": [6.05, 6.10, 6.15, 6.22, 6.30, 6.35],
            "cents": [-1.0, 0.0, 1.0, 0.5, 1.5, 0.5],
            "register_gain_db": [0.0, 0.0, 0.5, 0.8, 1.0, 1.2],
            "panel": [3.20, 2.20, 9.60, 9.50, 402.0, 446.0],
        },
        "G-003-combined": {
            "model": "OM",
            "role": "sample",
            "reference_id": "REF-OM",
            "formants": [101.0, 294.0, 608.0],
            "bandwidths": [66.0, 80.0, 98.0],
            "decay": [7.45, 7.52, 7.58, 7.66, 7.72, 7.80],
            "cents": [1.0, 2.0, 3.0, 2.0, 3.5, 4.0],
            "register_gain_db": [1.0, 1.5, 2.5, 3.5, 5.0, 6.0],
            "panel": [2.68, 2.20, 9.20, 9.10, 398.0, 440.0],
        },
        "G-001-pre": {
            "model": "OM",
            "role": "pair_pre",
            "reference_id": "REF-OM",
            "formants": [104.5, 314.0, 629.0],
            "bandwidths": [58.0, 70.0, 90.0],
            "decay": [6.10, 6.15, 6.20, 6.27, 6.35, 6.40],
            "cents": [-1.0, 1.0, 1.5, -0.5, 1.0, 0.5],
            "register_gain_db": [0.0, 0.0, 0.5, 0.7, 1.0, 1.2],
            "panel": [3.10, 2.20, 7.00, 6.90, 390.0, 435.0],
        },
        "G-001-post": {
            "model": "OM",
            "role": "pair_post",
            "reference_id": "REF-OM",
            "formants": [109.4, 328.5, 641.0],
            "bandwidths": [62.0, 74.0, 94.0],
            "decay": [7.00, 7.08, 7.15, 7.22, 7.30, 7.36],
            "cents": [1.0, 2.0, 3.0, 2.0, 3.5, 4.0],
            "register_gain_db": [1.0, 1.4, 2.5, 3.5, 5.0, 6.0],
            "panel": [2.55, 2.20, 7.00, 6.90, 390.0, 435.0],
        },
        "G-EDGE": {
            "model": "OM",
            "role": "edge_validation",
            "reference_id": "REF-OM",
            "formants": [105.0, 315.0, 630.0],
            "bandwidths": [58.0, 70.0, 90.0],
            "decay": [6.00, 6.05, 6.10, 6.15, 6.20, 6.25],
            "cents": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            "register_gain_db": [0.0] * 6,
            "panel": [3.20, 2.20, 6.50, 6.40, 390.0, 435.0],
        },
    }

    records: list[dict[str, Any]] = []
    truth: dict[str, Any] = {
        "synthetic_truth": {
            "SYN-001": {
                "seed": seed,
                "sample_rate": SAMPLE_RATE,
                "notes": {},
            }
        },
        "paired_truth": {
            "pairs": [
                {
                    "pair_id": "G-001-panel-thinning",
                    "pre": "G-001-pre",
                    "post": "G-001-post",
                    "only_changed_fields": ["panel.thickness_mm"],
                    "expected_formant_shift_pct": [4.69, 4.62, 1.91],
                    "expected_formant_directions": ["up", "up", "up"],
                    "expected_post_attribution": "carving",
                    "expected_recommendation_directions": ["down", "down", "down"],
                }
            ],
            "material_control_checks": [
                {
                    "sample": "G-002-moist",
                    "reference": "REF-OM",
                    "expected_attribution": "material",
                    "forbidden_attribution": "carving",
                    "expected_low_formant_direction": "down",
                }
            ],
        },
    }

    for scenario_index, (guitar_id, scenario) in enumerate(scenarios.items()):
        rng = np.random.default_rng(seed + 1009 * scenario_index)
        notes = _note_specs(
            scenario["cents"],
            targets,
            durations if guitar_id != "G-EDGE" else [1.0] * 6,
        )
        if guitar_id == "G-EDGE":
            # Keep one valid note, then exercise business skip paths.
            edge_notes = [notes[0]]
            edge_notes.append(
                {
                    "note_id": "E-MISSING-TARGET",
                    "start_s": 1.22,
                    "end_s": 2.12,
                    "target_hz": None,
                    "register": "low",
                    "cents_offset": 0.0,
                    "duration_s": 0.9,
                }
            )
            edge_notes.append(
                {
                    "note_id": "E-WRONG-SR",
                    "start_s": 2.30,
                    "end_s": 3.20,
                    "target_hz": 146.83,
                    "register": "mid",
                    "cents_offset": 0.0,
                    "duration_s": 0.9,
                }
            )
            edge_notes.append(
                {
                    "note_id": "E-SILENT",
                    "start_s": 3.38,
                    "end_s": 4.28,
                    "target_hz": 196.0,
                    "register": "mid",
                    "cents_offset": 0.0,
                    "duration_s": 0.9,
                    "silent": True,
                }
            )
            edge_notes.append(
                {
                    "note_id": "E-SHORT",
                    "start_s": 4.46,
                    "end_s": 4.47,
                    "target_hz": 246.94,
                    "register": "high",
                    "cents_offset": 0.0,
                    "duration_s": 0.01,
                }
            )
            edge_notes.append(
                {
                    "note_id": "E-UNSTABLE",
                    "start_s": 4.65,
                    "end_s": 5.75,
                    "target_hz": 196.0,
                    "register": "mid",
                    "cents_offset": 0.0,
                    "duration_s": 1.10,
                    "pitch_step_cents": 95.0,
                }
            )
            edge_notes.append(
                {
                    "note_id": "E-FORMANT-FAIL",
                    "start_s": 5.95,
                    "end_s": 6.80,
                    "target_hz": 196.0,
                    "register": "mid",
                    "cents_offset": 0.0,
                    "duration_s": 0.85,
                    "sparse_tones": True,
                }
            )
            notes = edge_notes

        total_duration = max(note["end_s"] for note in notes) + 0.35
        signal = np.zeros(
            int(np.ceil(total_duration * SAMPLE_RATE)), dtype=np.float64
        )
        for note_index, note in enumerate(notes):
            silent = bool(note.get("silent", False))
            note_signal = _synthesize_note(
                rng,
                SAMPLE_RATE,
                note["target_hz"] if note["target_hz"] is not None else 110.0,
                note.get("cents_offset", 0.0),
                note["duration_s"],
                scenario["formants"],
                scenario["bandwidths"],
                scenario["decay"][min(note_index, len(scenario["decay"]) - 1)],
                scenario["register_gain_db"][
                    min(note_index, len(scenario["register_gain_db"]) - 1)
                ],
                vibrato_cents=float(note.get("vibrato_cents", 0.0)),
                vibrato_hz=float(note.get("vibrato_hz", 5.0)),
                pitch_step_cents=float(note.get("pitch_step_cents", 0.0)),
                silent=silent,
                sparse_tones=bool(note.get("sparse_tones", False)),
            )
            start_index = int(round(note["start_s"] * SAMPLE_RATE))
            end_index = start_index + len(note_signal)
            if end_index > len(signal):
                signal = np.pad(signal, (0, end_index - len(signal)))
            signal[start_index:end_index] += note_signal

        write_wav_mono_pcm16(out_dir / "audio" / f"{guitar_id}.wav", signal, SAMPLE_RATE)
        annotation = _annotations(
            guitar_id,
            f"audio/{guitar_id}.wav",
            [
                {
                    **note,
                    "target_hz": note["target_hz"] if note["target_hz"] is not None else 0.0,
                }
                for note in notes
            ],
        )
        if guitar_id == "G-EDGE":
            annotation["notes"][1].pop("target_hz", None)
            annotation["notes"][2]["declared_sample_rate"] = 44100
        _write_json(out_dir / "annotations" / f"{guitar_id}.json", annotation)

        record = _base_record(
            guitar_id,
            scenario["model"],
            scenario["role"],
            scenario["reference_id"],
            *scenario["panel"],
        )
        record["synthetic_parameters"] = {
            "formants_hz": scenario["formants"],
            "bandwidths_hz": scenario["bandwidths"],
            "harmonic_decay_db_per_harmonic": scenario["decay"],
            "seed": seed + 1009 * scenario_index,
        }
        records.append(record)

        if guitar_id == "SYN-001":
            for note_index, note in enumerate(notes):
                if note["target_hz"] is None:
                    continue
                truth["synthetic_truth"][guitar_id]["notes"][note["note_id"]] = {
                    "true_cents_offset": note["cents_offset"],
                    "true_f0_hz": round(
                        note["target_hz"] * 2.0 ** (note["cents_offset"] / 1200.0),
                        8,
                    ),
                    "true_formants_hz": scenario["formants"],
                    "true_formant_bandwidths_hz": scenario["bandwidths"],
                    "true_decay_db_per_harmonic": scenario["decay"][note_index],
                    "target_hz": note["target_hz"],
                }

    truth["synthetic_truth"]["SYN-001"]["tolerance"] = {
        "pitch_cents": 3.0,
        "formant_hz": 18.0,
        "decay_db_per_harmonic": 1.5,
    }

    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "sample_rate": SAMPLE_RATE,
        "reference_model_id": "REF-OM",
        "guitars": records,
    }
    _write_json(out_dir / "guitars.json", manifest)
    _write_json(out_dir / "truth" / "synthetic_truth.json", truth["synthetic_truth"])
    _write_json(out_dir / "truth" / "paired_truth.json", truth["paired_truth"])
    _write_json(
        out_dir / "config.json",
        {
            "frame": {"length": 8192, "hop": 512, "window": "hann"},
            "f0": {
                "min_hz": 55.0,
                "max_hz": 800.0,
                "clarity_threshold": 0.28,
            },
            "formants": {
                "grid_min_hz": 50.0,
                "grid_max_hz": 4000.0,
                "grid_step_hz": 2.5,
                "lifter_ms": 7.0,
                "min_peak_prominence_db": 0.35,
                "min_peak_spacing_hz": 25.0,
                "required_peaks": 3,
                "harmonic_notch_fraction_of_f0": 0.12,
                "harmonic_notch_min_hz": 5.0,
                "min_harmonics_for_tracking": 5,
            },
        },
    )
    _write_json(
        out_dir / "generated_manifest.json",
        {
            "seed": seed,
            "sample_rate": SAMPLE_RATE,
            "guitar_ids": [record["guitar_id"] for record in records],
            "generator": "scripts/generate_samples.py",
        },
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "data",
        help="输出数据目录（默认 data）",
    )
    parser.add_argument("--seed", type=int, default=SEED, help="固定随机种子")
    args = parser.parse_args()
    generate(args.out_dir, args.seed)
    print(f"生成完成: {args.out_dir} (seed={args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
