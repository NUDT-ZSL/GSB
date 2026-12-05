"""Deterministic multi-voice PCM and truth generation."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config, dump_json
from .pcm import (
    FULL_SCALE,
    float_to_int16,
    int16_to_float,
    save_npy,
    write_wav,
)
from .score import Score, resolve_score


def _db_power(power: float) -> float:
    return 10.0 * math.log10(max(float(power), 1e-30))


def generate_voice_signals(
    config: Config,
    score: Score | None = None,
) -> tuple[dict[int, np.ndarray], dict[int, np.ndarray], dict[str, float]]:
    """Return quantized stems and their normalized float versions.

    The fixed seed controls only the note phase.  Iteration order is sorted so
    that the same configuration always produces byte-identical PCM.
    """

    score = score or resolve_score(config)
    rng = np.random.default_rng(config.seed)
    phases: dict[str, float] = {}
    for note in sorted(
        score.notes,
        key=lambda item: (
            item.voice_id,
            item.bar_index,
            item.start_sample,
            item.pitch,
        ),
    ):
        key = f"v{note.voice_id}:b{note.bar_index}:{note.start_sample}:{note.pitch}"
        if note.phase is None:
            phases[key] = float(rng.uniform(0.0, 2.0 * math.pi))
        else:
            phases[key] = float(note.phase)

    total = config.total_samples
    stems_int16: dict[int, np.ndarray] = {}
    stems_float: dict[int, np.ndarray] = {}
    for voice in sorted(config.voices, key=lambda item: item.id):
        base = np.zeros(total, dtype=np.float64)
        for note in sorted(
            [item for item in score.notes if item.voice_id == voice.id],
            key=lambda item: (item.start_sample, item.pitch),
        ):
            key = f"v{note.voice_id}:b{note.bar_index}:{note.start_sample}:{note.pitch}"
            count = note.length_samples
            t = np.arange(count, dtype=np.float64) / config.sample_rate
            base[note.start_sample : note.end_sample] += (
                note.amplitude
                * np.sin(2.0 * math.pi * note.frequency_hz * t + phases[key])
            )
        for weak in score.weak_for(voice.id):
            ratio = 10.0 ** (weak.attenuation_db / 20.0)
            base[weak.start_sample : weak.end_sample] *= ratio
        base *= 10.0 ** (voice.gain_db / 20.0)
        peak = float(np.max(np.abs(base))) if base.size else 0.0
        if peak > 1.0:
            base = base / peak
        pcm = float_to_int16(base)
        stems_int16[voice.id] = pcm
        stems_float[voice.id] = int16_to_float(pcm)
    score.phases = phases
    return stems_int16, stems_float, phases


def mix_float_stems(
    stems_int16: dict[int, np.ndarray],
    *,
    max_peak: float = 0.999,
) -> tuple[np.ndarray, float]:
    """Sum voice stems and apply a single global scale to avoid clipping."""

    if not stems_int16:
        raise ValueError("at least one voice stem is required")
    total = next(iter(stems_int16.values())).shape[0]
    mix = np.zeros(total, dtype=np.float64)
    for voice_id in sorted(stems_int16):
        mix += int16_to_float(stems_int16[voice_id])
    raw_peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    scale = 1.0 if raw_peak <= max_peak else max_peak / raw_peak
    return mix * scale, float(scale)


def _bar_truth(
    config: Config,
    score: Score,
    stems_float: dict[int, np.ndarray],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for bar in sorted(config.bars, key=lambda item: item.index):
        for voice in sorted(config.voices, key=lambda item: item.id):
            samples = stems_float[voice.id][bar.start_sample : bar.end_sample]
            if samples.size:
                power = float(np.mean(np.square(samples, dtype=np.float64)))
                peak = float(np.max(np.abs(samples)))
            else:
                power = 0.0
                peak = 0.0
            weak = [
                event
                for event in score.weak_events
                if event.voice_id == voice.id and event.bar_index == bar.index
            ]
            rows.append(
                {
                    "bar_index": bar.index,
                    "voice_id": voice.id,
                    "role": (
                        "melody"
                        if voice.id == bar.melody_voice
                        else "inner"
                    ),
                    "start_sample": bar.start_sample,
                    "end_sample": bar.end_sample,
                    "length_samples": bar.length_samples,
                    "true_power": power,
                    "true_energy": power * bar.length_samples,
                    "true_rms": math.sqrt(power),
                    "true_loudness_db": _db_power(power),
                    "true_peak": peak,
                    "true_peak_dbfs": (
                        20.0 * math.log10(max(peak, 1e-30))
                    ),
                    "weak_overlap": bool(weak),
                    "weak_ids": [event.id for event in weak],
                    "weak_attenuation_db": (
                        sum(event.attenuation_db for event in weak)
                        if weak
                        else 0.0
                    ),
                }
            )
    return rows


def generate_sample(
    config: Config,
    output_dir: str | Path,
) -> dict[str, Any]:
    """Generate all stems, the mixed recording, score, and ground truth.

    The output layout is::

        output_dir/
          config.json
          score.json
          truth.json
          bars.csv
          voices/voice_<id>.wav
          voices/voice_<id>.npy
          mix.wav
          mix.npy
          mix_meta.json
    """

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    score = resolve_score(config)
    stems_int16, stems_float, phases = generate_voice_signals(config, score)
    mix_float, mix_scale = mix_float_stems(stems_int16)
    mix_int16 = float_to_int16(mix_float)
    mix_float_quantized = int16_to_float(mix_int16)

    dump_json(output_dir / "config.json", config.to_dict())
    dump_json(output_dir / "score.json", score.to_dict())
    voices_dir = output_dir / "voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    for voice in sorted(config.voices, key=lambda item: item.id):
        write_wav(
            voices_dir / f"voice_{voice.id}.wav",
            stems_int16[voice.id],
            config.sample_rate,
        )
        save_npy(voices_dir / f"voice_{voice.id}.npy", stems_float[voice.id])
        save_npy(
            voices_dir / f"voice_{voice.id}_int16.npy",
            stems_int16[voice.id],
        )
    write_wav(output_dir / "mix.wav", mix_int16, config.sample_rate)
    save_npy(output_dir / "mix.npy", mix_float_quantized)
    save_npy(output_dir / "mix_int16.npy", mix_int16)

    truth_rows = _bar_truth(config, score, stems_float)
    bars_csv = output_dir / "bars.csv"
    with bars_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "bar_index",
                "voice_id",
                "role",
                "start_sample",
                "end_sample",
                "length_samples",
                "true_power",
                "true_energy",
                "true_rms",
                "true_loudness_db",
                "true_peak",
                "true_peak_dbfs",
                "weak_overlap",
                "weak_ids",
                "weak_attenuation_db",
            ],
        )
        writer.writeheader()
        for row in truth_rows:
            writer.writerow(
                {
                    **row,
                    "weak_overlap": int(bool(row["weak_overlap"])),
                    "weak_ids": ";".join(row["weak_ids"]),
                }
            )

    truth = {
        "name": config.name,
        "seed": config.seed,
        "sample_rate": config.sample_rate,
        "beats_per_second": config.beats_per_second,
        "config_fingerprint": config.fingerprint(),
        "total_samples": config.total_samples,
        "voices": [
            {
                "id": voice.id,
                "name": voice.name,
                "gain_db": voice.gain_db,
                "pcm_peak_int16": int(np.max(np.abs(stems_int16[voice.id]))),
                "pcm_peak_normalized": float(
                    np.max(np.abs(stems_float[voice.id]))
                ),
            }
            for voice in sorted(config.voices, key=lambda item: item.id)
        ],
        "mix": {
            "global_scale": mix_scale,
            "global_scale_db": 20.0 * math.log10(max(mix_scale, 1e-30)),
            "pcm_peak_int16": int(np.max(np.abs(mix_int16))),
            "pcm_peak_normalized": float(np.max(np.abs(mix_float_quantized))),
            "base_power": float(
                np.mean(np.square(mix_float_quantized, dtype=np.float64))
            ),
        },
        "bars": [
            {
                "index": bar.index,
                "start_beat": bar.start_beat,
                "beats": bar.beats,
                "melody_voice": bar.melody_voice,
                "targets_db": {
                    str(key): value for key, value in sorted(bar.targets_db.items())
                },
                "dynamic_range_limit_db": bar.dynamic_range_limit_db,
                "start_sample": bar.start_sample,
                "end_sample": bar.end_sample,
                "length_samples": bar.length_samples,
            }
            for bar in sorted(config.bars, key=lambda item: item.index)
        ],
        "cells": truth_rows,
        "weak_segments": [event.to_dict() for event in score.weak_events],
        "phases": {key: score.phases[key] for key in sorted(score.phases)},
        "mix_meta": {
            "method": "sum_of_stems_then_global_scale",
            "global_scale": mix_scale,
            "max_peak_target": 0.999,
            "full_scale_int16": int(FULL_SCALE),
        },
    }
    dump_json(output_dir / "truth.json", truth)
    dump_json(
        output_dir / "mix_meta.json",
        {
            "global_scale": mix_scale,
            "method": "sum_of_stems_then_global_scale",
            "voices": sorted(stems_int16),
            "sample_rate": config.sample_rate,
            "total_samples": config.total_samples,
        },
    )
    return {
        "score": score,
        "stems_int16": stems_int16,
        "stems_float": stems_float,
        "mix_int16": mix_int16,
        "mix_float": mix_float_quantized,
        "mix_scale": mix_scale,
        "truth": truth,
        "truth_rows": truth_rows,
    }
