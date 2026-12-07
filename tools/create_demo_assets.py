"""Create deterministic local demo assets and synthetic speech clips."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np


ROOT = Path(__file__).resolve().parent.parent
ASSET_DIR = ROOT / "assets"
AUDIO_DIR = ASSET_DIR / "audio"
ANNOTATION_DIR = ASSET_DIR / "phonemes"
SAMPLE_RATE = 16000


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def write_wav(path: Path, samples: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    values = np.clip(samples, -1.0, 1.0)
    pcm = np.round(values * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm.tobytes())


def envelope(count: int, attack: float = 0.008, release: float = 0.012) -> np.ndarray:
    result = np.ones(count, dtype=np.float64)
    attack_count = min(count, max(1, int(attack * SAMPLE_RATE)))
    release_count = min(count, max(1, int(release * SAMPLE_RATE)))
    result[:attack_count] = np.linspace(0.0, 1.0, attack_count)
    result[-release_count:] *= np.linspace(1.0, 0.0, release_count)
    return result


def vowel(
    duration: float, f0: float, amplitude: float, seed: int
) -> np.ndarray:
    count = max(1, int(duration * SAMPLE_RATE))
    time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    rng = np.random.default_rng(seed)
    vibrato = 1.0 + 0.010 * np.sin(2 * np.pi * 5.2 * time + seed * 0.1)
    phase = 2 * np.pi * np.cumsum(f0 * vibrato) / SAMPLE_RATE
    signal = (
        0.72 * np.sin(phase)
        + 0.20 * np.sin(2 * phase + 0.2)
        + 0.08 * np.sin(3 * phase + 0.6)
    )
    signal += rng.normal(0.0, 0.006, count)
    return amplitude * signal * envelope(count)


def fricative(
    duration: float, amplitude: float, seed: int, highpass: bool = False
) -> np.ndarray:
    count = max(1, int(duration * SAMPLE_RATE))
    rng = np.random.default_rng(seed)
    signal = rng.normal(0.0, 1.0, count)
    if highpass:
        signal = np.diff(signal, prepend=signal[0])
    signal /= max(float(np.max(np.abs(signal))), 1e-9)
    signal += 0.15 * np.sin(
        2 * np.pi * (1100 + seed % 300) * np.arange(count) / SAMPLE_RATE
    )
    return amplitude * signal * envelope(count, 0.004, 0.008)


def nasal(
    duration: float, f0: float, amplitude: float, seed: int
) -> np.ndarray:
    count = max(1, int(duration * SAMPLE_RATE))
    time = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    signal = np.sin(2 * np.pi * f0 * time)
    signal += 0.22 * np.sin(2 * np.pi * 2 * f0 * time + 0.4)
    signal += 0.05 * np.random.default_rng(seed).normal(0.0, 1.0, count)
    return 0.45 * amplitude * signal * envelope(count, 0.006, 0.010)


def plosive(duration: float, amplitude: float, seed: int) -> np.ndarray:
    count = max(1, int(duration * SAMPLE_RATE))
    rng = np.random.default_rng(seed)
    burst_count = min(count, max(1, int(0.010 * SAMPLE_RATE)))
    signal = np.zeros(count, dtype=np.float64)
    signal[:burst_count] = rng.normal(0.0, 1.0, burst_count)
    signal[:burst_count] /= max(float(np.max(np.abs(signal))), 1e-9)
    signal *= 0.80 * amplitude
    return signal * envelope(count, 0.001, 0.004)


def synthesize_phone(
    phoneme: str, duration: float, amplitude: float, seed: int
) -> np.ndarray:
    if phoneme == "SIL":
        return np.zeros(max(1, int(duration * SAMPLE_RATE)), dtype=np.float64)
    if phoneme in {"P", "T", "K", "B", "D", "G", "CH", "JH"}:
        return plosive(duration, amplitude, seed)
    if phoneme in {"S", "SH", "F", "TH", "HH", "Z", "V", "DH", "ZH"}:
        return fricative(
            duration,
            amplitude,
            seed,
            highpass=phoneme in {"S", "SH", "Z", "ZH"},
        )
    if phoneme in {"M", "N", "NG"}:
        return nasal(duration, 115.0 + seed % 25, amplitude, seed)
    f0 = {
        "IY": 235.0,
        "IH": 205.0,
        "EY": 185.0,
        "EH": 175.0,
        "AE": 180.0,
        "AA": 145.0,
        "AH": 155.0,
        "AO": 135.0,
        "OW": 150.0,
        "UW": 135.0,
        "UH": 150.0,
        "ER": 145.0,
        "AW": 160.0,
        "AY": 170.0,
        "OY": 165.0,
        "L": 150.0,
        "R": 145.0,
        "W": 140.0,
        "Y": 210.0,
    }.get(phoneme, 160.0)
    return vowel(duration, f0, amplitude, seed)


def make_clip(
    name: str,
    phones: list[tuple[str, float]],
    amplitude: float,
    seed: int,
    extreme_phone: str | None = None,
) -> None:
    prepend = np.zeros(int(0.020 * SAMPLE_RATE), dtype=np.float64)
    trailing = np.zeros(int(0.035 * SAMPLE_RATE), dtype=np.float64)
    pieces = [prepend]
    intervals = []
    cursor = prepend.size / SAMPLE_RATE
    for index, (phoneme, duration) in enumerate(phones):
        phone_amplitude = 1.8 if phoneme == extreme_phone else amplitude
        signal = synthesize_phone(
            phoneme, duration, phone_amplitude, seed + index * 17
        )
        pieces.append(signal)
        end = cursor + signal.size / SAMPLE_RATE
        intervals.append(
            {
                "phoneme": phoneme,
                "start": round(cursor, 6),
                "end": round(end, 6),
            }
        )
        cursor = end
    pieces.append(trailing)
    samples = np.concatenate(pieces)
    write_wav(AUDIO_DIR / f"{name}.wav", samples)
    write_json(
        ANNOTATION_DIR / f"{name}.json",
        {
            "schema": "phoneme-boundaries/v1",
            "sample_rate": SAMPLE_RATE,
            "phoneme_intervals": intervals,
        },
    )


def build_character_asset() -> None:
    vertex_count = 16
    grid = []
    for y in (0.50, 0.15, -0.15, -0.50):
        for x in (-0.50, -0.17, 0.17, 0.50):
            grid.append([round(x, 5), round(y, 5), 0.0])
    indices = []
    for row in range(3):
        for column in range(3):
            top_left = row * 4 + column
            top_right = top_left + 1
            bottom_left = top_left + 4
            bottom_right = bottom_left + 1
            indices.append([top_left, top_right, bottom_right])
            indices.append([top_left, bottom_right, bottom_left])

    jaw = []
    width = []
    smile = []
    brow = []
    for index, (x, y, _z) in enumerate(grid):
        vertical_weight = max(0.0, -y) + 0.15
        jaw.append(
            [
                round(0.010 * x * vertical_weight, 7),
                round(-0.065 * vertical_weight, 7),
                0.0,
            ]
        )
        width.append(
            [
                round(0.018 * (1.0 if x < 0 else -1.0) * vertical_weight, 7),
                0.0,
                0.0,
            ]
        )
        corner = 1.0 if abs(x) > 0.45 and y <= 0.15 else 0.0
        smile.append(
            [
                round(0.008 * (1.0 if x < 0 else -1.0) * corner, 7),
                round(0.014 * corner, 7),
                0.0,
            ]
        )
        brow.append(
            [0.0, round(0.020 if y > 0.40 else 0.0, 7), 0.0]
        )

    asset = {
        "schema": "character-mesh-blendshapes/v1",
        "version": "character-v1-demo",
        "mesh": {
            "vertex_count": vertex_count,
            "vertices": grid,
            "triangles": indices,
        },
        "blendshapes": [
            {
                "name": "jaw_open",
                "min": 0.0,
                "max": 1.20,
                "deltas": jaw,
            },
            {
                "name": "mouth_wide",
                "min": 0.0,
                "max": 1.20,
                "deltas": width,
            },
            {
                "name": "smile",
                "min": -0.30,
                "max": 1.00,
                "deltas": smile,
            },
            {
                "name": "brow_raise",
                "min": -0.30,
                "max": 0.90,
                "deltas": brow,
            },
        ],
    }
    write_json(ASSET_DIR / "character_asset.json", asset)


def build_viseme_table() -> None:
    ranges = {
        "SIL": ((0.0, 0.05), (0.0, 0.10)),
        "AA": ((0.65, 0.95), (0.55, 0.85)),
        "AE": ((0.55, 0.85), (0.65, 0.90)),
        "AH": ((0.35, 0.65), (0.35, 0.65)),
        "AO": ((0.55, 0.90), (0.45, 0.70)),
        "AW": ((0.65, 0.95), (0.50, 0.80)),
        "AY": ((0.50, 0.85), (0.60, 0.90)),
        "EH": ((0.35, 0.65), (0.45, 0.75)),
        "ER": ((0.25, 0.55), (0.35, 0.65)),
        "EY": ((0.35, 0.65), (0.65, 0.90)),
        "IH": ((0.20, 0.45), (0.60, 0.85)),
        "IY": ((0.10, 0.30), (0.75, 0.95)),
        "OW": ((0.45, 0.75), (0.35, 0.60)),
        "OY": ((0.55, 0.90), (0.55, 0.80)),
        "UH": ((0.20, 0.45), (0.35, 0.60)),
        "UW": ((0.10, 0.35), (0.45, 0.70)),
        "P": ((0.0, 0.10), (0.0, 0.08)),
        "B": ((0.0, 0.10), (0.0, 0.08)),
        "M": ((0.0, 0.08), (0.0, 0.06)),
        "F": ((0.03, 0.15), (0.10, 0.30)),
        "V": ((0.03, 0.15), (0.10, 0.30)),
        "T": ((0.08, 0.20), (0.20, 0.50)),
        "D": ((0.08, 0.20), (0.20, 0.50)),
        "N": ((0.08, 0.20), (0.18, 0.40)),
        "L": ((0.25, 0.50), (0.35, 0.60)),
        "K": ((0.12, 0.28), (0.20, 0.45)),
        "G": ((0.12, 0.28), (0.20, 0.45)),
        "S": ((0.02, 0.12), (0.25, 0.50)),
        "Z": ((0.02, 0.12), (0.25, 0.50)),
        "SH": ((0.10, 0.25), (0.30, 0.60)),
        "ZH": ((0.10, 0.25), (0.30, 0.60)),
        "CH": ((0.10, 0.25), (0.30, 0.60)),
        "JH": ((0.10, 0.25), (0.30, 0.60)),
        "HH": ((0.15, 0.40), (0.25, 0.55)),
        "R": ((0.20, 0.45), (0.35, 0.60)),
        "W": ((0.10, 0.25), (0.20, 0.40)),
        "Y": ((0.15, 0.35), (0.55, 0.80)),
        "TH": ((0.10, 0.25), (0.25, 0.50)),
        "DH": ((0.10, 0.25), (0.25, 0.50)),
        "NG": ((0.15, 0.30), (0.20, 0.40)),
    }
    table = {
        "schema": "phoneme-viseme-ranges/v1",
        "phonemes": {
            phoneme: {"openness": list(openness), "width": list(width)}
            for phoneme, (openness, width) in ranges.items()
        },
    }
    write_json(ASSET_DIR / "phoneme_viseme.json", table)


def build_demo() -> None:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    ANNOTATION_DIR.mkdir(parents=True, exist_ok=True)
    build_character_asset()
    build_viseme_table()
    write_json(
        ASSET_DIR / "emotion_labels.json",
        {
            "clips": [
                {"clip": "calm_greeting", "emotion": "neutral"},
                {"clip": "bright_focus", "emotion": "happy"},
                {"clip": "long_vowel", "emotion": "sad"},
                {"clip": "extreme_peak", "emotion": "angry"},
                {"clip": "silence", "emotion": "neutral"},
            ]
        },
    )
    (ASSET_DIR / "emotion_labels.csv").write_text(
        "clip,emotion\n"
        "calm_greeting,neutral\n"
        "bright_focus,happy\n"
        "long_vowel,sad\n"
        "extreme_peak,angry\n"
        "silence,neutral\n",
        encoding="utf-8",
    )
    make_clip(
        "calm_greeting",
        [("HH", 0.117), ("AH", 0.181), ("L", 0.143), ("OW", 0.229)],
        0.55,
        101,
    )
    make_clip(
        "bright_focus",
        [
            ("SH", 0.129),
            ("T", 0.045),
            ("R", 0.099),
            ("EY", 0.209),
            ("T", 0.052),
            ("S", 0.088),
        ],
        0.50,
        203,
    )
    make_clip(
        "long_vowel",
        [("M", 0.104), ("IY", 0.407), ("S", 0.121), ("UW", 0.363), ("N", 0.137)],
        0.48,
        307,
    )
    make_clip(
        "extreme_peak",
        [("AH", 0.169), ("B", 0.047), ("IY", 0.233), ("D", 0.061)],
        0.52,
        401,
        extreme_phone="AH",
    )
    make_clip("silence", [("SIL", 0.612)], 0.0, 503)


if __name__ == "__main__":
    build_demo()
    print(f"demo assets written to {ASSET_DIR}")
