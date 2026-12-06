"""Deterministic synthetic interview corpus and ground-truth generator."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any

from .audio import INT16_MAX, INT16_MIN, Recording, write_wav
from .config import DEFAULT_CONFIG, validate_config


def _quantize(value: float) -> int:
    return max(INT16_MIN, min(INT16_MAX, int(round(value))))


def _synth_word(
    sample_count: int,
    sample_rate: int,
    f0: float,
    rng: random.Random,
    peak_target: float,
) -> list[float]:
    if sample_count <= 0:
        return []
    harmonics = [
        (1.0, 1.0, 0.0),
        (2.0, 0.42, 0.4),
        (3.0, 0.24, 1.2),
        (4.0, 0.14, 2.0),
        (5.0, 0.08, 2.7),
    ]
    vibrato_rate = rng.uniform(3.5, 6.0)
    vibrato_depth = rng.uniform(0.008, 0.020)
    values: list[float] = []
    for index in range(sample_count):
        t = index / sample_rate
        progress = index / max(1, sample_count - 1)
        attack = min(1.0, progress / 0.14)
        release = min(1.0, (1.0 - progress) / 0.18)
        envelope = max(0.0, min(attack, release))
        envelope *= 0.72 + 0.28 * math.sin(math.pi * progress)
        envelope *= 1.0 + 0.08 * math.sin(2.0 * math.pi * 4.5 * t)
        pitch_curve = 1.0 + 0.035 * math.sin(math.pi * progress)
        f0_now = f0 * pitch_curve * (1.0 + vibrato_depth * math.sin(2.0 * math.pi * vibrato_rate * t))
        phase = 2.0 * math.pi * f0_now * t
        value = 0.0
        for multiplier, amplitude, phase_offset in harmonics:
            value += amplitude * math.sin(multiplier * phase + phase_offset)
        fricative = rng.gauss(0.0, 0.06)
        values.append(value * envelope + fricative * envelope)
    peak = max(1.0, max(abs(value) for value in values))
    scale = peak_target / peak
    return [value * scale for value in values]


def _pulse_values(kind: str, width: int, rng: random.Random) -> list[float]:
    amplitude = rng.uniform(9000.0, 18500.0)
    if kind == "chair_friction":
        amplitude *= rng.uniform(0.72, 0.95)
    values: list[float] = []
    for index in range(width):
        progress = index / max(1, width - 1)
        if kind == "equipment_discharge":
            sign = 1.0 if index % 2 == 0 else -1.0
            envelope = (1.0 - progress) ** 1.5
            value = sign * amplitude * envelope
        elif kind == "chair_friction":
            envelope = math.sin(math.pi * min(1.0, progress * 1.18)) * (1.0 - 0.35 * progress)
            value = math.sin(2.0 * math.pi * 1.35 * index + rng.uniform(-0.08, 0.08))
            value *= amplitude * envelope
        else:
            envelope = math.sin(math.pi * progress) ** 0.55
            sign = 1.0 if progress < 0.55 else -1.0
            value = sign * amplitude * envelope
        values.append(value)
    values[0] *= 0.55
    values[-1] *= 0.55
    return values


def _snr_db(signal_power: float, noise_power: float) -> float | None:
    if noise_power <= 0:
        return None
    if signal_power <= 0:
        return float("-inf")
    return 10.0 * math.log10(signal_power / noise_power)


def _build_interview(
    index: int,
    seed: int,
    sample_rate: int,
) -> tuple[list[int], list[int], dict[str, Any], dict[str, Any]]:
    rng = random.Random(seed + index * 104729)
    channels = 1
    turns_plan: list[dict[str, Any]] = []
    schedule_sec = 0.0
    schedule_sec += rng.uniform(0.32, 0.46)
    turn_count = 6 if index % 2 == 0 else 7
    speakers = ["interviewer", "respondent"]
    for turn_index in range(turn_count):
        speaker = speakers[turn_index % 2]
        words: list[dict[str, float]] = []
        word_count = rng.randint(3, 5)
        cursor = schedule_sec
        f0_base = 205.0 if speaker == "interviewer" else 128.0
        for word_index in range(word_count):
            duration = rng.uniform(0.105, 0.225)
            gap_before = 0.0 if word_index == 0 else rng.uniform(0.022, 0.058)
            cursor += gap_before
            word_start = cursor
            word_end = word_start + duration
            words.append(
                {
                    "start_sec": word_start,
                    "end_sec": word_end,
                    "f0": f0_base * rng.uniform(0.91, 1.10),
                    "peak": rng.uniform(1450.0, 2450.0),
                }
            )
            cursor = word_end
        speech_start = words[0]["start_sec"]
        speech_end = words[-1]["end_sec"]
        gap_after = rng.uniform(0.25, 0.44)
        turns_plan.append(
            {
                "speaker": speaker,
                "words": words,
                "speech_start_sec": speech_start,
                "speech_end_sec": speech_end,
            }
        )
        schedule_sec = speech_end + gap_after
    total_sec = schedule_sec + rng.uniform(0.24, 0.38)
    total_samples = int(round(total_sec * sample_rate))

    clean = [0.0] * total_samples
    for turn in turns_plan:
        for word in turn["words"]:
            start = int(round(word["start_sec"] * sample_rate))
            end = int(round(word["end_sec"] * sample_rate))
            end = min(total_samples, end)
            segment = _synth_word(end - start, sample_rate, word["f0"], rng, word["peak"])
            for offset, value in enumerate(segment):
                if start + offset < total_samples:
                    clean[start + offset] += value

    clean_i16 = [_quantize(value) for value in clean]
    noise_i16 = [_quantize(rng.gauss(0.0, rng.uniform(62.0, 88.0))) for _ in range(total_samples)]
    observed = [clean_i16[index] + noise_i16[index] for index in range(total_samples)]

    pulses: list[dict[str, Any]] = []
    pulse_kinds = ["microphone_bump", "chair_friction", "equipment_discharge"]
    for turn_index, turn in enumerate(turns_plan):
        is_respondent = turn["speaker"] == "respondent"
        if not is_respondent and turn_index != turn_count - 2:
            continue
        last_word = turn["words"][-1]
        word_end = int(round(last_word["end_sec"] * sample_rate))
        offset_ms = rng.uniform(2.5, 9.0) if is_respondent else rng.uniform(8.0, 16.0)
        width = rng.randint(3, 8)
        start = max(0, word_end - int(round(offset_ms * sample_rate / 1000.0)) - width // 2)
        start = min(total_samples - width, start)
        end = start + width
        kind = pulse_kinds[(turn_index + index) % len(pulse_kinds)] if is_respondent else "microphone_bump"
        values = _pulse_values(kind, width, rng)
        for offset, value in enumerate(values):
            observed[start + offset] += _quantize(value)
        peak_offset = max(range(width), key=lambda item: abs(values[item]))
        pulses.append(
            {
                "pulse_id": f"P{len(pulses) + 1}",
                "kind": kind,
                "start_sample": start,
                "end_sample": end,
                "peak_sample": start + peak_offset,
                "peak_amplitude": int(round(abs(values[peak_offset]))),
                "at_word_tail": True,
                "word_end_sample": word_end,
                "turn_index": turn_index,
            }
        )

    record_boundaries = [0]
    for turn_index in range(1, len(turns_plan)):
        previous_end = turns_plan[turn_index - 1]["speech_end_sec"]
        current_start = turns_plan[turn_index]["speech_start_sec"]
        middle = (previous_end + current_start) / 2.0
        jitter = (current_start - previous_end) * rng.uniform(-0.12, 0.12)
        record_boundaries.append(int(round((middle + jitter) * sample_rate)))
    record_boundaries.append(total_samples)

    turns: list[dict[str, Any]] = []
    for turn_index, turn in enumerate(turns_plan):
        start = record_boundaries[turn_index]
        end = record_boundaries[turn_index + 1]
        turn_start = int(round(turn["speech_start_sec"] * sample_rate))
        turn_end = int(round(turn["speech_end_sec"] * sample_rate))
        turns.append(
            {
                "round_id": f"R{turn_index + 1}",
                "speaker": turn["speaker"],
                "start_sample": start,
                "end_sample": end,
                "sample_count": end - start,
                "start_time_sec": start / sample_rate,
                "end_time_sec": end / sample_rate,
                "cue_truth": {
                    "start_sample": turn_start,
                    "end_sample": turn_end,
                    "start_time_sec": turn_start / sample_rate,
                    "end_time_sec": turn_end / sample_rate,
                },
                "word_count": len(turn["words"]),
            }
        )

    observed_i16 = [max(INT16_MIN, min(INT16_MAX, value)) for value in observed]
    snr_truth: list[dict[str, Any]] = []
    for turn in turns:
        start = turn["start_sample"]
        end = turn["end_sample"]
        clean_slice = clean_i16[start:end]
        noise_slice = [observed_i16[start + offset] - clean_slice[offset] for offset in range(end - start)]
        signal_power = sum(float(value) * value for value in clean_slice)
        noise_power = sum(float(value) * value for value in noise_slice)
        snr_truth.append(
            {
                "round_id": turn["round_id"],
                "signal_power": signal_power,
                "observed_noise_power": noise_power,
                "snr_before_db": _snr_db(signal_power, noise_power),
            }
        )

    for pulse in pulses:
        containing = next(
            (
                turn["round_id"]
                for turn in turns
                if turn["start_sample"] <= pulse["peak_sample"] < turn["end_sample"]
            ),
            None,
        )
        pulse["round_id"] = containing

    truth = {
        "schema_version": 1,
        "file_id": f"interview_{index + 1:03d}",
        "seed": seed + index * 104729,
        "sample_rate": sample_rate,
        "channels": channels,
        "total_samples": total_samples,
        "clean_audio": f"interview_{index + 1:03d}_clean.wav",
        "turns": turns,
        "pulses": pulses,
        "snr_truth": snr_truth,
    }
    turns_payload = {
        "schema_version": 1,
        "recording": f"interview_{index + 1:03d}.wav",
        "sample_rate": sample_rate,
        "channels": channels,
        "turns": [
            {
                "round_id": turn["round_id"],
                "speaker": turn["speaker"],
                "start_time_sec": turn["start_time_sec"],
                "end_time_sec": turn["end_time_sec"],
            }
            for turn in turns
        ],
    }
    return clean_i16, observed_i16, truth, turns_payload


def generate_dataset(
    out_dir: str | Path,
    *,
    seed: int = 20261206,
    file_count: int = 3,
    sample_rate: int = 16000,
) -> dict[str, Any]:
    if file_count <= 0:
        raise ValueError("file_count must be positive")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_recordings: list[dict[str, Any]] = []
    for index in range(file_count):
        stem = f"interview_{index + 1:03d}"
        clean_i16, observed_i16, truth, turns_payload = _build_interview(index, seed, sample_rate)
        recording_path = out_dir / f"{stem}.wav"
        clean_path = out_dir / f"{stem}_clean.wav"
        turns_path = out_dir / f"{stem}.turns.json"
        truth_path = out_dir / f"{stem}.truth.json"
        write_wav(recording_path, Recording(sample_rate, [observed_i16]))
        write_wav(clean_path, Recording(sample_rate, [clean_i16]))
        turns_path.write_text(
            json.dumps(turns_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        truth_path.write_text(
            json.dumps(truth, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        manifest_recordings.append(
            {
                "file_id": truth["file_id"],
                "recording": recording_path.name,
                "clean": clean_path.name,
                "turns": turns_path.name,
                "truth": truth_path.name,
                "sample_rate": sample_rate,
                "channels": 1,
                "total_samples": truth["total_samples"],
                "pulse_count": len(truth["pulses"]),
                "turn_count": len(truth["turns"]),
            }
        )
    manifest = {
        "schema_version": 1,
        "generator": "oral_history.generator",
        "seed": seed,
        "file_count": file_count,
        "sample_rate": sample_rate,
        "recordings": manifest_recordings,
    }
    (out_dir / "dataset.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def write_default_config(path: str | Path, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    config = DEFAULT_CONFIG
    if overrides:
        from .config import deep_merge

        config = deep_merge(config, overrides)
    config = validate_config(config)
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return config
