"""题目自带数据的本地生成器（固定种子，无需外部素材或联网）。

产出：
- ``room.json``：整数厘米矩形厅堂、六面材质编号、六倍频程吸声系数表、
  听音点与六个仪式声源坐标、渲染参数与固定种子；
- ``events.json``：仪式事件时刻表（事件 -> 声源/干声/时刻）；
- ``tracks/*.wav``：大鼓、大锣、钹、唢呐、领诵、众诵六条单声道干声。

所有音频由 NumPy 合成，RNG 种子由房间种子派生，重复生成逐样本一致。
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from . import EVENTS_SCHEMA, ROOM_SCHEMA, __version__
from .schema import canonical_json, sha256_text


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

SR = 48000
SEED = 20261205


def _rng(seed: int, tag: str) -> np.random.Generator:
    import zlib

    return np.random.default_rng((seed ^ (zlib.crc32(tag.encode()) & 0xFFFFFFFF)) & 0x7FFFFFFF)


def _write_wav(path: Path, audio: np.ndarray, sr: int = SR) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    audio = np.asarray(audio, dtype=np.float64)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 0.95:
        audio = audio * (0.95 / peak)
    sf.write(str(path), audio.astype(np.float32), sr, subtype="FLOAT")


def _place(buf: np.ndarray, hit: np.ndarray, t0_s: float, gain: float = 1.0) -> None:
    start = int(round(t0_s * SR))
    end = min(buf.size, start + hit.size)
    if end <= start:
        return
    buf[start:end] += hit[: end - start] * gain


def _dagu(rng: np.random.Generator, duration_s: float) -> np.ndarray:
    buf = np.zeros(int(duration_s * SR), dtype=np.float64)
    hit_times = [0.8, 3.0, 5.2, 7.4, 9.6, 11.8, 14.0, 16.2]
    for i, t0 in enumerate(hit_times):
        n = int(0.9 * SR)
        t = np.arange(n) / SR
        f_inst = 42.0 + 92.0 * np.exp(-t / 0.075)
        phase = 2.0 * np.pi * np.cumsum(f_inst) / SR
        body = np.sin(phase) * np.exp(-t / 0.26)
        attack = rng.standard_normal(n) * np.exp(-t / 0.012) * 0.55
        hit = body * 0.95 + attack
        hit /= max(1e-9, np.max(np.abs(hit)))
        _place(buf, hit, t0, gain=0.85 + 0.1 * rng.random())
    return buf


def _gong(rng: np.random.Generator, duration_s: float) -> np.ndarray:
    buf = np.zeros(int(duration_s * SR), dtype=np.float64)
    ratios = (1.0, 1.19, 1.41, 1.72, 2.13, 2.71, 3.36, 4.07)
    amps = (1.0, 0.72, 0.52, 0.40, 0.30, 0.22, 0.15, 0.10)
    for strike, t0 in enumerate((1.2, 8.5, 15.5)):
        n = int(4.2 * SR)
        t = np.arange(n) / SR
        hit = np.zeros(n)
        base = 196.0 * (1.0 + 0.02 * (strike - 1))
        for ratio, amp in zip(ratios, amps):
            tau = 1.7 / math.sqrt(ratio)
            hit += amp * np.sin(2 * np.pi * base * ratio * t + rng.random() * 6.28) * np.exp(-t / tau)
        shimmer = rng.standard_normal(n) * np.exp(-t / 0.9) * 0.12
        strike_noise = rng.standard_normal(int(0.05 * SR)) * np.exp(
            -np.arange(int(0.05 * SR)) / SR / 0.008
        ) * 0.5
        hit[: strike_noise.size] += strike_noise
        hit += shimmer
        hit /= max(1e-9, np.max(np.abs(hit)))
        _place(buf, hit, t0, gain=0.9)
    return buf


def _bo(rng: np.random.Generator, duration_s: float) -> np.ndarray:
    buf = np.zeros(int(duration_s * SR), dtype=np.float64)
    for i, t0 in enumerate([0.4, 2.8, 5.2, 7.6, 10.0, 12.4, 14.8]):
        n = int(1.3 * SR)
        t = np.arange(n) / SR
        noise = rng.standard_normal(n)
        # 简单高通：减去短窗滑动平均的低频成分。
        kernel = np.ones(24) / 24.0
        low = np.convolve(noise, kernel, mode="same")
        high = noise - low
        hit = high * np.exp(-t / 0.22) * 0.8
        for freq, amp, tau in ((3120, 0.5, 0.5), (4250, 0.4, 0.42), (5380, 0.3, 0.34), (6720, 0.22, 0.26)):
            hit += amp * np.sin(2 * np.pi * freq * t + rng.random() * 6.28) * np.exp(-t / tau)
        hit /= max(1e-9, np.max(np.abs(hit)))
        _place(buf, hit, t0, gain=0.7 + 0.15 * rng.random())
    return buf


def _harmonic_voice(
    t: np.ndarray,
    f0: float,
    *,
    harmonics: int = 8,
    vibrato_hz: float = 5.2,
    vibrato_depth: float = 0.006,
    formant: tuple[float, ...] = (1.0, 0.55, 0.32, 0.18),
) -> np.ndarray:
    vib = 1.0 + vibrato_depth * np.sin(2 * np.pi * vibrato_hz * np.maximum(t - 0.12, 0.0))
    phase = 2 * np.pi * f0 * np.cumsum(vib) / SR
    sig = np.zeros_like(t)
    for h in range(1, harmonics + 1):
        weight = (1.0 / h ** 0.85)
        if h <= len(formant):
            weight *= formant[h - 1] / formant[0]
        sig += weight * np.sin(h * phase)
    return sig / max(1e-9, np.max(np.abs(sig)))


def _suona(rng: np.random.Generator, duration_s: float) -> np.ndarray:
    buf = np.zeros(int(duration_s * SR), dtype=np.float64)
    # 五声音阶旋律（Hz），每音约 0.9s，含休止。
    melody = [
        (440.0, 0.0, 0.9), (523.25, 1.0, 0.9), (587.33, 2.0, 0.9),
        (659.25, 3.0, 1.1), (587.33, 4.3, 0.8), (523.25, 5.2, 0.9),
        (440.0, 6.2, 1.0), (523.25, 7.4, 0.8), (659.25, 8.4, 1.0),
        (783.99, 9.6, 1.2), (659.25, 11.0, 0.9), (587.33, 12.0, 0.9),
        (523.25, 13.0, 1.0), (440.0, 14.2, 1.4),
    ]
    for f0, t0, dur in melody:
        n = int(dur * SR)
        t = np.arange(n) / SR
        tone = _harmonic_voice(t, f0, harmonics=10, vibrato_hz=5.8, vibrato_depth=0.009,
                               formant=(1.0, 0.8, 0.6, 0.45, 0.3))
        attack = np.minimum(1.0, t / 0.03)
        release = np.minimum(1.0, (dur - t) / 0.12)
        env = np.clip(np.minimum(attack, release), 0, 1)
        breath = rng.standard_normal(n) * 0.03 * env
        hit = tone * env * 0.9 + breath
        _place(buf, hit, t0, gain=0.8)
    return buf


def _chant_lead(rng: np.random.Generator, duration_s: float) -> np.ndarray:
    buf = np.zeros(int(duration_s * SR), dtype=np.float64)
    syllables = [
        (110.0, 0.6, 1.6), (123.47, 2.6, 1.4), (130.81, 4.4, 1.8),
        (123.47, 6.6, 1.3), (110.0, 8.3, 1.7), (130.81, 10.4, 1.5),
        (146.83, 12.3, 1.9), (130.81, 14.6, 1.6),
    ]
    for f0, t0, dur in syllables:
        n = int(dur * SR)
        t = np.arange(n) / SR
        tone = _harmonic_voice(t, f0, harmonics=9, vibrato_hz=4.6, vibrato_depth=0.005,
                               formant=(1.0, 0.9, 0.7, 0.5, 0.35))
        env = np.ones(n)
        a = int(0.09 * SR)
        r = int(0.18 * SR)
        env[:a] = np.linspace(0, 1, a)
        env[-r:] = np.linspace(1, 0, r)
        # 诵唱的音节幅度起伏
        env *= 0.85 + 0.15 * np.sin(2 * np.pi * 2.2 * t + rng.random())
        _place(buf, tone * env, t0, gain=0.85)
    return buf


def _chant_choir(rng: np.random.Generator, duration_s: float) -> np.ndarray:
    buf = np.zeros(int(duration_s * SR), dtype=np.float64)
    voices = [98.0, 110.0, 130.81, 146.83, 164.81]
    phrases = [(0.6, 6.8), (8.2, 6.6), (15.2, 6.2)]
    for vi, f0 in enumerate(voices):
        voice_buf = np.zeros_like(buf)
        for p0, pdur in phrases:
            n = int(pdur * SR)
            t = np.arange(n) / SR
            detune = 1.0 + (rng.random() - 0.5) * 0.006
            tone = _harmonic_voice(t, f0 * detune, harmonics=7, vibrato_hz=4.2 + vi * 0.3,
                                   vibrato_depth=0.004,
                                   formant=(1.0, 0.7, 0.55, 0.4))
            env = np.ones(n)
            a, r = int(0.5 * SR), int(0.6 * SR)
            env[:a] = np.linspace(0, 1, a)
            env[-r:] = np.linspace(1, 0, r)
            env *= 0.9 + 0.1 * np.sin(2 * np.pi * 0.7 * t + vi)
            _place(voice_buf, tone * env * 0.22, p0)
        buf += voice_buf
    buf /= max(1e-9, np.max(np.abs(buf)))
    return buf * 0.9


def build_room_doc() -> dict[str, Any]:
    return {
        "schema": ROOM_SCHEMA,
        "generator": f"{__version__} ritual_binaural.generator",
        "name": "某宗族祠堂正殿（固定种子题面）",
        "seed": SEED,
        "sample_rate": SR,
        "speed_of_sound_m_s": 343.0,
        "coordinate_convention": (
            "整数厘米；x=面宽(0..Lx)，y=进深(0 入口墙..Ly 神龛墙)，z=高度(0 地面..Lz 天花)；"
            "听音点 facing_deg=0 朝向 +y，正值向 +x（听者右侧）"
        ),
        "dimensions_cm": {"x": 1600, "y": 1100, "z": 650},
        "surfaces": {
            "x_minus": {"name": "左山墙（青砖抹灰）", "material_id": "mat_brick_lime"},
            "x_plus": {"name": "右山墙（旧青砖深灰抹面）", "material_id": "mat_brick_dark"},
            "y_minus": {"name": "入口后墙（木隔断）", "material_id": "mat_wood_panel"},
            "y_plus": {"name": "神龛前墙（雕花木）", "material_id": "mat_wood_carved"},
            "z_minus": {"name": "青石板地面", "material_id": "mat_stone_floor"},
            "z_plus": {"name": "木构天花", "material_id": "mat_wood_ceiling"},
        },
        "materials": {
            "mat_brick_lime": {
                "name": "青砖+石灰抹灰墙", "version": "mat-brick-v1",
                "absorption": {"125": 0.02, "250": 0.03, "500": 0.04, "1000": 0.05,
                               "2000": 0.06, "4000": 0.07},
            },
            "mat_brick_dark": {
                "name": "右山墙旧青砖深灰抹面", "version": "mat-brick-dark-v1",
                "absorption": {"125": 0.02, "250": 0.03, "500": 0.05, "1000": 0.06,
                               "2000": 0.07, "4000": 0.08},
            },
            "mat_wood_panel": {
                "name": "松木隔断木板墙", "version": "mat-woodpanel-v1",
                "absorption": {"125": 0.08, "250": 0.12, "500": 0.18, "1000": 0.22,
                               "2000": 0.25, "4000": 0.22},
            },
            "mat_wood_carved": {
                "name": "雕花硬木神龛墙", "version": "mat-carved-v1",
                "absorption": {"125": 0.10, "250": 0.15, "500": 0.20, "1000": 0.28,
                               "2000": 0.30, "4000": 0.25},
            },
            "mat_stone_floor": {
                "name": "青石板铺地", "version": "mat-stone-v1",
                "absorption": {"125": 0.01, "250": 0.02, "500": 0.02, "1000": 0.03,
                               "2000": 0.04, "4000": 0.05},
            },
            "mat_wood_ceiling": {
                "name": "木梁木板天花", "version": "mat-ceiling-v1",
                "absorption": {"125": 0.05, "250": 0.08, "500": 0.12, "1000": 0.16,
                               "2000": 0.18, "4000": 0.16},
            },
        },
        "listener": {
            "id": "L_archivist",
            "name": "研究员听音位（厅堂中前部正中）",
            "position_cm": [800, 300, 130],
            "facing_deg": 0.0,
            "head_radius_cm": 9.0,
        },
        "sources": [
            {"id": "src_bo", "name": "铜钹（左前）", "track": "bo.wav",
             "position_cm": [560, 980, 110], "gain": 0.9},
            {"id": "src_dagu", "name": "大堂鼓（正中仪式位）", "track": "dagu.wav",
             "position_cm": [800, 950, 95], "gain": 1.0},
            {"id": "src_chant_choir", "name": "众诵班（左后排列）", "track": "chant_choir.wav",
             "position_cm": [640, 1000, 120], "gain": 0.85},
            {"id": "src_chant_lead", "name": "领诵者（神龛正中）", "track": "chant_lead.wav",
             "position_cm": [800, 1030, 150], "gain": 0.95},
            {"id": "src_gong", "name": "大锣（左前架）", "track": "gong.wav",
             "position_cm": [380, 900, 130], "gain": 1.0},
            {"id": "src_suona", "name": "唢呐手（右前）", "track": "suona.wav",
             "position_cm": [1230, 930, 160], "gain": 0.9},
        ],
        "render": {
            "early_window_ms": 80.0,
            "tail_decay_db": 60.0,
            "tail_min_seconds": 0.6,
            "tail_max_seconds": 8.0,
            "tail_onset_rms": 0.03,
            "head_radius_cm": 9.0,
            "ild_max_db": 10.0,
            "reflection_gain_mode": "one_minus_alpha",
            "dry_wet": 0.5,
            "early_gain": 0.7,
            "tail_gain": 0.35,
            "pre_delay_ms": 12.0,
            "master_ceiling": 0.97,
            "segment_count": 20,
            "conv_block_new": 2048,
        },
    }


def build_events_doc() -> dict[str, Any]:
    return {
        "schema": EVENTS_SCHEMA,
        "generator": f"{__version__} ritual_binaural.generator",
        "seed": SEED,
        "sample_rate": SR,
        "duration_s": 42.0,
        "description": "祠堂仪式事件时刻表：时刻为双耳存档时间轴上的干声进入时刻（秒）。",
        "events": [
            {"event_id": "ev_bo_opening", "source_id": "src_bo", "track": "bo.wav",
             "start_s": 0.3, "gain": 1.0, "label": "开场三击钹"},
            {"event_id": "ev_dagu_start", "source_id": "src_dagu", "track": "dagu.wav",
             "start_s": 1.0, "gain": 1.0, "label": "大鼓启仪"},
            {"event_id": "ev_choir_enter", "source_id": "src_chant_choir", "track": "chant_choir.wav",
             "start_s": 2.2, "gain": 1.0, "label": "众诵起腔"},
            {"event_id": "ev_lead_chant", "source_id": "src_chant_lead", "track": "chant_lead.wav",
             "start_s": 5.0, "gain": 1.0, "label": "领诵宣文"},
            {"event_id": "ev_gong_call", "source_id": "src_gong", "track": "gong.wav",
             "start_s": 6.5, "gain": 1.0, "label": "大锣召集"},
            {"event_id": "ev_suona_melody", "source_id": "src_suona", "track": "suona.wav",
             "start_s": 9.0, "gain": 1.0, "label": "唢呐奏曲"},
            {"event_id": "ev_gong_final", "source_id": "src_gong", "track": "gong.wav",
             "start_s": 22.0, "gain": 0.75, "label": "尾声收锣"},
        ],
    }


TRACK_DURATIONS_S = {
    "bo.wav": 16.0,
    "dagu.wav": 18.0,
    "chant_choir.wav": 22.0,
    "chant_lead.wav": 18.0,
    "gong.wav": 20.0,
    "suona.wav": 18.0,
}


def generate_dataset(out_dir: str | Path, seed: int = SEED) -> dict[str, Any]:
    out = Path(out_dir)
    tracks_dir = out / "tracks"
    tracks_dir.mkdir(parents=True, exist_ok=True)
    room = build_room_doc()
    room["seed"] = seed
    events = build_events_doc()
    events["seed"] = seed

    synthesized = {
        "bo.wav": _bo(_rng(seed, "bo"), TRACK_DURATIONS_S["bo.wav"]),
        "dagu.wav": _dagu(_rng(seed, "dagu"), TRACK_DURATIONS_S["dagu.wav"]),
        "chant_choir.wav": _chant_choir(_rng(seed, "choir"), TRACK_DURATIONS_S["chant_choir.wav"]),
        "chant_lead.wav": _chant_lead(_rng(seed, "lead"), TRACK_DURATIONS_S["chant_lead.wav"]),
        "gong.wav": _gong(_rng(seed, "gong"), TRACK_DURATIONS_S["gong.wav"]),
        "suona.wav": _suona(_rng(seed, "suona"), TRACK_DURATIONS_S["suona.wav"]),
    }
    for name, audio in synthesized.items():
        _write_wav(tracks_dir / name, audio)

    (out / "room.json").write_text(
        json.dumps(room, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    (out / "events.json").write_text(
        json.dumps(events, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    manifest = {
        "schema": "ritual-dataset-manifest/v1",
        "seed": seed,
        "sample_rate": SR,
        "room_sha256": sha256_text(canonical_json(room)),
        "events_sha256": sha256_text(canonical_json(events)),
        "tracks": {
            name: {"duration_s": TRACK_DURATIONS_S[name], "samples": int(TRACK_DURATIONS_S[name] * SR),
                   "sha256": _sha256_bytes(np.asarray(audio, dtype=np.float64).tobytes())}
            for name, audio in synthesized.items()
        },
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest
