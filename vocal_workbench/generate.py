from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .audio import float_to_pcm16, sha256_file, write_wav


SAMPLE_RATE = 22050
DURATION_SECONDS = 5.0
FRAME_SIZE = 1024
HOP_SIZE = 256
SEED = 20261129


VOWELS = [
    {
        "note_id": "N01",
        "label": "a",
        "midi": 60,
        "reference_f0_hz": 261.6255653005986,
        "start_s": 0.47,
        "duration_s": 0.68,
        "pitch_offset_semitones": -0.464,
        "vibrato_semitones": 0.12,
        "vibrato_hz": 5.4,
        "formants_hz": [780.0, 1220.0, 2560.0],
        "target_duration_s": 0.76,
    },
    {
        "note_id": "N02",
        "label": "e",
        "midi": 64,
        "reference_f0_hz": 329.6275569128699,
        "start_s": 1.43,
        "duration_s": 0.68,
        "pitch_offset_semitones": 0.545,
        "vibrato_semitones": 0.10,
        "vibrato_hz": 5.0,
        "formants_hz": [310.0, 2240.0, 3020.0],
        "target_duration_s": 0.88,
        "octave_candidate": True,
    },
    {
        "note_id": "N03",
        "label": "i",
        "midi": 67,
        "reference_f0_hz": 391.99543598174927,
        "start_s": 2.43,
        "duration_s": 0.68,
        "pitch_offset_semitones": -0.320,
        "vibrato_semitones": 0.08,
        "vibrato_hz": 5.8,
        "formants_hz": [520.0, 920.0, 2420.0],
        "target_duration_s": 0.75,
        "glide_semitones": [-0.35, 0.45],
    },
    {
        "note_id": "N04",
        "label": "o",
        "midi": 57,
        "reference_f0_hz": 220.0,
        "start_s": 3.39,
        "duration_s": 0.68,
        "pitch_offset_semitones": 0.050,
        "vibrato_semitones": 0.48,
        "vibrato_hz": 5.2,
        "formants_hz": [350.0, 820.0, 2300.0],
        "target_duration_s": 0.72,
    },
]


def _smoothstep(x: np.ndarray) -> np.ndarray:
    return x * x * (3.0 - 2.0 * x)


def _resonance_gain(freqs: np.ndarray, formants: list[float]) -> np.ndarray:
    gains = np.zeros_like(freqs, dtype=np.float64)
    bandwidths = [90.0, 130.0, 180.0]
    strengths = [1.0, 0.72, 0.42]
    for formant, bandwidth, strength in zip(formants, bandwidths, strengths):
        gains += strength / np.sqrt(
            np.square(1.0 - np.square(freqs / formant))
            + np.square(freqs / (bandwidth * 2.0))
        )
    return 0.22 + gains


def _render_vowel(
    sample_rate: int,
    n_samples: int,
    f0_curve: np.ndarray,
    formants: list[float],
    rng: np.random.Generator,
    octave_span: tuple[int, int] | None = None,
) -> np.ndarray:
    t = np.arange(n_samples, dtype=np.float64) / sample_rate
    phase = 2.0 * np.pi * np.cumsum(f0_curve) / sample_rate
    result = np.zeros(n_samples, dtype=np.float64)
    max_harmonic = max(1, int((sample_rate * 0.45) / float(np.max(f0_curve))))
    for harmonic in range(1, max_harmonic + 1):
        frequency = float(np.median(f0_curve)) * harmonic
        amplitude = _resonance_gain(np.asarray([frequency]), formants)[0]
        amplitude /= harmonic ** 0.92
        amplitude_curve = np.full(n_samples, amplitude, dtype=np.float64)
        if octave_span is not None:
            span_start, span_end = octave_span
            if harmonic == 1:
                amplitude_curve[span_start:span_end] *= 0.025
            elif harmonic == 2:
                amplitude_curve[span_start:span_end] *= 7.5
        result += amplitude_curve * np.sin(
            phase * harmonic + 0.17 * harmonic
        )
    # A deterministic breath component supplies a realistic but low noise floor.
    breath = rng.standard_normal(n_samples)
    breath = np.convolve(breath, np.ones(9, dtype=np.float64) / 9.0, mode="same")
    result += 0.0055 * breath
    attack = max(1, int(0.018 * sample_rate))
    release = max(1, int(0.035 * sample_rate))
    envelope = np.ones(n_samples, dtype=np.float64)
    envelope[:attack] = _smoothstep(np.linspace(0.0, 1.0, attack))
    envelope[-release:] = _smoothstep(np.linspace(1.0, 0.0, release))
    return result * envelope


def generate_sample(output_dir: str | Path) -> dict[str, Any]:
    """Generate the fixed-seed mono vocal sample and all annotation files."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    sample_rate = SAMPLE_RATE
    total_samples = int(round(DURATION_SECONDS * sample_rate))
    signal = np.zeros(total_samples, dtype=np.float64)

    phonemes: list[dict[str, Any]] = []
    truth_notes: list[dict[str, Any]] = []
    cursor_sample = 0

    for index, spec in enumerate(VOWELS):
        start_sample = int(round(spec["start_s"] * sample_rate))
        end_sample = start_sample + int(round(spec["duration_s"] * sample_rate))
        consonant_start = max(cursor_sample, start_sample - int(0.08 * sample_rate))
        if consonant_start > cursor_sample:
            phonemes.append(
                {
                    "type": "silence",
                    "label": "sil",
                    "start_sample": cursor_sample,
                    "end_sample": consonant_start,
                    "note_id": None,
                }
            )
        if consonant_start < start_sample:
            consonant = rng.standard_normal(start_sample - consonant_start) * 0.007
            fade = np.linspace(0.0, 1.0, consonant.size) ** 2
            signal[consonant_start:start_sample] += consonant * fade
            phonemes.append(
                {
                    "type": "consonant",
                    "label": ["s", "t", "k", "h"][index % 4],
                    "start_sample": consonant_start,
                    "end_sample": start_sample,
                    "note_id": spec["note_id"],
                }
            )

        n_samples = end_sample - start_sample
        t = np.arange(n_samples, dtype=np.float64) / sample_rate
        base_f0 = spec["reference_f0_hz"] * 2.0 ** (
            spec["pitch_offset_semitones"] / 12.0
        )
        vibrato_depth = spec["vibrato_semitones"] * np.clip(t / 0.15, 0.0, 1.0)
        vibrato = vibrato_depth * np.sin(2.0 * np.pi * spec["vibrato_hz"] * t)
        glide = np.zeros_like(t)
        if "glide_semitones" in spec:
            start_glide, end_glide = spec["glide_semitones"]
            glide = np.linspace(start_glide, end_glide, n_samples)
        truth_f0 = base_f0 * 2.0 ** ((vibrato + glide) / 12.0)
        octave_span = None
        if spec.get("octave_candidate"):
            octave_span = (
                int(0.30 * n_samples),
                int(0.43 * n_samples),
            )
        rendered = _render_vowel(
            sample_rate,
            n_samples,
            truth_f0,
            spec["formants_hz"],
            rng,
            octave_span=octave_span,
        )
        signal[start_sample:end_sample] += rendered
        phonemes.append(
            {
                "type": "vowel",
                "label": spec["label"],
                "start_sample": start_sample,
                "end_sample": end_sample,
                "note_id": spec["note_id"],
            }
        )
        truth_notes.append(
            {
                "note_id": spec["note_id"],
                "midi": spec["midi"],
                "reference_f0_hz": spec["reference_f0_hz"],
                "start_sample": start_sample,
                "end_sample": end_sample,
                "target_duration_seconds": spec["target_duration_s"],
                "formants_hz": spec["formants_hz"],
                "truth_f0_hz": truth_f0,
                "injections": {
                    "octave_candidate": bool(spec.get("octave_candidate", False)),
                    "glide": "glide_semitones" in spec,
                    "strong_vibrato": spec["vibrato_semitones"] >= 0.4,
                },
            }
        )
        cursor_sample = end_sample

    if cursor_sample < total_samples:
        phonemes.append(
            {
                "type": "silence",
                "label": "sil",
                "start_sample": cursor_sample,
                "end_sample": total_samples,
                "note_id": None,
            }
        )

    # Guarantee that the peak leaves enough headroom for the later synthesis.
    peak = float(np.max(np.abs(signal)))
    signal = 0.42 * signal / max(peak, 1e-12)
    noise_gate = np.abs(signal) < 0.000015
    signal[noise_gate] = 0.0

    frame_starts = np.arange(
        1 + max(0, (total_samples - FRAME_SIZE) // HOP_SIZE), dtype=np.int64
    ) * HOP_SIZE
    truth_frames: list[dict[str, Any]] = []
    for frame_index, frame_start in enumerate(frame_starts):
        center = frame_start + FRAME_SIZE // 2
        truth_f0 = None
        truth_voiced = False
        note_id = None
        for note in truth_notes:
            if note["start_sample"] + 256 <= center < note["end_sample"] - 300:
                local = center - note["start_sample"]
                truth_f0 = float(note["truth_f0_hz"][local])
                truth_voiced = True
                note_id = note["note_id"]
                break
        truth_frames.append(
            {
                "index": frame_index,
                "center_sample": int(center),
                "time_s": center / sample_rate,
                "f0_hz": truth_f0,
                "voiced": truth_voiced,
                "note_id": note_id,
            }
        )

    wav_path = output_dir / "vocal.wav"
    write_wav(wav_path, float_to_pcm16(signal), sample_rate)

    scale = [
        {"name": "A3", "midi": 57},
        {"name": "C4", "midi": 60},
        {"name": "E4", "midi": 64},
        {"name": "G4", "midi": 67},
        {"name": "A4", "midi": 69},
    ]
    annotations: dict[str, Any] = {
        "sample_id": "fixed-seed-20261129",
        "seed": SEED,
        "sample_rate": sample_rate,
        "duration_seconds": DURATION_SECONDS,
        "audio_file": "vocal.wav",
        "audio_sha256": sha256_file(wav_path),
        "frame_size": FRAME_SIZE,
        "hop_size": HOP_SIZE,
        "phonemes": phonemes,
        "vowels": [
            {
                "note_id": note["note_id"],
                "label": VOWELS[index]["label"],
                "start_sample": note["start_sample"],
                "end_sample": note["end_sample"],
            }
            for index, note in enumerate(truth_notes)
        ],
        "reference_pitch": [
            {
                "note_id": note["note_id"],
                "midi": note["midi"],
                "f0_hz": note["reference_f0_hz"],
            }
            for note in truth_notes
        ],
        "target_scale": scale,
        "target_durations": [
            {
                "note_id": note["note_id"],
                "target_duration_seconds": note["target_duration_seconds"],
            }
            for note in truth_notes
        ],
        "truth_notes": [
            {
                "note_id": note["note_id"],
                "midi": note["midi"],
                "reference_f0_hz": note["reference_f0_hz"],
                "start_sample": note["start_sample"],
                "end_sample": note["end_sample"],
                "target_duration_seconds": note["target_duration_seconds"],
                "formants_hz": note["formants_hz"],
                "injections": note["injections"],
            }
            for note in truth_notes
        ],
        "truth_frames": truth_frames,
        "beat_grid": {
            "tempo_bpm": 120.0,
            "offset_seconds": 0.42,
        },
        "config": {
            "pitch_tolerance_semitones": 0.16,
            "pitch_truth_relative_tolerance": 0.045,
            "formant_tolerance_hz": 220.0,
            "phase_jump_tolerance_rad": 1.2,
            "stretch_upper_bound": 1.08,
            "stretch_lower_bound": 0.5,
            "stretch_pitch_tolerance_semitones": 0.25,
            "correction_semitone_range": [-12.0, 12.0],
            "octave_ratio_low": 0.48,
            "octave_ratio_high": 2.08,
        },
        "injections": {
            "octave_candidate_notes": ["N02"],
            "glide_notes": ["N03"],
            "strong_vibrato_notes": ["N04"],
            "silence_guards": ["initial silence", "breath gap after every vowel"],
        },
    }
    annotations_path = output_dir / "annotations.json"
    annotations_path.write_text(
        json.dumps(annotations, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return annotations


def load_annotations(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
