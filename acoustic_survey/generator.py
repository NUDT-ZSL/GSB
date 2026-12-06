from __future__ import annotations

import csv
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .classify import CategoryLadder, stabilize_category_sequence
from .features import compute_frame_features
from .grid import assign_bar_interval
from .utils import dump_json, ensure_dir, sha256_file, write_csv, write_wav


STATIONS: list[dict[str, Any]] = [
    {"station_id": "S01", "x_m": -12.0, "y_m": 8.0, "height_m": 1.6, "role": "近西侧工地", "notes": "高频成分较明显"},
    {"station_id": "S02", "x_m": 18.0, "y_m": -6.0, "height_m": 1.6, "role": "近东南工地", "notes": "距施工源最近"},
    {"station_id": "S03", "x_m": 24.0, "y_m": 22.0, "height_m": 1.6, "role": "近东北工地", "notes": "机械中频突出"},
    {"station_id": "S04", "x_m": -30.0, "y_m": -18.0, "height_m": 1.8, "role": "远西南测点", "notes": "临交通支路"},
    {"station_id": "S05", "x_m": 48.0, "y_m": 10.0, "height_m": 1.8, "role": "远东测点", "notes": "交通噪声与施工混合"},
    {"station_id": "S06", "x_m": -6.0, "y_m": 46.0, "height_m": 2.0, "role": "远北测点", "notes": "低频轰鸣为主"},
]

SOURCES: dict[str, dict[str, Any]] = {
    "C1": {"x_m": 8.0, "y_m": 10.0, "kind": "regular_construction", "name": "主体施工机械阶梯声源"},
    "T1": {"x_m": -42.0, "y_m": -28.0, "kind": "traffic", "name": "西南支路交通流"},
    "T2": {"x_m": 52.0, "y_m": 28.0, "kind": "traffic", "name": "东侧道路交通流"},
    "L1": {"x_m": -58.0, "y_m": 52.0, "kind": "sporadic_low_snr", "name": "远端偶发噪声"},
    "B1": {"x_m": 2.0, "y_m": -30.0, "kind": "periodic_beep", "name": "周期倒车提示音"},
}

BEAT_PERIOD_S = 0.60
BEATS_PER_BAR = 4
BAR_PERIOD_S = BEAT_PERIOD_S * BEATS_PER_BAR


@dataclass
class SyntheticEvent:
    truth_event_id: str
    source_id: str
    start_s: float
    end_s: float
    profile: str
    category_step: str
    regular: bool
    pulse_period_s: float | None = None
    amplitude: float = 0.34
    localization_expected_reliable: bool = True
    note: str = ""


def build_event_plan() -> list[SyntheticEvent]:
    events: list[SyntheticEvent] = []
    sequence = ["HIGH_HISS", "MECHANICAL_DRONE", "LOW_RUMBLE"]
    event_number = 1
    cluster_starts = [4, 8, 12, 16, 20, 24]
    for cluster_index, first_bar in enumerate(cluster_starts):
        for offset in range(3):
            bar_number = first_bar + offset
            start_s = bar_number * BAR_PERIOD_S
            if offset == 2:
                duration_s = 2.86 + 0.04 * (cluster_index % 2)
                note = "跨小节边界事件"
            else:
                duration_s = 1.58 + 0.14 * ((cluster_index + offset) % 3)
                note = "节拍网格施工事件"
            step = sequence[(event_number - 1) % len(sequence)]
            events.append(
                SyntheticEvent(
                    truth_event_id=f"TRUTH-C{event_number:03d}",
                    source_id="C1",
                    start_s=round(start_s, 6),
                    end_s=round(start_s + duration_s, 6),
                    profile=step,
                    category_step=step,
                    regular=True,
                    pulse_period_s=BEAT_PERIOD_S,
                    amplitude=0.43 + 0.018 * (event_number % 4),
                    note=note,
                )
            )
            event_number += 1

    late_construction = [
        ("TRUTH-C019", 69.6, 70.9, "HIGH_HISS", 0.44, "后段高频施工事件"),
        ("TRUTH-C020", 72.0, 73.3, "MECHANICAL_DRONE", 0.45, "后段机械中频事件"),
        ("TRUTH-C021", 76.8, 79.6, "LOW_RUMBLE", 0.44, "跨小节低频施工事件"),
        ("TRUTH-C022", 85.2, 87.6, "MECHANICAL_DRONE", 0.46, "跨两小节等重叠边界事件，主小节按起点所在小节仲裁"),
    ]
    for truth_id, start_s, end_s, profile, amplitude, note in late_construction:
        events.append(
            SyntheticEvent(
                truth_event_id=truth_id,
                source_id="C1",
                start_s=start_s,
                end_s=end_s,
                profile=profile,
                category_step=profile,
                regular=True,
                pulse_period_s=BEAT_PERIOD_S,
                amplitude=amplitude,
                note=note,
            )
        )

    traffic_plan = [
        ("TRUTH-T005", "T2", 0.8, 3.2, 0.34),
        ("TRUTH-T001", "T1", 3.7, 6.1, 0.34),
        ("TRUTH-T010", "T2", 6.6, 8.9, 0.32),
        ("TRUTH-T007", "T1", 88.2, 90.4, 0.36),
        ("TRUTH-T008", "T2", 90.9, 93.1, 0.34),
        ("TRUTH-T009", "T1", 93.6, 95.6, 0.32),
    ]
    for truth_id, source_id, start, end, amplitude in traffic_plan:
        events.append(
            SyntheticEvent(
                truth_event_id=truth_id,
                source_id=source_id,
                start_s=start,
                end_s=end,
                profile="LOW_RUMBLE",
                category_step="LOW_RUMBLE",
                regular=False,
                pulse_period_s=None,
                amplitude=amplitude,
                note="不规则交通通过噪声",
            )
        )

    events.append(
        SyntheticEvent(
            truth_event_id="TRUTH-L001",
            source_id="L1",
            start_s=80.8,
            end_s=84.4,
            profile="LOW_RUMBLE",
            category_step="LOW_RUMBLE",
            regular=False,
            amplitude=0.105,
            localization_expected_reliable=False,
            note="远端低信噪比偶发噪声",
        )
    )
    events.append(
        SyntheticEvent(
            truth_event_id="TRUTH-B001",
            source_id="B1",
            start_s=66.0,
            end_s=68.8,
            profile="PERIODIC_BEEP",
            category_step="MECHANICAL_DRONE",
            regular=False,
            pulse_period_s=BEAT_PERIOD_S,
            amplitude=0.40,
            localization_expected_reliable=False,
            note="周期脉冲导致GCC时延峰模糊",
        )
    )
    events.sort(key=lambda item: item.start_s)
    return events


def _envelope(n_samples: int, sample_rate: int, attack_s: float = 0.08, release_s: float = 0.18) -> np.ndarray:
    envelope = np.ones(n_samples, dtype=np.float64)
    attack = min(int(attack_s * sample_rate), n_samples // 3)
    release = min(int(release_s * sample_rate), n_samples // 3)
    if attack > 0:
        envelope[:attack] = np.linspace(0.0, 1.0, attack, endpoint=True)
    if release > 0:
        envelope[-release:] *= np.linspace(1.0, 0.0, release, endpoint=True)
    return envelope


def _colored_noise(n_samples: int, rng: np.random.Generator, sample_rate: int, cutoff_hz: float, highpass_hz: float = 0.0) -> np.ndarray:
    white = rng.standard_normal(n_samples)
    spectrum = np.fft.rfft(white)
    frequencies = np.fft.rfftfreq(n_samples, d=1.0 / sample_rate)
    low_response = 1.0 / (1.0 + (frequencies / max(cutoff_hz, 1.0)) ** 2)
    high_response = 1.0 / (1.0 + (max(highpass_hz, 1.0) / np.maximum(frequencies, 1e-6)) ** 2) if highpass_hz > 0 else 1.0
    shaped = np.fft.irfft(spectrum * low_response * high_response, n=n_samples)
    scale = float(np.std(shaped) + 1e-12)
    return shaped / scale


def _tone(n_samples: int, sample_rate: int, frequency_hz: float, amplitude: float, phase: float = 0.0, harmonics: list[tuple[float, float]] | None = None) -> np.ndarray:
    time = np.arange(n_samples, dtype=np.float64) / sample_rate
    signal = amplitude * np.sin(2.0 * np.pi * frequency_hz * time + phase)
    for harmonic_frequency, harmonic_amplitude in harmonics or []:
        signal += harmonic_amplitude * np.sin(2.0 * np.pi * harmonic_frequency * time + phase * 0.37)
    return signal


def _pulse_train(n_samples: int, sample_rate: int, period_s: float, pulse_width_s: float, amplitude: float, frequency_hz: float, rng: np.random.Generator) -> np.ndarray:
    signal = np.zeros(n_samples, dtype=np.float64)
    period_samples = max(1, int(round(period_s * sample_rate)))
    width_samples = max(8, int(round(pulse_width_s * sample_rate)))
    for start in range(0, n_samples, period_samples):
        end = min(n_samples, start + width_samples)
        if end <= start:
            continue
        local_time = np.arange(end - start) / sample_rate
        pulse_envelope = np.hanning(end - start)
        tone = np.sin(2.0 * np.pi * frequency_hz * local_time)
        noise = rng.standard_normal(end - start) * 0.12
        signal[start:end] += amplitude * pulse_envelope * (0.78 * tone + noise)
    return signal


def synthesize_event(event: SyntheticEvent, rng: np.random.Generator, sample_rate: int) -> np.ndarray:
    n_samples = max(1, int(round(event.end_s - event.start_s) * sample_rate))
    time = np.arange(n_samples, dtype=np.float64) / sample_rate
    signal = np.zeros(n_samples, dtype=np.float64)
    profile = event.profile

    if profile == "LOW_RUMBLE":
        signal += 0.55 * _colored_noise(n_samples, rng, sample_rate, cutoff_hz=180.0)
        signal += _tone(n_samples, sample_rate, 58.0, 0.22, harmonics=[(116.0, 0.12), (174.0, 0.06)])
        signal += _tone(n_samples, sample_rate, 92.0, 0.10)
        envelope = _envelope(n_samples, sample_rate, attack_s=0.35, release_s=0.55)
        # Traffic pass-by has a broad level swell.
        swell = 0.72 + 0.28 * np.sin(np.pi * np.clip(time / max(event.end_s - event.start_s, 1e-6), 0.0, 1.0)) ** 2
        signal *= envelope * swell
    elif profile == "MECHANICAL_DRONE":
        signal += 0.22 * _colored_noise(n_samples, rng, sample_rate, cutoff_hz=1100.0, highpass_hz=120.0)
        signal += _tone(
            n_samples,
            sample_rate,
            220.0,
            0.20,
            harmonics=[(330.0, 0.16), (440.0, 0.13), (660.0, 0.08), (880.0, 0.045)],
        )
        signal += _tone(n_samples, sample_rate, 110.0, 0.12, harmonics=[(220.0, 0.08)])
        envelope = _envelope(n_samples, sample_rate, attack_s=0.06, release_s=0.16)
        signal *= envelope
    elif profile == "HIGH_HISS":
        signal += 0.34 * _colored_noise(n_samples, rng, sample_rate, cutoff_hz=6500.0, highpass_hz=1700.0)
        signal += _tone(
            n_samples,
            sample_rate,
            2400.0,
            0.10,
            harmonics=[(3600.0, 0.09), (4800.0, 0.07), (5400.0, 0.045)],
        )
        signal += _tone(n_samples, sample_rate, 320.0, 0.12, harmonics=[(640.0, 0.08), (960.0, 0.05)])
        envelope = _envelope(n_samples, sample_rate, attack_s=0.05, release_s=0.14)
        signal *= envelope
    elif profile == "PERIODIC_BEEP":
        signal += 0.12 * _colored_noise(n_samples, rng, sample_rate, cutoff_hz=2200.0, highpass_hz=250.0)
        signal += _pulse_train(
            n_samples,
            sample_rate,
            period_s=event.pulse_period_s or BEAT_PERIOD_S,
            pulse_width_s=0.10,
            amplitude=0.82,
            frequency_hz=1450.0,
            rng=rng,
        )
        signal *= _envelope(n_samples, sample_rate, attack_s=0.03, release_s=0.12)
    else:
        signal += 0.2 * rng.standard_normal(n_samples)
        signal *= _envelope(n_samples, sample_rate)

    if event.regular and event.pulse_period_s:
        pulse_frequency = 180.0 if profile == "LOW_RUMBLE" else (1250.0 if profile == "HIGH_HISS" else 320.0)
        pulse = _pulse_train(
            n_samples,
            sample_rate,
            period_s=event.pulse_period_s,
            pulse_width_s=0.16,
            amplitude=0.22 if profile != "PERIODIC_BEEP" else 0.0,
            frequency_hz=pulse_frequency,
            rng=rng,
        )
        signal += pulse
        # Deterministic mechanical amplitude modulation at the beat period.
        modulation = 0.88 + 0.12 * np.cos(2.0 * np.pi * time / event.pulse_period_s)
        signal *= modulation

    peak = float(np.max(np.abs(signal)) + 1e-12)
    return event.amplitude * signal / peak


def station_channel_response(n_samples: int, sample_rate: int, distance_m: float) -> np.ndarray:
    frequencies = np.fft.rfftfreq(n_samples, d=1.0 / sample_rate)
    absorption_db = 0.045 * distance_m * (frequencies / 1000.0) ** 1.15
    geometric_gain = 26.0 / (distance_m + 10.0)
    response = geometric_gain * 10.0 ** (-absorption_db / 20.0)
    response[0] = geometric_gain
    return response


def apply_station_channel(dry: np.ndarray, sample_rate: int, distance_m: float) -> np.ndarray:
    spectrum = np.fft.rfft(dry)
    response = station_channel_response(len(dry), sample_rate, distance_m)
    filtered = np.fft.irfft(spectrum * response, n=len(dry))
    return filtered.astype(np.float64)


def station_distance(source: dict[str, Any], station: dict[str, Any]) -> float:
    return float(math.hypot(source["x_m"] - station["x_m"], source["y_m"] - station["y_m"]))


def generate_sound_levels(audio: np.ndarray, sample_rate: int, window_s: float = 0.1) -> list[dict[str, Any]]:
    window_samples = max(1, int(round(window_s * sample_rate)))
    rows: list[dict[str, Any]] = []
    for start in range(0, len(audio) - window_samples + 1, window_samples):
        block = audio[start : start + window_samples]
        rms = float(np.sqrt(np.mean(block**2) + 1e-12))
        time_s = (start + window_samples / 2.0) / sample_rate
        laeq_db = 10.0 * math.log10(rms**2 + 1e-12) + 82.0
        rows.append({"time_s": round(time_s, 3), "laeq_db": round(laeq_db, 3)})
    return rows


def generate_dataset(config: dict[str, Any], output_dir: str | Path, seed: int | None = None) -> dict[str, Any]:
    output = ensure_dir(output_dir)
    audio_dir = ensure_dir(output / "audio")
    truth_dir = ensure_dir(output / "truth")
    actual_seed = int(config.get("seed", 20261207) if seed is None else seed)
    rng = np.random.default_rng(actual_seed)
    sample_rate = int(config["sample_rate"])
    duration_s = float(config.get("duration_s", 96.0))
    n_samples = int(round(duration_s * sample_rate))
    speed = float(config.get("sound_speed_m_s", 343.0))
    events = build_event_plan()

    station_audio: dict[str, np.ndarray] = {station["station_id"]: np.zeros(n_samples, dtype=np.float64) for station in STATIONS}
    station_truth_shift: dict[str, float] = {}
    station_distances: dict[str, dict[str, float]] = {station["station_id"]: {} for station in STATIONS}

    for station in STATIONS:
        station_id = station["station_id"]
        for source_id, source in SOURCES.items():
            station_distances[station_id][source_id] = station_distance(source, station)
        # Grid translation is the acoustic propagation delay of C1, whose beat grid is canonical t=kP.
        station_truth_shift[station_id] = round(station_distances[station_id]["C1"] / speed, 6)

    for event in events:
        dry = synthesize_event(event, rng, sample_rate)
        source = SOURCES[event.source_id]
        for station in STATIONS:
            station_id = station["station_id"]
            distance = station_distance(source, station)
            colored = apply_station_channel(dry, sample_rate, distance)
            delay_samples = int(round(distance / speed * sample_rate))
            start_sample = int(round(event.start_s * sample_rate)) + delay_samples
            end_sample = min(n_samples, start_sample + len(colored))
            if end_sample <= start_sample or start_sample >= n_samples:
                continue
            length = end_sample - start_sample
            station_audio[station_id][start_sample:end_sample] += colored[:length]

    for station in STATIONS:
        station_id = station["station_id"]
        distance_c1 = station_distances[station_id]["C1"]
        ambient_cutoff = float(np.clip(260.0 * (28.0 / max(distance_c1, 8.0)), 120.0, 420.0))
        ambient_noise = 0.011 * _colored_noise(n_samples, rng, sample_rate, cutoff_hz=ambient_cutoff)
        ambient_hum = 0.0065 * _tone(n_samples, sample_rate, 50.0, 1.0, harmonics=[(100.0, 0.35), (150.0, 0.12)])
        station_audio[station_id] += ambient_noise + ambient_hum
        peak = float(np.max(np.abs(station_audio[station_id])) + 1e-12)
        if peak > 0.98:
            station_audio[station_id] *= 0.97 / peak
        write_wav(audio_dir / f"{station_id}.wav", station_audio[station_id], sample_rate)

    recording_rows: list[dict[str, Any]] = []
    station_rows: list[dict[str, Any]] = []
    level_rows: list[dict[str, Any]] = []
    for station in STATIONS:
        station_id = station["station_id"]
        audio_rel = f"audio/{station_id}.wav"
        audio_path = output / audio_rel
        digest = sha256_file(audio_path)
        recording_rows.append(
            {
                "station_id": station_id,
                "audio_path": audio_rel,
                "sample_rate": sample_rate,
                "channels": 1,
                "duration_s": round(duration_s, 6),
                "sha256": digest,
            }
        )
        station_rows.append(
            {
                "station_id": station_id,
                "x_m": station["x_m"],
                "y_m": station["y_m"],
                "height_m": station["height_m"],
                "role": station["role"],
                "notes": station["notes"],
            }
        )
        for level_row in generate_sound_levels(station_audio[station_id], sample_rate):
            level_rows.append({"station_id": station_id, **level_row})

    write_csv(output / "recordings.csv", recording_rows)
    write_csv(output / "stations.csv", station_rows)
    write_csv(output / "sound_levels.csv", level_rows)

    ladder = CategoryLadder.from_config(config)
    frame_truth_rows: list[dict[str, Any]] = []
    station_frame_truth: dict[str, list[dict[str, Any]]] = {}
    for station in STATIONS:
        station_id = station["station_id"]
        features = compute_frame_features(station_audio[station_id], station_id, config)
        raw_indices, stable_indices, smoothed = stabilize_category_sequence(features.centroid_hz, ladder, config)
        truth_indices = raw_indices  # actual ladder bin of generated acoustic frame
        rows = []
        for frame_index, time_s in enumerate(features.times_s):
            true_code = ladder.codes[int(truth_indices[frame_index])]
            row = {
                "station_id": station_id,
                "frame_index": frame_index,
                "time_s": round(float(time_s), 6),
                "true_category": true_code,
                "raw_centroid_hz": round(float(features.centroid_hz[frame_index]), 3),
                "stable_category_reference": ladder.codes[int(stable_indices[frame_index])],
            }
            rows.append(row)
            frame_truth_rows.append(row)
        station_frame_truth[station_id] = rows
    write_csv(truth_dir / "frame_category_truth.csv", frame_truth_rows)

    event_truth_rows = []
    for event in events:
        source = SOURCES[event.source_id]
        reference_distance = station_distance(source, STATIONS[1])
        azimuth = round((math.degrees(math.atan2(source["x_m"] - 0.0, source["y_m"] - 0.0)) + 360.0) % 360.0, 3)
        primary_bar = int(assign_bar_interval(event.start_s, event.end_s, BAR_PERIOD_S)["primary_bar"])
        event_truth_rows.append(
            {
                "truth_event_id": event.truth_event_id,
                "source_id": event.source_id,
                "source_kind": source["kind"],
                "start_s": event.start_s,
                "end_s": event.end_s,
                "duration_s": round(event.end_s - event.start_s, 6),
                "profile": event.profile,
                "category_step": event.category_step,
                "regular": bool(event.regular),
                "pulse_period_s": event.pulse_period_s or "",
                "source_x_m": source["x_m"],
                "source_y_m": source["y_m"],
                "azimuth_deg_reference_origin": azimuth,
                "reference_station_id": "S02",
                "reference_distance_m": round(reference_distance, 3),
                "primary_bar": primary_bar,
                "expected_localization_reliable": bool(event.localization_expected_reliable),
                "note": event.note,
            }
        )
    write_csv(truth_dir / "event_truth.csv", event_truth_rows)

    beat_truth_rows = [
        {"beat_index": index, "beat_time_s": round(index * BEAT_PERIOD_S, 6), "bar_number": index // BEATS_PER_BAR, "beat_in_bar": index % BEATS_PER_BAR}
        for index in range(int(math.floor(duration_s / BEAT_PERIOD_S)) + 1)
    ]
    write_csv(truth_dir / "beat_grid_truth.csv", beat_truth_rows)

    ground_truth = {
        "schema_version": "1.0",
        "seed": actual_seed,
        "sample_rate": sample_rate,
        "duration_s": duration_s,
        "beat_period_s": BEAT_PERIOD_S,
        "beats_per_bar": BEATS_PER_BAR,
        "bar_period_s": BAR_PERIOD_S,
        "canonical_beat_origin_s": 0.0,
        "category_ladder": config["category_ladder"],
        "stations": STATIONS,
        "sources": SOURCES,
        "station_grid_shift_s": station_truth_shift,
        "station_propagation_delay_s": {
            station["station_id"]: {source_id: round(distance / speed, 6) for source_id, distance in distances.items()}
            for station, distances in zip(STATIONS, station_distances.values())
        },
        "events": [asdict(event) for event in events],
        "expected_regular_source_id": "C1",
        "expected_sporadic_source_ids": ["T1", "T2", "L1", "B1"],
        "acceptance_tolerances": {
            "category_accuracy_min": 0.95,
            "beat_period_abs_error_s": 0.012,
            "grid_shift_abs_error_s": 0.08,
            "event_match_center_tolerance_s": 0.6,
            "bar_accuracy_min": 0.95,
            "azimuth_error_deg_max": 9.0,
        },
    }
    dump_json(truth_dir / "ground_truth.json", ground_truth, sort_keys=True)
    dump_json(output / "MANIFEST.json", {
        "dataset": "multi_station_construction_acoustics",
        "seed": actual_seed,
        "sample_rate": sample_rate,
        "duration_s": duration_s,
        "station_count": len(STATIONS),
        "event_count": len(events),
        "files": [
            "recordings.csv", "stations.csv", "sound_levels.csv",
            *[f"audio/{station['station_id']}.wav" for station in STATIONS],
            "truth/ground_truth.json",
            "truth/frame_category_truth.csv",
            "truth/event_truth.csv",
            "truth/beat_grid_truth.csv",
        ],
    }, sort_keys=True)

    checksum_files = [
        path for path in output.rglob("*") if path.is_file() and path.name != "checksums.json"
    ]
    checksums = {
        str(path.relative_to(output)).replace("\\", "/"): sha256_file(path)
        for path in sorted(checksum_files, key=lambda item: str(item.relative_to(output)))
    }
    dump_json(output / "checksums.json", {"seed": actual_seed, "sha256": checksums}, sort_keys=True)
    return ground_truth
