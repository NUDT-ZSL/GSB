"""Deterministic synthetic performance generator and truth writer."""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import numpy as np

from .audio import write_wav_pcm16
from .config import load_score_config, score_document
from .util import finite_float, file_sha256, object_sha256, write_json
from .version import GENERATOR_VERSION


def _pitch_name(midi: int) -> str:
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    octave = midi // 12 - 1
    return f"{names[midi % 12]}{octave}"


def bpm_at_beat(config: dict[str, Any], beat: float) -> float:
    points = [
        (finite_float(point["beat"]), finite_float(point["bpm"]))
        for point in config["tempo_curve"]
    ]
    if beat <= points[0][0]:
        return points[0][1]
    if beat >= points[-1][0]:
        return points[-1][1]
    for index in range(1, len(points)):
        left_beat, left_bpm = points[index - 1]
        right_beat, right_bpm = points[index]
        if left_beat <= beat <= right_beat:
            fraction = (beat - left_beat) / (right_beat - left_beat)
            return left_bpm + fraction * (right_bpm - left_bpm)
    return points[-1][1]


def _beat_interval_seconds(
    config: dict[str, Any], beat_start: float, beat_end: float
) -> float:
    # Integrate 60/BPM over the interval. This preserves the total duration
    # under a continuously varying tempo and avoids a piecewise-constant drift.
    if beat_end <= beat_start:
        return 0.0
    subdivisions = max(8, int(math.ceil(beat_end - beat_start) * 16))
    edges = np.linspace(beat_start, beat_end, subdivisions + 1)
    midpoints = 0.5 * (edges[:-1] + edges[1:])
    bpms = np.asarray([bpm_at_beat(config, float(value)) for value in midpoints])
    widths = np.diff(edges)
    return float(np.sum(widths * 60.0 / bpms))


def build_beat_timeline(config: dict[str, Any]) -> dict[str, Any]:
    sample_rate = int(config["sample_rate"])
    pre_roll_seconds = finite_float(config.get("pre_roll_seconds"), 0.4)
    max_beat = max(
        [finite_float(measure.get("end_beat"), 0.0) for measure in config["measures"]]
        + [finite_float(point.get("beat"), 0.0) for point in config["tempo_curve"]]
    )
    beat_count = int(math.ceil(max_beat))
    times = np.zeros(beat_count + 1, dtype=np.float64)
    times[0] = pre_roll_seconds
    for beat in range(beat_count):
        times[beat + 1] = times[beat] + _beat_interval_seconds(config, beat, beat + 1)
    samples = np.rint(times * sample_rate).astype(np.int64)
    bpms = np.asarray([bpm_at_beat(config, float(beat)) for beat in range(beat_count)])
    return {
        "times": times,
        "samples": samples,
        "bpms": bpms,
        "pre_roll_seconds": pre_roll_seconds,
        "beat_count": beat_count,
        "sample_rate": sample_rate,
    }


def score_sample_at_beat(timeline: dict[str, Any], score_beat: float) -> int:
    samples = timeline["samples"]
    position = float(score_beat)
    if position <= 0:
        return int(round(samples[0] + position * (samples[1] - samples[0])))
    if position >= timeline["beat_count"]:
        last_period = samples[-1] - samples[-2]
        return int(round(samples[-1] + (position - timeline["beat_count"]) * last_period))
    index = int(math.floor(position))
    fraction = position - index
    return int(round(samples[index] + fraction * (samples[index + 1] - samples[index])))


def _applies_to_measure(rule: dict[str, Any], measure_number: int) -> bool:
    if "measures" not in rule:
        return True
    values = rule["measures"]
    if not isinstance(values, list):
        return False
    if (
        len(values) == 2
        and isinstance(values[0], (int, float))
        and isinstance(values[1], (int, float))
        and int(values[1]) > int(values[0])
    ):
        return int(values[0]) <= measure_number <= int(values[1])
    for value in values:
        if isinstance(value, list) and len(value) == 2:
            if int(value[0]) <= measure_number <= int(value[1]):
                return True
        elif isinstance(value, (int, float)) and int(value) == measure_number:
            return True
    return False


def _score_notes(config: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for measure in config["measures"]:
        number = int(measure["number"])
        for note in measure.get("notes", []):
            item = copy.deepcopy(note)
            item["measure"] = number
            item.setdefault("role", "principal")
            item.setdefault("velocity", 1.0)
            item.setdefault("duration_beats", 1.0)
            item.setdefault("text", None)
            result.append(item)
    return result


def _ornament_events(
    config: dict[str, Any],
    timeline: dict[str, Any],
    rng: np.random.Generator,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    rules = config.get("ornament_rules", [])
    if not rules:
        return events
    sample_rate = int(config["sample_rate"])
    for measure in config["measures"]:
        number = int(measure["number"])
        for note in measure.get("notes", []):
            instrument = str(note.get("instrument"))
            principal_beat = finite_float(note.get("score_beat"), 0.0)
            eligible = [
                rule
                for rule in rules
                if instrument in rule.get("apply_to_instruments", [])
                and _applies_to_measure(rule, number)
            ]
            for rule in eligible:
                if rng.random() >= finite_float(rule.get("probability"), 0.0):
                    continue
                duration_beats = finite_float(rule.get("duration_beats"), 0.1)
                offset_beats = finite_float(rule.get("offset_beats"), 0.0)
                ornament_beat = principal_beat - offset_beats
                nominal = score_sample_at_beat(timeline, ornament_beat)
                jitter_ms = finite_float(rule.get("timing_jitter_ms"), 0.0)
                jitter_samples = int(
                    round(rng.uniform(-jitter_ms, jitter_ms) * sample_rate / 1000.0)
                )
                start_sample = max(0, nominal + jitter_samples)
                duration_samples = max(
                    1,
                    int(round(duration_beats * (timeline["samples"][1] - timeline["samples"][0]))),
                )
                events.append(
                    {
                        "_score_order": len(events),
                        "note_id": f"{note['note_id']}_{rule.get('id', 'orn')}",
                        "pitch": int(note["pitch"]) + int(rule.get("interval_semitones", 0)),
                        "instrument": instrument,
                        "measure": number,
                        "score_beat": ornament_beat,
                        "duration_beats": duration_beats,
                        "velocity": finite_float(rule.get("strength_ratio"), 0.5),
                        "role": "ornament",
                        "ornament_of": str(note["note_id"]),
                        "source_rule": str(rule.get("id", "ornament")),
                        "nominal_score_sample": nominal,
                        "articulation_offset_samples": jitter_samples,
                        "start_sample": start_sample,
                        "end_sample": start_sample + duration_samples,
                    }
                )
    return events


def render_truth_events(config: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    timeline = build_beat_timeline(config)
    sample_rate = int(config["sample_rate"])
    seed = int(config["seed"])
    rng = np.random.Generator(np.random.PCG64(seed))
    events: list[dict[str, Any]] = []

    for note in _score_notes(config):
        instrument = config["instruments"][str(note["instrument"])]
        nominal = score_sample_at_beat(timeline, finite_float(note["score_beat"], 0.0))
        jitter_ms = finite_float(instrument.get("articulation_jitter_ms"), 0.0)
        offset_ms = finite_float(instrument.get("onset_offset_ms"), 0.0)
        jitter = int(round(rng.uniform(-jitter_ms, jitter_ms) * sample_rate / 1000.0))
        offset = int(round(offset_ms * sample_rate / 1000.0))
        start_sample = max(0, nominal + offset + jitter)
        duration_samples = max(
            1,
            score_sample_at_beat(
                timeline,
                finite_float(note["score_beat"], 0.0)
                + finite_float(note.get("duration_beats"), 1.0),
            )
            - nominal,
        )
        events.append(
            {
                "_score_order": len(events),
                "note_id": str(note["note_id"]),
                "pitch": int(note["pitch"]),
                "instrument": str(note["instrument"]),
                "measure": int(note["measure"]),
                "score_beat": finite_float(note["score_beat"], 0.0),
                "duration_beats": finite_float(note.get("duration_beats"), 1.0),
                "velocity": finite_float(note.get("velocity"), 1.0),
                "role": "principal",
                "ornament_of": None,
                "source_rule": None,
                "nominal_score_sample": nominal,
                "articulation_offset_samples": start_sample - nominal,
                "start_sample": start_sample,
                "end_sample": start_sample + duration_samples,
            }
        )

    events.extend(_ornament_events(config, timeline, rng))
    events.sort(key=lambda item: (item["start_sample"], item["_score_order"]))
    for index, event in enumerate(events):
        event["event_id"] = f"t{index:04d}_{event['note_id']}"
        event["midi"] = int(event["pitch"])
        event["note_name"] = _pitch_name(int(event["pitch"]))
        event["start_seconds"] = round(event["start_sample"] / sample_rate, 6)
        event["end_seconds"] = round(event["end_sample"] / sample_rate, 6)
        event.pop("_score_order", None)
    return events, timeline


def _synthesize_events(
    events: list[dict[str, Any]],
    instruments: dict[str, Any],
    sample_rate: int,
    total_samples: int,
    seed: int,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    rng = np.random.Generator(np.random.PCG64(seed + 991))
    mix = np.zeros(total_samples, dtype=np.float64)
    stems: dict[str, np.ndarray] = {
        name: np.zeros(total_samples, dtype=np.float64)
        for name in sorted(instruments)
    }
    for event in events:
        instrument = instruments[str(event["instrument"])]
        start = int(event["start_sample"])
        end = min(total_samples, int(event["end_sample"]))
        release_seconds = finite_float(instrument.get("release_seconds"), 0.03)
        release_samples = int(round(release_seconds * sample_rate))
        final_end = min(total_samples, end + release_samples)
        if final_end <= start:
            continue
        count = final_end - start
        time = np.arange(count, dtype=np.float64) / sample_rate
        attack_seconds = max(
            1.0 / sample_rate, finite_float(instrument.get("attack_seconds"), 0.01)
        )
        attack = np.clip(time / attack_seconds, 0.0, 1.0)
        attack = attack * attack * (3.0 - 2.0 * attack)
        decay_rate = max(0.0, finite_float(instrument.get("decay_rate"), 1.0))
        envelope = attack * np.exp(-decay_rate * time)
        release_start = max(0, (end - start) / sample_rate)
        if release_samples > 1 and count > release_samples:
            tail_positions = np.arange(release_samples, dtype=np.float64) / max(
                1, release_samples - 1
            )
            tail = 0.5 + 0.5 * np.cos(np.pi * tail_positions)
            envelope[count - release_samples :] *= tail

        frequency = 440.0 * 2.0 ** ((int(event["pitch"]) - 69) / 12.0)
        harmonics = instrument.get("harmonics", [1.0])
        waveform = np.zeros(count, dtype=np.float64)
        for harmonic_index, amplitude in enumerate(harmonics, start=1):
            harmonic_frequency = frequency * harmonic_index
            if harmonic_frequency >= sample_rate * 0.46:
                break
            phase = rng.uniform(0.0, 2.0 * math.pi)
            waveform += max(0.0, finite_float(amplitude, 0.0)) * np.sin(
                2.0 * math.pi * harmonic_frequency * time + phase
            )
        harmonic_sum = max(1.0, sum(max(0.0, finite_float(v, 0.0)) for v in harmonics))
        transient_scale = (
            0.24 if str(instrument.get("register", "")) == "low" else 0.10
        )
        transient = (
            transient_scale
            * np.exp(-time / 0.007)
            * rng.normal(0.0, 1.0, count)
        )
        gain = finite_float(instrument.get("gain"), 1.0)
        velocity = finite_float(event.get("velocity"), 1.0)
        note = gain * velocity * envelope * (
            waveform / harmonic_sum + transient
        )
        mix[start:final_end] += note
        stems.setdefault(str(event["instrument"]), np.zeros(total_samples)).__setitem__(
            slice(start, final_end),
            stems.get(str(event["instrument"]), np.zeros(total_samples))[start:final_end]
            + note,
        )
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0.92:
        scale = 0.92 / peak
        mix *= scale
        for name in stems:
            stems[name] *= scale
    return mix, stems


def generate_performance(
    config_path: Path, output_dir: Path
) -> dict[str, Any]:
    config = load_score_config(config_path)
    score = score_document(config)
    output_dir.mkdir(parents=True, exist_ok=True)

    events, timeline = render_truth_events(config)
    sample_rate = int(config["sample_rate"])
    tail_seconds = finite_float(config.get("tail_seconds"), 0.08)
    total_samples = max(
        max(int(event["end_sample"]) for event in events),
        int(timeline["samples"][-1]),
    ) + int(round(tail_seconds * sample_rate))
    mix, stems_by_instrument = _synthesize_events(
        events, config["instruments"], sample_rate, total_samples, int(config["seed"])
    )

    score_path = output_dir / "score.json"
    audio_path = output_dir / "performance.wav"
    write_json(score_path, score)
    write_wav_pcm16(audio_path, mix, sample_rate)
    audio_sha = file_sha256(audio_path)

    render_options = config.get("render", {})
    stem_files: list[dict[str, Any]] = []
    write_stems = bool(render_options.get("write_stems", False))
    if render_options.get("stem_tracks"):
        write_stems = True
    if write_stems:
        for instrument_name in sorted(stems_by_instrument):
            stem_path = output_dir / "stems" / f"{instrument_name}.wav"
            write_wav_pcm16(stem_path, stems_by_instrument[instrument_name], sample_rate)
            stem_files.append(
                {
                    "instrument": instrument_name,
                    "file": str(stem_path.relative_to(output_dir)),
                    "sha256": file_sha256(stem_path),
                }
            )

    beats: list[dict[str, Any]] = []
    for index in range(timeline["beat_count"]):
        next_sample = int(timeline["samples"][index + 1])
        sample = int(timeline["samples"][index])
        period_samples = next_sample - sample
        beats.append(
            {
                "bpm": round(float(timeline["bpms"][index]), 6),
                "index": index,
                "period_samples": period_samples,
                "period_seconds": round(period_samples / sample_rate, 6),
                "sample": sample,
                "score_beat": index,
                "start_seconds": round(sample / sample_rate, 6),
            }
        )

    measure_boundaries: list[dict[str, Any]] = []
    for measure in config["measures"]:
        start_beat = finite_float(measure.get("start_beat"), 0.0)
        end_beat = finite_float(measure.get("end_beat"), 0.0)
        start_sample = score_sample_at_beat(timeline, start_beat)
        end_sample = score_sample_at_beat(timeline, end_beat)
        measure_boundaries.append(
            {
                "beats": finite_float(measure.get("beats"), 4.0),
                "end_beat": end_beat,
                "end_sample": end_sample,
                "end_seconds": round(end_sample / sample_rate, 6),
                "measure": int(measure["number"]),
                "start_beat": start_beat,
                "start_sample": start_sample,
                "start_seconds": round(start_sample / sample_rate, 6),
            }
        )

    segment_rows: list[dict[str, Any]] = []
    for segment in config.get("segments", []):
        measures = segment.get("measures", [])
        if not measures:
            continue
        start_beat = min(
            finite_float(measure.get("start_beat"), 0.0)
            for measure in config["measures"]
            if int(measure["number"]) == int(measures[0])
        )
        end_beat = max(
            finite_float(measure.get("end_beat"), 0.0)
            for measure in config["measures"]
            if int(measure["number"]) == int(measures[-1])
        )
        segment_rows.append(
            {
                "description": str(segment.get("description", "")),
                "end_sample": score_sample_at_beat(timeline, end_beat),
                "measures": [int(value) for value in measures],
                "name": str(segment.get("name", "")),
                "start_sample": score_sample_at_beat(timeline, start_beat),
            }
        )

    truth = {
        "audio_duration_samples": total_samples,
        "audio_file": "performance.wav",
        "audio_sha256": audio_sha,
        "beats": beats,
        "measure_boundaries": measure_boundaries,
        "notes": events,
        "pre_roll_seconds": timeline["pre_roll_seconds"],
        "sample_rate": sample_rate,
        "schema_version": "truth/1.0",
        "score_summary": {
            "beat_positions": list(range(timeline["beat_count"])),
            "beats_per_measure": finite_float(config.get("beats_per_measure"), 4.0),
            "measures": len(config["measures"]),
            "pickup_beats": finite_float(config.get("pickup_beats"), 0.0),
            "rendered_events": len(events),
            "score_notes": sum(
                len(measure.get("notes", [])) for measure in config["measures"]
            ),
            "tempo_curve": copy.deepcopy(config["tempo_curve"]),
        },
        "seed": int(config["seed"]),
        "segments": segment_rows,
        "title": str(config.get("title", "")),
    }
    truth_path = output_dir / "truth.json"
    write_json(truth_path, truth)

    manifest = {
        "audio_duration_samples": total_samples,
        "audio_sha256": audio_sha,
        "config_sha256": object_sha256(config),
        "files": {
            "audio": "performance.wav",
            "score": "score.json",
            "truth": "truth.json",
        },
        "generator_version": GENERATOR_VERSION,
        "rendered_events": len(events),
        "sample_rate": sample_rate,
        "schema_version": "generation/1.0",
        "score_sha256": file_sha256(score_path),
        "seed": int(config["seed"]),
        "stems": stem_files,
        "truth_sha256": file_sha256(truth_path),
    }
    write_json(output_dir / "generation_manifest.json", manifest)
    return manifest

