from __future__ import annotations

import hashlib
import json
import math
import re
import wave
from pathlib import Path
from typing import Any

import numpy as np

import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.audio import analyze_frames, detect_voice_activity  # noqa: E402
from app.config import DATA_DIR, N_MELS, SAMPLES_DIR  # noqa: E402


SAMPLE_RATE = 16000


PHONE_SPECS: dict[str, dict[str, Any]] = {
    "w": {
        "category": "initial",
        "voiced": True,
        "formants": (240, 450, 720),
        "bandwidths": (80, 110, 160),
        "duration_ms": 75,
        "articulation": "双唇略收圆，软腭上升，声带振动后迅速滑向韵母；不要摩擦过重。",
    },
    "sh": {
        "category": "initial",
        "voiced": False,
        "formants": (760, 1450, 2450),
        "bandwidths": (180, 240, 320),
        "duration_ms": 115,
        "articulation": "舌尖后部接近硬腭前部，留窄缝送气；声带不振动，摩擦集中在中高频。",
    },
    "zh": {
        "category": "initial",
        "voiced": True,
        "formants": (390, 1250, 2250),
        "bandwidths": (140, 220, 300),
        "duration_ms": 95,
        "articulation": "舌尖后部抵住硬腭前部后迅速放开，气流摩擦而出；注意与 z 的成阻位置区别。",
    },
    "g": {
        "category": "initial",
        "voiced": False,
        "formants": (220, 760, 1850),
        "bandwidths": (120, 180, 300),
        "duration_ms": 65,
        "articulation": "舌根抵住软腭形成阻塞后突然放开，送气短促；保持爆破点集中。",
    },
    "r": {
        "category": "initial",
        "voiced": True,
        "formants": (430, 920, 1700),
        "bandwidths": (100, 150, 250),
        "duration_ms": 90,
        "articulation": "舌尖上卷接近硬腭，气流从窄缝通过并振动声带；避免用边音 l 替代。",
    },
    "j": {
        "category": "initial",
        "voiced": False,
        "formants": (1750, 2550, 3450),
        "bandwidths": (250, 330, 420),
        "duration_ms": 85,
        "articulation": "舌面前部接近硬腭，窄缝摩擦送气；摩擦噪声应稳定而非爆破。",
    },
    "t": {
        "category": "initial",
        "voiced": False,
        "formants": (180, 1200, 2550),
        "bandwidths": (100, 220, 360),
        "duration_ms": 60,
        "articulation": "舌尖抵住上齿龈后突然放开，短促送气；阻塞点要明确，不能拖成长擦音。",
    },
    "q": {
        "category": "initial",
        "voiced": False,
        "formants": (1600, 2500, 3400),
        "bandwidths": (240, 320, 400),
        "duration_ms": 90,
        "articulation": "舌面前部接近硬腭后送气摩擦；不要与 j 的不送气短摩擦混淆。",
    },
    "h": {
        "category": "initial",
        "voiced": False,
        "formants": (420, 920, 1500),
        "bandwidths": (160, 220, 300),
        "duration_ms": 80,
        "articulation": "舌根接近软腭，气流从窄缝通过；摩擦较弱，声带保持不振动。",
    },
    "d": {
        "category": "initial",
        "voiced": False,
        "formants": (170, 1050, 2250),
        "bandwidths": (100, 200, 330),
        "duration_ms": 65,
        "articulation": "舌尖抵住上齿龈形成阻塞后放开，送气较弱；爆破要干净。",
    },
    "n": {
        "category": "initial",
        "voiced": True,
        "formants": (280, 910, 1800),
        "bandwidths": (90, 140, 220),
        "duration_ms": 95,
        "articulation": "舌尖抵住上齿龈，软腭下降，气流主要经鼻腔；保持鼻腔共鸣。",
    },
    "m": {
        "category": "initial",
        "voiced": True,
        "formants": (200, 700, 1600),
        "bandwidths": (80, 130, 220),
        "duration_ms": 90,
        "articulation": "双唇闭合，软腭下降，声带振动并经鼻腔出声；保持唇部阻塞到音节转换。",
    },
    "l": {
        "category": "initial",
        "voiced": True,
        "formants": (340, 1180, 2250),
        "bandwidths": (90, 150, 250),
        "duration_ms": 85,
        "articulation": "舌尖抵住上齿龈，气流从舌两侧通过并振动声带；不要卷成 r。",
    },
    "b": {
        "category": "initial",
        "voiced": False,
        "formants": (160, 620, 1400),
        "bandwidths": (90, 150, 250),
        "duration_ms": 60,
        "articulation": "双唇闭合形成阻塞后迅速放开，送气弱；爆破点集中在低频。",
    },
    "p": {
        "category": "initial",
        "voiced": False,
        "formants": (150, 520, 1500),
        "bandwidths": (90, 150, 260),
        "duration_ms": 60,
        "articulation": "双唇闭合后送气爆破；送气不能过强，也不能省成 b。",
    },
    "f": {
        "category": "initial",
        "voiced": False,
        "formants": (500, 1220, 2350),
        "bandwidths": (170, 230, 330),
        "duration_ms": 90,
        "articulation": "上齿轻触下唇，气流从窄缝摩擦；声带不振动，避免用 h 替代。",
    },
    "k": {
        "category": "initial",
        "voiced": False,
        "formants": (250, 1250, 2600),
        "bandwidths": (130, 220, 360),
        "duration_ms": 65,
        "articulation": "舌根抵住软腭后送气爆破；爆破点集中在中低频并伴随清晰送气。",
    },
    "x": {
        "category": "initial",
        "voiced": False,
        "formants": (1520, 2200, 3200),
        "bandwidths": (240, 310, 390),
        "duration_ms": 95,
        "articulation": "舌面前部接近硬腭，摩擦气流从窄缝通过；摩擦应持续而非短促爆破。",
    },
    "z": {
        "category": "initial",
        "voiced": False,
        "formants": (420, 1350, 2550),
        "bandwidths": (150, 230, 330),
        "duration_ms": 85,
        "articulation": "舌尖抵住上齿背形成阻塞，随后窄缝摩擦；保持成阻位置靠前。",
    },
    "c": {
        "category": "initial",
        "voiced": False,
        "formants": (1300, 2300, 3300),
        "bandwidths": (220, 300, 380),
        "duration_ms": 90,
        "articulation": "舌尖抵住上齿背后送气摩擦；送气段要清楚。",
    },
    "s": {
        "category": "initial",
        "voiced": False,
        "formants": (1150, 2250, 3250),
        "bandwidths": (200, 280, 360),
        "duration_ms": 95,
        "articulation": "舌尖接近上齿背，气流窄缝摩擦；高频摩擦稳定，声带不振动。",
    },
    "ch": {
        "category": "initial",
        "voiced": False,
        "formants": (600, 1500, 2550),
        "bandwidths": (170, 250, 340),
        "duration_ms": 100,
        "articulation": "舌尖后部成阻后送气摩擦；成阻位置与 zh 相同，但送气更强。",
    },
    "o3": {
        "category": "final",
        "voiced": True,
        "formants": (460, 900, 1650),
        "bandwidths": (90, 130, 210),
        "duration_ms": 220,
        "tone": 3,
        "articulation": "韵腹 o 保持圆唇，音高先降后回升；韵尾收拢时不要把圆唇提前放松。",
    },
    "i4": {
        "category": "final",
        "voiced": True,
        "formants": (340, 1950, 2750),
        "bandwidths": (80, 140, 230),
        "duration_ms": 190,
        "tone": 4,
        "articulation": "舌尖抬高，舌面前部接近硬腭，嘴角展开；音高快速下降，保持口型集中。",
    },
    "ong1": {
        "category": "final",
        "voiced": True,
        "formants": (390, 820, 1750),
        "bandwidths": (90, 130, 230),
        "duration_ms": 250,
        "tone": 1,
        "articulation": "圆唇后鼻韵母，软腭下降形成鼻尾；保持高平音高和稳定圆唇。",
    },
    "uo2": {
        "category": "final",
        "voiced": True,
        "formants": (420, 820, 1550),
        "bandwidths": (90, 130, 220),
        "duration_ms": 230,
        "tone": 2,
        "articulation": "由 u 滑向 o，双唇保持圆拢，音高上升；韵腹不能塌成开口的 a。",
    },
    "en2": {
        "category": "final",
        "voiced": True,
        "formants": (350, 1220, 2200),
        "bandwidths": (90, 150, 240),
        "duration_ms": 220,
        "tone": 2,
        "articulation": "舌尖前鼻韵母，韵腹 e 后舌尖抵上齿龈收鼻尾；音高上升，鼻尾不可丢。",
    },
    "in1": {
        "category": "final",
        "voiced": True,
        "formants": (330, 1830, 2700),
        "bandwidths": (80, 140, 230),
        "duration_ms": 220,
        "tone": 1,
        "articulation": "前高元音接前鼻尾，舌面抬高、舌尖收鼻尾；保持高平音高。",
    },
    "ian1": {
        "category": "final",
        "voiced": True,
        "formants": (430, 1510, 2500),
        "bandwidths": (90, 150, 250),
        "duration_ms": 260,
        "tone": 1,
        "articulation": "由 i 介音滑向 a 韵腹再收前鼻尾，口型由展到开；保持高平音高和鼻尾。",
    },
    "en3": {
        "category": "final",
        "voiced": True,
        "formants": (350, 1220, 2200),
        "bandwidths": (90, 150, 240),
        "duration_ms": 230,
        "tone": 3,
        "articulation": "前鼻韵母，音高先降后升，转折要清楚；舌尖收鼻尾时保持气流。",
    },
    "ao3": {
        "category": "final",
        "voiced": True,
        "formants": (560, 1120, 1700),
        "bandwidths": (100, 150, 240),
        "duration_ms": 230,
        "tone": 3,
        "articulation": "由 a 滑向 o，开口度逐渐收小，音高先降后升；韵腹要饱满。",
    },
    "ei2": {
        "category": "final",
        "voiced": True,
        "formants": (410, 1520, 2400),
        "bandwidths": (90, 150, 250),
        "duration_ms": 205,
        "tone": 2,
        "articulation": "由 e 滑向 i，前高元音收尾，音高上升；保持舌位前移。",
    },
    "ui2": {
        "category": "final",
        "voiced": True,
        "formants": (370, 790, 1420),
        "bandwidths": (85, 140, 230),
        "duration_ms": 205,
        "tone": 2,
        "articulation": "由 u 滑向 i，圆唇逐渐展开，音高上升；这是谁的另一条口语变体。",
    },
    "ai4": {
        "category": "final",
        "voiced": True,
        "formants": (610, 1380, 2350),
        "bandwidths": (100, 160, 260),
        "duration_ms": 220,
        "tone": 4,
        "articulation": "由 a 滑向 i，开口度逐渐减小，音高快速下降；韵腹不能省。",
    },
    "ou3": {
        "category": "final",
        "voiced": True,
        "formants": (510, 900, 1600),
        "bandwidths": (95, 140, 230),
        "duration_ms": 215,
        "tone": 3,
        "articulation": "由 o 滑向 u，双唇逐渐收圆，音高先降后升；保持圆唇连续。",
    },
    "e5": {
        "category": "final",
        "voiced": True,
        "formants": (500, 1080, 1950),
        "bandwidths": (95, 150, 240),
        "duration_ms": 165,
        "tone": 5,
        "articulation": "轻声韵母，口型放松但舌位仍需明确，音高轻短平稳；不要吞掉整个音节。",
    },
    "i5": {
        "category": "final",
        "voiced": True,
        "formants": (340, 1950, 2750),
        "bandwidths": (80, 140, 230),
        "duration_ms": 165,
        "tone": 5,
        "articulation": "轻声 i 韵母，舌面前部抬高但肌肉放松，音高轻短；口型不要过度扁平。",
    },
    "ue4": {
        "category": "final",
        "voiced": True,
        "formants": (390, 880, 1650),
        "bandwidths": (90, 140, 230),
        "duration_ms": 190,
        "tone": 4,
        "articulation": "圆唇后高元音接 t 的另一种标准读音，口型由圆到更圆；音高快速下降。",
    },
    "ie3": {
        "category": "final",
        "voiced": True,
        "formants": (470, 1450, 2450),
        "bandwidths": (95, 150, 250),
        "duration_ms": 205,
        "tone": 3,
        "articulation": "由 i 介音滑向 e 韵腹，口型逐渐打开，音高先降后升；保持前舌位。",
    },
    "a": {
        "category": "final",
        "voiced": True,
        "formants": (700, 1280, 1950),
        "bandwidths": (110, 170, 280),
        "duration_ms": 180,
        "tone": 5,
        "articulation": "开口最大的单韵母，舌位低、口型自然展开；用于中性语气时保持稳定。",
    },
    "a1": {
        "category": "final",
        "voiced": True,
        "formants": (700, 1280, 1950),
        "bandwidths": (110, 170, 280),
        "duration_ms": 190,
        "tone": 1,
        "articulation": "开口最大的单韵母，舌位低、口型自然展开；保持高平音高。",
    },
}


WORD_ENTRIES: dict[str, list[list[str]]] = {
    "我": [["w", "o3"]],
    "是": [["sh", "i4"]],
    "中": [["zh", "ong1"]],
    "国": [["g", "uo2"]],
    "今": [["j", "in1"]],
    "天": [["t", "ian1"]],
    "气": [["q", "i4"]],
    "很": [["h", "en3"]],
    "好": [["h", "ao3"]],
    "谁": [["sh", "ei2"], ["sh", "ui2"]],
    "在": [["z", "ai4"]],
    "门": [["m", "en2"]],
    "口": [["k", "ou3"]],
    "人": [["r", "en2"]],
    "的": [["d", "e5"], ["d", "i5"]],
    "了": [["l", "e5"]],
    "血": [["x", "ue4"], ["x", "ie3"]],
    "啊": [["a"]],
    "他": [["t", "a1"]],
    "哪里": [["n", "a"], ["l", "i5"]],
}


TARGET_TEXT = "我是中国人。今天天气很好。谁在门口？"


def _phone_seed(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:4], "big")


def _tone_profile(tone: int | None, duration_seconds: float) -> np.ndarray:
    if tone is None:
        tone = 5
    t = np.linspace(0.0, 1.0, max(2, int(duration_seconds * SAMPLE_RATE)))
    if tone == 1:
        multiplier = np.full_like(t, 1.20)
    elif tone == 2:
        multiplier = 0.92 + 0.34 * t
    elif tone == 3:
        multiplier = 1.04 - 0.34 * np.exp(-((t - 0.55) / 0.30) ** 2) + 0.03 * t
    elif tone == 4:
        multiplier = 1.34 - 0.42 * t
    else:
        multiplier = np.full_like(t, 1.01)
    return 185.0 * multiplier


def _resonance_envelope(frequencies: np.ndarray, spec: dict[str, Any]) -> np.ndarray:
    envelope = np.full_like(frequencies, 0.04, dtype=np.float64)
    for formant, bandwidth in zip(spec["formants"], spec["bandwidths"]):
        envelope += 1.0 / (1.0 + ((frequencies - formant) / bandwidth) ** 2)
    return envelope


def synthesize_phone(
    name: str,
    *,
    duration_scale: float = 1.0,
) -> np.ndarray:
    spec = PHONE_SPECS[name]
    duration = spec["duration_ms"] * duration_scale / 1000.0
    count = max(2, int(round(duration * SAMPLE_RATE)))
    rng = np.random.default_rng(_phone_seed(name))
    t = np.arange(count, dtype=np.float64) / SAMPLE_RATE

    if spec["voiced"]:
        f0 = _tone_profile(spec.get("tone"), duration)
        phase = np.cumsum(2.0 * np.pi * f0 / SAMPLE_RATE)
        signal = np.zeros(count, dtype=np.float64)
        max_harmonic = min(90, int((SAMPLE_RATE / 2 - 200) / max(float(np.min(f0)), 1.0)))
        for harmonic in range(1, max_harmonic + 1):
            frequencies = harmonic * f0
            envelope = _resonance_envelope(frequencies, spec)
            amplitude = envelope / (harmonic ** 1.07)
            signal += amplitude * np.sin(harmonic * phase)
        signal += 0.008 * rng.standard_normal(count)
    else:
        noise = rng.standard_normal(count)
        spectrum = np.fft.rfft(noise)
        frequencies = np.fft.rfftfreq(count, d=1.0 / SAMPLE_RATE)
        spectrum *= _resonance_envelope(frequencies, spec)
        signal = np.fft.irfft(spectrum, n=count)
        signal += 0.02 * rng.standard_normal(count)

    fade_count = min(count // 2, int(0.004 * SAMPLE_RATE))
    if fade_count > 1:
        fade = np.linspace(0.0, 1.0, fade_count)
        signal[:fade_count] *= fade
        signal[-fade_count:] *= fade[::-1]
    rms = float(np.sqrt(np.mean(signal**2)))
    if rms > 1e-12:
        target_rms = 0.28 if spec["category"] == "initial" else 0.42
        signal *= target_rms / rms
    return signal


def _silence(milliseconds: float) -> np.ndarray:
    return np.zeros(max(1, int(milliseconds * SAMPLE_RATE / 1000.0)), dtype=np.float64)


def synth_utterance(
    words: list[tuple[str, list[str]]],
    *,
    duration_scale: dict[tuple[str, str], float] | None = None,
    sentence_pauses: bool = True,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    duration_scale = duration_scale or {}
    pieces: list[np.ndarray] = [_silence(450)]
    cursor_ms = 450.0
    phone_annotations: list[dict[str, Any]] = []
    punctuation_breaks = {4, 10}
    sentence_index = 0
    for word_index, (word, phones) in enumerate(words):
        word_start_ms = cursor_ms
        for phoneme in phones:
            scale = duration_scale.get((word, phoneme), 1.0)
            position = len(phone_annotations)
            clip = synthesize_phone(phoneme, duration_scale=scale)
            start_ms = cursor_ms
            pieces.append(clip)
            cursor_ms += len(clip) / SAMPLE_RATE * 1000.0
            phone_annotations.append(
                {
                    "actual_index": position,
                    "word_index": word_index,
                    "word": word,
                    "phoneme": phoneme,
                    "start_sample": int(round(start_ms * SAMPLE_RATE / 1000.0)),
                    "end_sample": int(round(cursor_ms * SAMPLE_RATE / 1000.0)),
                    "start_ms": round(start_ms, 3),
                    "end_ms": round(cursor_ms, 3),
                    "duration_ms": round(cursor_ms - start_ms, 3),
                    "duration_scale": scale,
                }
            )
        pieces.append(_silence(28))
        cursor_ms += 28.0
        if word_index + 1 in punctuation_breaks:
            pause = 170.0 if sentence_pauses else 60.0
            pieces.append(_silence(pause))
            cursor_ms += pause
            sentence_index += 1
            phone_annotations.append(
                {
                    "kind": "sentence_boundary",
                    "sentence_index": sentence_index - 1,
                    "word": word,
                    "word_end_ms": round(cursor_ms, 3),
                }
            )
    pieces.append(_silence(550))
    audio = np.concatenate(pieces)
    return audio, phone_annotations


def add_background(audio: np.ndarray, *, noise_dbfs: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    amplitude = 10.0 ** (noise_dbfs / 20.0)
    noise = amplitude * rng.standard_normal(len(audio))
    mixed = audio + noise
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.92:
        mixed *= 0.92 / peak
    return mixed


def write_wav(path: Path, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).round().astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())


def build_phone_references() -> dict[str, Any]:
    references: dict[str, Any] = {}
    calibration_samples: list[np.ndarray] = []
    for name in sorted(PHONE_SPECS):
        spec = PHONE_SPECS[name]
        clip = synthesize_phone(name)
        calibration_samples.extend([_silence(80), clip, _silence(80)])
        analysis = analyze_frames(clip, SAMPLE_RATE)
        vector = np.mean(analysis.normalized_mel, axis=0)
        norm = float(np.linalg.norm(vector))
        vector = vector / max(norm, 1e-12)

        voiced_mask = np.isfinite(analysis.f0_hz) & (
            analysis.f0_confidence >= 0.2
        )
        if spec["voiced"] and np.any(voiced_mask):
            frequencies = analysis.f0_hz[voiced_mask]
            median = float(np.median(frequencies))
            times = (
                analysis.frame_center_samples[voiced_mask] / SAMPLE_RATE
            )
            semitones = 12.0 * np.log2(
                frequencies / max(median, 1e-12)
            )
            if len(times) >= 2 and np.ptp(times) > 1e-9:
                centered = times - times.mean()
                slope = float(
                    np.sum(centered * (semitones - semitones.mean()))
                    / max(float(np.sum(centered**2)), 1e-12)
                )
            else:
                slope = 0.0
            f0_hz: float | None = round(median, 4)
            f0_slope = round(slope, 4)
        else:
            f0_hz = None
            f0_slope = 0.0

        references[name] = {
            "category": spec["category"],
            "base": re.sub(r"\d$", "", name),
            "tone": spec.get("tone"),
            "reference": [round(float(value), 9) for value in vector],
            "expected_duration_ms": float(spec["duration_ms"]),
            "f0_hz": f0_hz,
            "f0_slope_semitone_per_sec": f0_slope,
            "articulation": spec["articulation"],
        }
    calibration = np.concatenate(calibration_samples)
    write_wav(
        SAMPLES_DIR / "reference_calibration.wav",
        add_background(calibration, noise_dbfs=-58.0, seed=101),
    )
    return references


def write_lexicon() -> None:
    references = build_phone_references()
    entries = {}
    for word, variants in WORD_ENTRIES.items():
        entries[word] = [
            {
                "id": f"{word}:v{index + 1}",
                "phonemes": phones,
            }
            for index, phones in enumerate(variants)
        ]
    payload = {
        "version": "zh-readaloud-fixture-1.0",
        "description": (
            "Fixed Mandarin pronunciation lexicon. Reference vectors are 24-band "
            "mean-centered normalized log-mel envelope means measured from "
            "samples/reference_calibration.wav."
        ),
        "reference_vector": {
            "dimension": N_MELS,
            "normalization": "per-frame log-mel mean subtraction, then L2 normalization",
            "distance": "cosine distance",
        },
        "phonemes": references,
        "entries": entries,
    }
    (DATA_DIR / "lexicon.json").parent.mkdir(parents=True, exist_ok=True)
    with (DATA_DIR / "lexicon.json").open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_samples() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    clean_words = [
        ("我", ["w", "o3"]),
        ("是", ["sh", "i4"]),
        ("中", ["zh", "ong1"]),
        ("国", ["g", "uo2"]),
        ("人", ["r", "en2"]),
        ("今", ["j", "in1"]),
        ("天", ["t", "ian1"]),
        ("天", ["t", "ian1"]),
        ("气", ["q", "i4"]),
        ("很", ["h", "en3"]),
        ("好", ["h", "ao3"]),
        ("谁", ["sh", "ei2"]),
        ("在", ["z", "ai4"]),
        ("门", ["m", "en2"]),
        ("口", ["k", "ou3"]),
    ]
    flawed_words = [
        ("我", ["w", "o3"]),
        ("是", []),
        ("中", ["zh", "ong1"]),
        ("国", ["g", "a"]),
        ("人", ["r", "en2"]),
        ("今", ["j", "in1"]),
        ("天", ["t", "ian1", "l", "e5"]),
        ("天", ["t", "ian1"]),
        ("气", ["q", "i4"]),
        ("很", ["h", "en3"]),
        ("好", ["h", "ao3"]),
        ("谁", ["sh", "ei2"]),
        ("在", ["z", "ai4"]),
        ("门", ["m", "en2"]),
        ("口", ["k", "ou3"]),
    ]
    sentence_omission_words = [
        ("我", ["w", "o3"]),
        ("是", ["sh", "i4"]),
        ("中", ["zh", "ong1"]),
        ("国", ["g", "uo2"]),
        ("人", ["r", "en2"]),
        ("今", []),
        ("天", []),
        ("天", []),
        ("气", []),
        ("很", []),
        ("好", []),
        ("谁", ["sh", "ei2"]),
        ("在", ["z", "ai4"]),
        ("门", ["m", "en2"]),
        ("口", ["k", "ou3"]),
    ]

    clean_audio, clean_truth = synth_utterance(clean_words)
    clean_audio = add_background(clean_audio, noise_dbfs=-56.0, seed=201)
    write_wav(SAMPLES_DIR / "learner_clean.wav", clean_audio)

    flawed_scale = {("好", "ao3"): 1.65}
    flawed_audio, flawed_truth = synth_utterance(
        flawed_words, duration_scale=flawed_scale
    )
    flawed_audio = add_background(flawed_audio, noise_dbfs=-54.0, seed=202)
    write_wav(SAMPLES_DIR / "learner_errors.wav", flawed_audio)

    omission_audio, omission_truth = synth_utterance(sentence_omission_words)
    omission_audio = add_background(omission_audio, noise_dbfs=-56.0, seed=203)
    write_wav(SAMPLES_DIR / "learner_sentence_omission.wav", omission_audio)

    single_words = [("好", ["h", "ao3"])]
    single_audio, single_truth = synth_utterance(single_words)
    single_audio = add_background(single_audio, noise_dbfs=-56.0, seed=204)
    write_wav(SAMPLES_DIR / "single_syllable.wav", single_audio)

    write_wav(SAMPLES_DIR / "silence.wav", np.zeros(SAMPLE_RATE, dtype=np.float64))

    rng = np.random.default_rng(205)
    stationary_noise = 0.08 * rng.standard_normal(SAMPLE_RATE * 2)
    write_wav(SAMPLES_DIR / "stationary_noise.wav", stationary_noise)

    unsupported_audio, _ = synth_utterance(clean_words)
    write_wav(
        SAMPLES_DIR / "unsupported_44100.wav",
        add_background(unsupported_audio, noise_dbfs=-56.0, seed=206),
        sample_rate=44100,
    )

    invalid = DATA_DIR / "invalid_audio.wav"
    invalid.write_bytes(b"NOT-A-WAV" + b"\x00" * 32)

    clean_annotation = {
        "sample": "learner_clean.wav",
        "target_text": TARGET_TEXT,
        "annotation_source": "manual fixture annotation derived from the fixed synthetic script",
        "expected_vad_classification": "speech",
        "expected_errors": [],
        "actual_phone_timeline": clean_truth,
        "notes": "No deliberate pronunciation error; all target words are present.",
    }
    flawed_annotation = {
        "sample": "learner_errors.wav",
        "target_text": TARGET_TEXT,
        "annotation_source": "manual fixture annotation",
        "expected_vad_classification": "speech",
        "expected_errors": [
            {
                "type": "omission",
                "word": "是",
                "target_phonemes": ["sh", "i4"],
                "reason": "the entire word 是 is not present in the learner audio",
            },
            {
                "type": "substitution",
                "word": "国",
                "target_phoneme": "uo2",
                "observed_phoneme": "a",
                "reason": "the rounded uo final is realized as an open a vowel",
            },
            {
                "type": "insertion",
                "word": "天",
                "inserted_phonemes": ["l", "e5"],
                "reason": "an extra 了-like syllable follows 天 before 气",
            },
        ],
        "expected_stretched_phoneme": {
            "word": "好",
            "phoneme": "ao3",
            "duration_scale": 1.65,
        },
        "actual_phone_timeline": flawed_truth,
        "notes": (
            "人工标注以目标文本为准：是整词遗漏；国把 uo2 读成 a；天与气之间多读 d/l+e5 类音节；"
            "好的 ao3 被明显拉长。"
        ),
    }
    omission_annotation = {
        "sample": "learner_sentence_omission.wav",
        "target_text": TARGET_TEXT,
        "annotation_source": "manual fixture annotation",
        "expected_vad_classification": "speech",
        "expected_errors": [
            {
                "type": "omission",
                "word": "今天天气很好",
                "target_phonemes": [
                    "j",
                    "in1",
                    "t",
                    "ian1",
                    "t",
                    "ian1",
                    "q",
                    "i4",
                    "h",
                    "en3",
                    "h",
                    "ao3",
                ],
                "reason": "the complete second sentence was skipped",
            }
        ],
        "actual_phone_timeline": omission_truth,
        "notes": "整句漏读，用于验证缺失音素而不是静默跳过。",
    }
    single_annotation = {
        "sample": "single_syllable.wav",
        "target_text": "好",
        "annotation_source": "manual fixture annotation",
        "expected_vad_classification": "single_syllable",
        "expected_errors": [],
        "actual_phone_timeline": single_truth,
        "notes": "仅包含一个音节，VAD 必须与静音和纯噪声区分。",
    }
    annotations = {
        "learner_clean.json": clean_annotation,
        "learner_errors.json": flawed_annotation,
        "learner_sentence_omission.json": omission_annotation,
        "single_syllable.json": single_annotation,
    }
    annotation_dir = DATA_DIR / "annotations"
    annotation_dir.mkdir(parents=True, exist_ok=True)
    for filename, payload in annotations.items():
        with (annotation_dir / filename).open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


def write_assignments() -> None:
    assignment_dir = DATA_DIR / "assignments"
    assignment_dir.mkdir(parents=True, exist_ok=True)
    assignments = {
        "lesson_001": {
            "assignment_id": "lesson_001",
            "title": "普通话短句朗读诊断",
            "target_text": TARGET_TEXT,
            "audio_sample": "samples/learner_errors.wav",
            "annotation_path": "data/annotations/learner_errors.json",
            "clean_sample": "samples/learner_clean.wav",
        },
        "lesson_002": {
            "assignment_id": "lesson_002",
            "title": "单音节短读",
            "target_text": "好",
            "audio_sample": "samples/single_syllable.wav",
            "annotation_path": "data/annotations/single_syllable.json",
        },
    }
    for assignment_id, payload in assignments.items():
        with (assignment_dir / f"{assignment_id}.json").open(
            "w", encoding="utf-8"
        ) as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    write_lexicon()
    build_samples()
    write_assignments()


if __name__ == "__main__":
    main()

