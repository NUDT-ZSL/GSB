"""固定整数种子的刺激音频生成器。

所有音频均在运行时由 NumPy 确定性合成，不依赖任何外部音频文件：
- 8 个刺激段，覆盖四类声学条件（每类 2 段），含参考真值 int16 PCM 与
  敏感事件区间标注；
- 3 个探针：1 kHz 纯音掩蔽样本、静音、纯噪声；
- 1 个非法标注夹具，用于校验拒绝路径。

每个段使用 ``MASTER_SEED + 段序号`` 派生独立 ``numpy.random.Generator``，
重复运行逐比特一致。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from . import config as C


# ---------------------------------------------------------------------------
# 基础合成工具
# ---------------------------------------------------------------------------

def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(int(seed))


def to_int16(x_float: np.ndarray) -> np.ndarray:
    """归一化浮点波形 -> 16-bit 小端整型 PCM（clip 到 int16 范围）。"""
    clipped = np.clip(x_float, -1.0, 1.0)
    return np.round(clipped * C.INT16_SCALE).clip(C.INT16_MIN, C.INT16_MAX).astype("<i2")


def peak_normalize(x: np.ndarray, target_peak: float = 0.95) -> np.ndarray:
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 1e-12:
        x = x * (target_peak / peak)
    return x


def raised_cosine_gate(n: int, start: int, end: int, power: float = 0.7) -> np.ndarray:
    """在 [start, end) 上取值的平滑门（两端为 0，中间为 1）。"""
    env = np.zeros(n, dtype=np.float64)
    start = max(0, int(start))
    end = min(n, int(end))
    if end <= start:
        return env
    u = np.arange(end - start) / max(1, end - start - 1)
    env[start:end] = np.sin(np.pi * u) ** power
    return env


def spectral_noise(rng: np.random.Generator, n: int,
                    lo_hz: float = 0.0, hi_hz: Optional[float] = None,
                    pink: bool = False) -> np.ndarray:
    """频域塑形噪声：可带通、可选粉红谱（1/sqrt(f)）。"""
    white = rng.standard_normal(n)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n, d=1.0 / C.SAMPLE_RATE)
    shape = np.ones_like(freqs)
    if pink:
        shape = 1.0 / np.sqrt(np.maximum(freqs, 1.0))
        shape[freqs < 1.0] = 1.0
    if lo_hz > 0:
        shape[freqs < lo_hz] = 0.0
    if hi_hz is not None:
        shape[freqs > hi_hz] = 0.0
    shaped = np.fft.irfft(spec * shape, n=n)
    rms = float(np.sqrt(np.mean(shaped ** 2)))
    if rms > 1e-12:
        shaped = shaped / rms * 0.3
    return shaped


def render_event(rng: np.random.Generator, n: int, ev: Dict[str, Any]) -> np.ndarray:
    """渲染单个敏感/掩蔽事件，返回长度 n 的浮点波形。"""
    start, end = int(ev["start"]), int(ev["end"])
    dur = max(1, end - start)
    amp = float(ev.get("amp", 0.3))
    kind = ev["kind"]
    out = np.zeros(n, dtype=np.float64)
    local_t = np.arange(dur) / C.SAMPLE_RATE
    gate = raised_cosine_gate(n, start, end, power=float(ev.get("env_power", 0.6)))

    if kind == "fricative":
        lo = float(ev.get("lo_hz", 3200.0))
        hi = float(ev.get("hi_hz", 8800.0))
        noise_full = spectral_noise(rng, n, lo_hz=lo, hi_hz=hi)
        out = noise_full * gate * amp

    elif kind == "pulse":
        freq = float(ev.get("freq_hz", 180.0))
        decay = float(ev.get("decay_s", 0.012))
        phase = float(rng.uniform(0.0, 2.0 * np.pi))
        tone = np.sin(2.0 * np.pi * freq * local_t + phase)
        damped = tone * np.exp(-local_t / decay)
        seg = damped * amp
        # 起始宽带“咔哒”声，强化脉冲的瞬态特性
        click_len = min(240, dur)
        click_t = np.arange(click_len) / C.SAMPLE_RATE
        click = rng.standard_normal(click_len) * np.exp(-click_t / 0.0025) * amp * 0.8
        seg[:click_len] += click
        out[start:end] += seg * gate[start:end]

    elif kind == "burst":
        lo = float(ev.get("lo_hz", 300.0))
        hi = float(ev.get("hi_hz", 9000.0))
        noise_full = spectral_noise(rng, n, lo_hz=lo, hi_hz=hi)
        # 突发掩蔽：极快起振 + 指数衰减尾，门控用更陡的包络
        burst_gate = np.zeros(n)
        attack = min(120, dur // 4)
        u = np.arange(dur) / max(1, dur - 1)
        env = np.exp(-3.2 * u) * (1.0 - np.exp(-np.arange(dur) / max(1, attack)))
        burst_gate[start:end] = env
        out = noise_full * burst_gate * amp

    else:  # 未知事件类型按宽带脉冲处理
        out[start:end] += rng.standard_normal(dur) * gate[start:end] * amp

    return out


def harmonic_stimulus(rng: np.random.Generator, n: int,
                       f0: float = 130.0, n_harm: int = 10,
                       brightness: float = 1.3, vibrato: float = 0.004,
                       syllables: int = 3) -> np.ndarray:
    """类语音/乐音的谐波刺激：基频 + 谐波 + 颤音 + 音节幅度包络。"""
    t = np.arange(n) / C.SAMPLE_RATE
    vib_rate = float(rng.uniform(4.5, 6.0))
    vib_phase = float(rng.uniform(0.0, 2.0 * np.pi))
    f_inst = f0 * (1.0 + vibrato * np.sin(2.0 * np.pi * vib_rate * t + vib_phase))
    phase = 2.0 * np.pi * np.cumsum(f_inst) / C.SAMPLE_RATE

    sig = np.zeros(n)
    for h in range(1, n_harm + 1):
        h_phase = float(rng.uniform(0.0, 2.0 * np.pi))
        sig += (1.0 / (h ** brightness)) * np.sin(h * phase + h_phase)
    sig /= max(1e-12, np.max(np.abs(sig)))

    # 音节式幅度起伏：若干 raised-cosine 门叠加
    env = np.zeros(n)
    for _ in range(syllables):
        center = float(rng.uniform(0.12, 0.88))
        width = float(rng.uniform(0.18, 0.34))
        s = int((center - width / 2) * C.SAMPLE_RATE)
        e = int((center + width / 2) * C.SAMPLE_RATE)
        env += raised_cosine_gate(n, s, e, power=0.5)
    env = np.clip(env, 0.0, 1.0)
    env = 0.35 + 0.65 * env
    return sig * env * 0.5


def add_noise_bed(dry: np.ndarray, rng: np.random.Generator,
                  snr_db: float, pink: bool = True) -> np.ndarray:
    """按给定 SNR 叠加平稳背景噪声。"""
    noise = spectral_noise(rng, dry.size, pink=pink, lo_hz=40.0, hi_hz=12000.0)
    rms_dry = float(np.sqrt(np.mean(dry ** 2))) + 1e-12
    rms_noise = float(np.sqrt(np.mean(noise ** 2))) + 1e-12
    gain = rms_dry / rms_noise * (10.0 ** (-snr_db / 20.0))
    return dry + noise * gain


def apply_reverb(dry: np.ndarray, rng: np.random.Generator,
                 rt60_s: float = 0.8, wet_gain: float = 0.4) -> np.ndarray:
    """合成指数衰减噪声脉冲响应 + 早期反射，卷积产生混响拖尾。"""
    ir_len = int(rt60_s * C.SAMPLE_RATE)
    t_ir = np.arange(ir_len) / C.SAMPLE_RATE
    ir = rng.standard_normal(ir_len) * np.exp(-6.9078 * t_ir / rt60_s)
    for delay_ms, gain in ((13, 0.55), (29, 0.38), (47, 0.26), (71, 0.16), (97, 0.10)):
        idx = int(delay_ms / 1000.0 * C.SAMPLE_RATE)
        if idx < ir_len:
            ir[idx] += gain * rng.choice([-1.0, 1.0])
    ir /= max(1e-12, np.max(np.abs(ir)))
    # FFT 线性卷积（直接 np.convolve 对长 IR 是 O(n*m)，生成过慢）
    full_len = dry.size + ir.size - 1
    fft_size = 1 << int(np.ceil(np.log2(max(2, full_len))))
    spectrum = np.fft.rfft(dry, fft_size) * np.fft.rfft(ir, fft_size)
    wet = np.fft.irfft(spectrum, fft_size)[: dry.size]
    return dry + wet * wet_gain


# ---------------------------------------------------------------------------
# 语料配方（事件时间均为样本序号，n=44100）
# ---------------------------------------------------------------------------

def _segment_recipes() -> List[Dict[str, Any]]:
    return [
        {
            "id": "seg_01_quiet_a", "condition": C.COND_QUIET, "seed": C.MASTER_SEED + 101,
            "style": "rich", "f0": 130.0, "floor": C.QUALITY_FLOORS["seg_01_quiet_a"],
            "events": [
                {"id": "ev_f1", "kind": "fricative", "start": 9700, "end": 13300, "amp": 0.30},
                {"id": "ev_p1", "kind": "pulse", "start": 22900, "end": 26500, "amp": 0.55, "freq_hz": 180.0},
            ],
            "annotations": [
                {"id": "ann_f1", "start": 9700, "end": 13300, "kind": "fricative", "event_id": "ev_f1"},
                {"id": "ann_p1", "start": 22900, "end": 26500, "kind": "pulse", "event_id": "ev_p1"},
            ],
        },
        {
            "id": "seg_02_quiet_b", "condition": C.COND_QUIET, "seed": C.MASTER_SEED + 102,
            "style": "soft", "f0": 196.0, "floor": C.QUALITY_FLOORS["seg_02_quiet_b"],
            "events": [
                {"id": "ev_f2", "kind": "fricative", "start": 30000, "end": 33600, "amp": 0.22,
                 "lo_hz": 4000.0, "hi_hz": 9500.0},
            ],
            "annotations": [
                {"id": "ann_f2", "start": 30000, "end": 33600, "kind": "fricative", "event_id": "ev_f2"},
            ],
        },
        {
            "id": "seg_03_noise_a", "condition": C.COND_NOISE, "seed": C.MASTER_SEED + 103,
            "style": "rich", "f0": 146.0, "floor": C.QUALITY_FLOORS["seg_03_noise_a"],
            "noise_snr_db": 13.0, "noise_pink": True,
            "events": [
                {"id": "ev_f3", "kind": "fricative", "start": 9700, "end": 13300, "amp": 0.28},
                {"id": "ev_p3", "kind": "pulse", "start": 22900, "end": 26500, "amp": 0.50, "freq_hz": 165.0},
            ],
            "annotations": [
                {"id": "ann_f3", "start": 9700, "end": 13300, "kind": "fricative", "event_id": "ev_f3"},
                {"id": "ann_p3", "start": 22900, "end": 26500, "kind": "pulse", "event_id": "ev_p3"},
            ],
        },
        {
            "id": "seg_04_noise_b", "condition": C.COND_NOISE, "seed": C.MASTER_SEED + 104,
            "style": "soft", "f0": 110.0, "floor": C.QUALITY_FLOORS["seg_04_noise_b"],
            "noise_snr_db": 9.0, "noise_pink": False,
            "events": [
                {"id": "ev_p4", "kind": "pulse", "start": 15000, "end": 18600, "amp": 0.42, "freq_hz": 220.0},
            ],
            "annotations": [
                {"id": "ann_p4", "start": 15000, "end": 18600, "kind": "pulse", "event_id": "ev_p4"},
            ],
        },
        {
            "id": "seg_05_reverb_a", "condition": C.COND_REVERB, "seed": C.MASTER_SEED + 105,
            "style": "rich", "f0": 123.0, "floor": C.QUALITY_FLOORS["seg_05_reverb_a"],
            "reverb_rt60": 0.7, "reverb_wet": 0.42,
            "events": [
                {"id": "ev_f5", "kind": "fricative", "start": 8800, "end": 12400, "amp": 0.28},
                {"id": "ev_p5", "kind": "pulse", "start": 21000, "end": 24600, "amp": 0.52, "freq_hz": 175.0},
            ],
            "annotations": [
                {"id": "ann_f5", "start": 8800, "end": 12400, "kind": "fricative", "event_id": "ev_f5"},
                {"id": "ann_p5", "start": 21000, "end": 24600, "kind": "pulse", "event_id": "ev_p5"},
            ],
        },
        {
            "id": "seg_06_reverb_b", "condition": C.COND_REVERB, "seed": C.MASTER_SEED + 106,
            "style": "music", "f0": 164.8, "floor": C.QUALITY_FLOORS["seg_06_reverb_b"],
            "reverb_rt60": 1.1, "reverb_wet": 0.5,
            "events": [
                {"id": "ev_f6", "kind": "fricative", "start": 12000, "end": 15600, "amp": 0.24,
                 "lo_hz": 3600.0, "hi_hz": 9000.0},
            ],
            "annotations": [
                {"id": "ann_f6", "start": 12000, "end": 15600, "kind": "fricative", "event_id": "ev_f6"},
            ],
        },
        {
            "id": "seg_07_burst_a", "condition": C.COND_BURST, "seed": C.MASTER_SEED + 107,
            "style": "rich", "f0": 138.0, "floor": C.QUALITY_FLOORS["seg_07_burst_a"],
            "noise_snr_db": 16.0, "noise_pink": True,
            "events": [
                {"id": "ev_f7", "kind": "fricative", "start": 9000, "end": 12600, "amp": 0.26},
                {"id": "ev_p7a", "kind": "pulse", "start": 20500, "end": 24100, "amp": 0.48, "freq_hz": 190.0},
                # 第三个脉冲 initially 未标注，事件场景中补标（见 config.ANNOTATION_EVENT_ADD）
                {"id": "ev_p7b", "kind": "pulse", "start": 26000, "end": 27600, "amp": 0.46, "freq_hz": 160.0},
                {"id": "ev_b7a", "kind": "burst", "start": 9500, "end": 11600, "amp": 0.62},
                {"id": "ev_b7b", "kind": "burst", "start": 20800, "end": 22900, "amp": 0.66},
                {"id": "ev_b7c", "kind": "burst", "start": 26200, "end": 28300, "amp": 0.70},
            ],
            "annotations": [
                {"id": "ann_f7", "start": 9000, "end": 12600, "kind": "fricative", "event_id": "ev_f7"},
                {"id": "ann_p7a", "start": 20500, "end": 24100, "kind": "pulse", "event_id": "ev_p7a"},
            ],
        },
        {
            "id": "seg_08_burst_b", "condition": C.COND_BURST, "seed": C.MASTER_SEED + 108,
            "style": "rich", "f0": 120.0, "floor": C.QUALITY_FLOORS["seg_08_burst_b"],
            "noise_snr_db": 15.0, "noise_pink": False,
            "events": [
                {"id": "ev_p8", "kind": "pulse", "start": 10000, "end": 13600, "amp": 0.5, "freq_hz": 200.0},
                {"id": "ev_f8", "kind": "fricative", "start": 30000, "end": 33600, "amp": 0.26},
                {"id": "ev_b8a", "kind": "burst", "start": 10400, "end": 12500, "amp": 0.6},
                {"id": "ev_b8b", "kind": "burst", "start": 29600, "end": 31800, "amp": 0.64},
            ],
            "annotations": [
                {"id": "ann_p8", "start": 10000, "end": 13600, "kind": "pulse", "event_id": "ev_p8"},
                {"id": "ann_f8", "start": 30000, "end": 33600, "kind": "fricative", "event_id": "ev_f8"},
            ],
        },
    ]


def _probe_recipes() -> List[Dict[str, Any]]:
    return [
        {
            "id": C.PROBE_TONE, "condition": "calibration_tone", "seed": C.MASTER_SEED + 901,
            "kind": "tone", "tone_freq_hz": 1000.0, "tone_peak_i16": 16000,
            "annotations": [], "floor": 1.0,
        },
        {
            "id": C.PROBE_SILENCE, "condition": "calibration_silence", "seed": C.MASTER_SEED + 902,
            "kind": "silence", "annotations": [], "floor": 1.0,
        },
        {
            "id": C.PROBE_NOISE, "condition": "calibration_noise", "seed": C.MASTER_SEED + 903,
            "kind": "white_noise", "noise_scale_i16": 6000, "annotations": [], "floor": 1.0,
        },
    ]


@dataclass
class CorpusBundle:
    manifest: Dict[str, Any]
    pcm: Dict[str, np.ndarray] = field(default_factory=dict)


def render_segment(recipe: Dict[str, Any]) -> np.ndarray:
    """按配方渲染一个段，返回 int16 PCM 数组。"""
    n = C.SEGMENT_N_SAMPLES
    rng = _rng(recipe["seed"])
    kind = recipe.get("kind")

    if kind == "tone":
        t = np.arange(n) / C.SAMPLE_RATE
        x = recipe["tone_peak_i16"] * np.sin(2.0 * np.pi * recipe["tone_freq_hz"] * t)
        return np.clip(np.round(x), C.INT16_MIN, C.INT16_MAX).astype("<i2")
    if kind == "silence":
        return np.zeros(n, dtype="<i2")
    if kind == "white_noise":
        x = rng.standard_normal(n) * float(recipe["noise_scale_i16"])
        return np.clip(np.round(x), C.INT16_MIN, C.INT16_MAX).astype("<i2")

    # 刺激主体
    style = recipe.get("style", "rich")
    if style == "soft":
        dry = harmonic_stimulus(rng, n, f0=recipe.get("f0", 190.0),
                                n_harm=6, brightness=1.6, vibrato=0.003, syllables=2)
    elif style == "music":
        dry = harmonic_stimulus(rng, n, f0=recipe.get("f0", 164.8),
                                n_harm=12, brightness=1.1, vibrato=0.006, syllables=4)
    else:
        dry = harmonic_stimulus(rng, n, f0=recipe.get("f0", 130.0),
                                n_harm=10, brightness=1.3, vibrato=0.004, syllables=3)

    # 叠加事件（敏感事件与掩蔽突发都在条件处理之前/之中按配方渲染）
    for ev in recipe.get("events", []):
        dry = dry + render_event(rng, n, ev)

    # 声学条件处理
    if "noise_snr_db" in recipe:
        dry = add_noise_bed(dry, rng, float(recipe["noise_snr_db"]),
                            pink=bool(recipe.get("noise_pink", True)))
    if "reverb_rt60" in recipe:
        dry = apply_reverb(dry, rng, float(recipe["reverb_rt60"]),
                           wet_gain=float(recipe.get("reverb_wet", 0.4)))

    dry = peak_normalize(dry, 0.95)
    return to_int16(dry)


def build_manifest() -> Dict[str, Any]:
    recipes = _segment_recipes() + _probe_recipes()
    segments: List[Dict[str, Any]] = []
    for idx, rec in enumerate(recipes):
        is_probe = rec["id"].startswith("probe_")
        rel_pcm = f"pcm/{rec['id']}.pcm"
        entry: Dict[str, Any] = {
            "segment_id": rec["id"],
            "index": idx,
            "condition": rec["condition"],
            "is_probe": is_probe,
            "seed": int(rec["seed"]),
            "generator": "audio_lab.generator.render_segment@v1",
            "sample_rate": C.SAMPLE_RATE,
            "bit_depth": C.BIT_DEPTH,
            "n_samples": C.SEGMENT_N_SAMPLES,
            "duration_s": round(C.SEGMENT_N_SAMPLES / C.SAMPLE_RATE, 6),
            "pcm_path": rel_pcm,
            "reference": "self_contained_int16_pcm",
            "quality_floor": float(rec.get("floor", 0.8)),
            "annotations": [dict(a) for a in rec.get("annotations", [])],
            "recipe": {k: v for k, v in rec.items() if k not in ("annotations",)},
        }
        segments.append(entry)
    return {
        "format": "alab-corpus-v1",
        "master_seed": C.MASTER_SEED,
        "sample_rate": C.SAMPLE_RATE,
        "bit_depth": C.BIT_DEPTH,
        "total_budget_bits": C.TOTAL_BUDGET_BITS,
        "conditions": list(C.CONDITIONS),
        "segments": segments,
    }


def build_invalid_fixture() -> Dict[str, Any]:
    return {
        "format": "alab-invalid-annotations-v1",
        "target_segment_id": "seg_01_quiet_a",
        "note": "故意构造的非法标注，用于验证拒绝与原因输出，程序不得静默截断坐标。",
        "cases": [
            {
                "case_id": "end_out_of_range",
                "segment_id": "seg_01_quiet_a",
                "annotations": [
                    {"id": "bad_oob_end", "start": 40000, "end": 99999, "kind": "fricative"},
                ],
            },
            {
                "case_id": "start_ge_end",
                "segment_id": "seg_01_quiet_a",
                "annotations": [
                    {"id": "bad_order_interval", "start": 20000, "end": 10000, "kind": "pulse"},
                ],
            },
            {
                "case_id": "negative_index",
                "segment_id": "seg_01_quiet_a",
                "annotations": [
                    {"id": "bad_negative", "start": -100, "end": 12000, "kind": "fricative"},
                ],
            },
            {
                "case_id": "non_integer_index",
                "segment_id": "seg_01_quiet_a",
                "annotations": [
                    {"id": "bad_float", "start": 12.5, "end": 20000, "kind": "pulse"},
                ],
            },
            {
                "case_id": "list_disordered",
                "segment_id": "seg_01_quiet_a",
                "annotations": [
                    {"id": "ann_late", "start": 30000, "end": 31000, "kind": "pulse"},
                    {"id": "ann_early", "start": 10000, "end": 11000, "kind": "fricative"},
                ],
            },
            {
                "case_id": "mixed_valid_and_invalid",
                "segment_id": "seg_01_quiet_a",
                "annotations": [
                    {"id": "good_one", "start": 5000, "end": 6000, "kind": "pulse"},
                    {"id": "bad_oob", "start": 45000, "end": 50000, "kind": "fricative"},
                ],
            },
        ],
    }


def generate_corpus() -> CorpusBundle:
    """在内存中生成完整语料（清单 + int16 波形）。"""
    manifest = build_manifest()
    pcm: Dict[str, np.ndarray] = {}
    for entry in manifest["segments"]:
        recipe = entry["recipe"]
        recipe["annotations"] = entry["annotations"]
        pcm[entry["segment_id"]] = render_segment(recipe)
    return CorpusBundle(manifest=manifest, pcm=pcm)


def write_corpus(bundle: CorpusBundle) -> None:
    """把语料落盘：PCM 原始文件、清单、场景参数、非法标注夹具。"""
    C.ensure_dirs()
    for seg_id, wave in bundle.pcm.items():
        wave.tofile(C.PCM_DIR / f"{seg_id}.pcm")
    with open(C.MANIFEST_PATH, "w", encoding="utf-8") as fh:
        json.dump(bundle.manifest, fh, ensure_ascii=False, indent=2)
    scenario = {
        "total_budget_bits": C.TOTAL_BUDGET_BITS,
        "sample_rate": C.SAMPLE_RATE,
        "bit_depth": C.BIT_DEPTH,
        "master_seed": C.MASTER_SEED,
        "quality_floors": C.QUALITY_FLOORS,
        "budget_event_new": C.BUDGET_EVENT_NEW,
        "overlap_budget_new": C.OVERLAP_BUDGET_NEW,
    }
    with open(C.SCENARIO_PATH, "w", encoding="utf-8") as fh:
        json.dump(scenario, fh, ensure_ascii=False, indent=2)
    with open(C.INVALID_ANNOTATIONS_PATH, "w", encoding="utf-8") as fh:
        json.dump(build_invalid_fixture(), fh, ensure_ascii=False, indent=2)


def generate_and_write() -> CorpusBundle:
    bundle = generate_corpus()
    write_corpus(bundle)
    return bundle
