"""固定种子生成整数 PCM 多轨样本与注入真值标记。

生成内容
--------
- ``samples/drums.pcm`` / ``bass.pcm`` / ``keys.pcm``：44.1kHz 单声道 int16 裸 PCM，
  同一时间轴并行录制的三条音轨；三个段落速度不同（0.60 / 0.50 / 0.55 秒每拍），
  段边界与 ``config.json`` 的演奏员标注完全一致（边界 = 小节数×拍数×整数拍采样）。
- 每段注入已知的鼓/贝斯进入相位偏移（真值写入 ``injected_markers.json``）。
- 末尾 2 秒为未收干净的手动鼓加花（不规则击点 + 截断的镲片余音），不属于任何段落。
- ``samples/sine_check.pcm``：392Hz 纯正弦校验段。

所有随机量来自固定种子的 ``numpy.random.Generator``，重复生成逐字节一致。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy.signal import lfilter, sawtooth

from .pcmio import write_int16_pcm

GENERATOR_VERSION = "fixed-seed-generator-v1"

# 注入的鼓-贝斯/鼓-键盘段内起始相位偏移（原始采样，正值表示该轨进入更晚）。
INJECTED_OFFSETS = {
    "S1": {"bass": 192, "keys": 24},
    "S2": {"bass": 96, "keys": 16},
    "S3": {"bass": 176, "keys": 32},
}

BASS_ROOTS_BY_BAR = [55.0, 55.0, 65.4064, 49.0]  # A1 A1 C2 G1
KEY_CHORDS_BY_BAR = [
    [220.0, 261.6256, 329.6276],   # Am
    [174.6141, 220.0, 261.6256],   # F
    [261.6256, 329.6276, 391.9954],  # C
    [195.9977, 246.9417, 293.6648],  # G
]


def _add(buffer: np.ndarray, start: float, signal: np.ndarray, gain: float = 1.0) -> None:
    """把 ``signal`` 叠加到 ``buffer[start:]``（越界安全）。"""
    total = len(buffer)
    i0 = int(round(start))
    if i0 >= total or len(signal) == 0:
        return
    sig = signal
    if i0 < 0:
        sig = signal[-i0:]
        i0 = 0
    end = min(total, i0 + len(sig))
    if end <= i0:
        return
    buffer[i0:end] += gain * sig[: end - i0]


def _kick(sr: int, rng: np.random.Generator, duration: float = 0.26) -> np.ndarray:
    n = int(duration * sr)
    t = np.arange(n) / sr
    f0, f1 = 150.0, 42.0
    phase = 2.0 * np.pi * (f1 * t + (f0 - f1) * (1.0 - np.exp(-32.0 * t)) / 32.0)
    body = np.sin(phase) * np.exp(-t * 8.5)
    click = rng.standard_normal(n) * np.exp(-t * 140.0) * 0.55
    return body + click


def _tom(sr: int, rng: np.random.Generator, duration: float = 0.22) -> np.ndarray:
    n = int(duration * sr)
    t = np.arange(n) / sr
    phase = 2.0 * np.pi * (80.0 * t + (210.0 - 80.0) * (1.0 - np.exp(-28.0 * t)) / 28.0)
    return np.sin(phase) * np.exp(-t * 11.0) + rng.standard_normal(n) * np.exp(-t * 90.0) * 0.2


def _snare(sr: int, rng: np.random.Generator, duration: float = 0.2) -> np.ndarray:
    n = int(duration * sr)
    t = np.arange(n) / sr
    noise = np.diff(rng.standard_normal(n), prepend=0.0)
    return 0.7 * noise * np.exp(-t * 20.0) + 0.5 * np.sin(2.0 * np.pi * 190.0 * t) * np.exp(-t * 28.0)


def _hat(sr: int, rng: np.random.Generator, duration: float = 0.06, open_hat: bool = False) -> np.ndarray:
    n = int(duration * sr)
    t = np.arange(n) / sr
    noise = np.diff(rng.standard_normal(n), prepend=0.0)
    decay = 11.0 if open_hat else 48.0
    return noise * np.exp(-t * decay) * 0.5


def _crash(sr: int, rng: np.random.Generator, duration: float = 1.8) -> np.ndarray:
    n = int(duration * sr)
    t = np.arange(n) / sr
    noise = np.diff(rng.standard_normal(n), prepend=0.0)
    # 简单高通：差分后再减去慢成分不必要，直接用差分噪声 + 长指数衰减。
    return noise * np.exp(-t * 1.7) * 0.6


def _attack_click(sr: int, rng: np.random.Generator, duration: float = 0.014, decay: float = 320.0) -> np.ndarray:
    """尖锐的拨弦/击键攻击瞬态（宽带噪声 + 快速衰减），用于样准确的起振标记。"""
    n = max(8, int(duration * sr))
    t = np.arange(n) / sr
    noise = np.diff(rng.standard_normal(n), prepend=0.0)
    tick = np.sin(2.0 * np.pi * 2400.0 * t) * np.exp(-t * 500.0) * 0.25
    return noise * np.exp(-t * decay) + tick


def _bass_note(freq: float, duration: float, sr: int) -> np.ndarray:
    n = max(16, int(duration * sr))
    t = np.arange(n) / sr
    saw = sawtooth(2.0 * np.pi * freq * t)
    alpha = float(np.exp(-2.0 * np.pi * 420.0 / sr))
    filtered = lfilter([1.0 - alpha], [1.0, -alpha], saw)
    attack = np.minimum(1.0, t / 0.004)
    envelope = np.exp(-t * 5.2)
    return filtered * envelope * attack


def _keys_chord(freqs: list[float], duration: float, sr: int) -> np.ndarray:
    n = max(16, int(duration * sr))
    t = np.arange(n) / sr
    signal = np.zeros(n, dtype=np.float64)
    for freq in freqs:
        signal += np.sin(2.0 * np.pi * freq * t)
        signal += 0.35 * np.sin(2.0 * np.pi * 2.0 * freq * t)
        signal += 0.12 * np.sin(2.0 * np.pi * 3.0 * freq * t)
    signal /= max(1, len(freqs))
    attack = np.minimum(1.0, t / 0.008)
    return signal * np.exp(-t * 3.1) * attack


def generate_samples(root: str | Path, config: dict) -> dict:
    root = Path(root)
    sr = int(config["sample_rate"])
    seed = int(config["seed"])
    paths = config["paths"]
    sections = config["sections"]
    tail_cfg = config["tail_fill"]

    tail_start = int(tail_cfg["start_sample"])
    tail_len = int(round(float(tail_cfg["duration_seconds"]) * sr))
    total_samples = tail_start + tail_len

    drums = np.zeros(total_samples, dtype=np.float64)
    bass = np.zeros(total_samples, dtype=np.float64)
    keys = np.zeros(total_samples, dtype=np.float64)

    rng_drums = np.random.default_rng(seed + 1)
    rng_bass = np.random.default_rng(seed + 2)
    rng_keys = np.random.default_rng(seed + 3)
    rng_fill = np.random.default_rng(seed + 4)

    markers_sections = []
    for sec in sections:
        sid = sec["id"]
        start = int(sec["start_sample"])
        end = int(sec["end_sample"])
        bars = int(sec["bars"])
        bpb = int(sec["beats_per_bar"])
        n_beats = bars * bpb
        span = end - start
        if span % n_beats != 0:
            raise ValueError(f"段落 {sid} 长度 {span} 不能被拍数 {n_beats} 整除，无法注入整数拍网格")
        beat_samples = span // n_beats
        beat_seconds = beat_samples / sr
        level = float(sec.get("level_factor", 1.0))
        offs = INJECTED_OFFSETS[sid]
        bass_off = int(offs["bass"])
        keys_off = int(offs["keys"])

        for beat in range(n_beats):
            grid_t = start + beat * beat_samples
            bar_index = beat // bpb
            beat_in_bar = beat % bpb

            # 鼓：每拍底鼓；2、4 拍军鼓；八分踩镲。
            _add(drums, grid_t, _kick(sr, rng_drums), gain=0.95 * level)
            if beat_in_bar in (1, 3):
                _add(drums, grid_t, _snare(sr, rng_drums), gain=0.62 * level)
            for eighth in range(2):
                hat_t = grid_t + eighth * (beat_samples // 2)
                _add(drums, hat_t, _hat(sr, rng_drums), gain=(0.20 if eighth == 0 else 0.14) * level)

            # 贝斯：每拍一个拨弦音，带注入的段内相位偏移。
            bass_root = BASS_ROOTS_BY_BAR[bar_index % len(BASS_ROOTS_BY_BAR)]
            bass_note = _bass_note(bass_root * (2.0 if beat_in_bar == 3 else 1.0), beat_seconds * 0.95, sr)
            _add(bass, grid_t + bass_off, bass_note, gain=0.72 * level)
            _add(bass, grid_t + bass_off, _attack_click(sr, rng_bass), gain=0.55 * level)

            # 键盘：每小节 1、3 拍一个和弦 stab，带小相位偏移。
            if beat_in_bar in (0, 2):
                chord = KEY_CHORDS_BY_BAR[bar_index % len(KEY_CHORDS_BY_BAR)]
                chord_sig = _keys_chord(chord, beat_seconds * 1.9, sr)
                _add(keys, grid_t + keys_off, chord_sig, gain=0.34 * level)
                _add(keys, grid_t + keys_off, _attack_click(sr, rng_keys, duration=0.01, decay=380.0), gain=0.22 * level)

        markers_sections.append(
            {
                "id": sid,
                "label": sec.get("label", ""),
                "start_sample": start,
                "end_sample": end,
                "bars": bars,
                "beats_per_bar": bpb,
                "n_beats": n_beats,
                "beat_samples": beat_samples,
                "beat_seconds": beat_seconds,
                "bpm": 60.0 / beat_seconds,
                "marked_beat_seconds": float(sec["marked_beat_seconds"]),
                "level_factor": level,
                "injected_bass_offset_samples": bass_off,
                "injected_keys_offset_samples": keys_off,
            }
        )

    # 末尾未收干净的手动加花：不规则击点 + 接近结尾的镲片长余音。
    fill_t = 0.05
    fill_hits = 0
    while fill_t < 1.62:
        fill_t += float(rng_fill.uniform(0.055, 0.17))
        hit_t = tail_start + int(round(fill_t * sr))
        kind = str(rng_fill.choice(["snare", "kick", "tom", "hat", "snare"]))
        gain = float(rng_fill.uniform(0.45, 0.9))
        if kind == "snare":
            _add(drums, hit_t, _snare(sr, rng_fill), gain=gain)
        elif kind == "kick":
            _add(drums, hit_t, _kick(sr, rng_fill), gain=gain)
        elif kind == "tom":
            _add(drums, hit_t, _tom(sr, rng_fill), gain=gain)
        else:
            _add(drums, hit_t, _hat(sr, rng_fill, open_hat=True), gain=gain * 0.8)
        fill_hits += 1
    _add(drums, tail_start + int(1.52 * sr), _crash(sr, rng_fill, duration=2.0), gain=0.55)

    # 纯正弦校验段。
    sine_cfg = config["sine_check"]
    sine_n = int(round(float(sine_cfg["duration_seconds"]) * sr))
    sine_t = np.arange(sine_n) / sr
    sine = 0.8 * np.sin(2.0 * np.pi * float(sine_cfg["frequency_hz"]) * sine_t)

    sample_dir = root / Path(paths["drums_pcm"]).parent
    sample_dir.mkdir(parents=True, exist_ok=True)

    def _safe_int16(x: np.ndarray) -> np.ndarray:
        peak = float(np.max(np.abs(x))) if len(x) else 0.0
        if peak > 0.98:
            x = x * (0.95 / peak)
        return x

    drums = _safe_int16(drums)
    bass = _safe_int16(bass)
    keys = _safe_int16(keys)
    sine = _safe_int16(sine)

    write_int16_pcm(root / paths["drums_pcm"], drums)
    write_int16_pcm(root / paths["bass_pcm"], bass)
    write_int16_pcm(root / paths["keys_pcm"], keys)
    write_int16_pcm(root / paths["sine_pcm"], sine)

    markers = {
        "generator": GENERATOR_VERSION,
        "seed": seed,
        "sample_rate": sr,
        "pcm_format": "mono signed 16-bit little-endian raw PCM",
        "sections": markers_sections,
        "tail_fill": {
            "start_sample": tail_start,
            "duration_seconds": float(tail_cfg["duration_seconds"]),
            "length_samples": tail_len,
            "irregular_fill_hits": fill_hits,
            "note": "末尾手动加花不属于任何标注段落，处理时按段落边界排除",
        },
        "sine_check": {
            "file": paths["sine_pcm"],
            "frequency_hz": float(sine_cfg["frequency_hz"]),
            "duration_seconds": float(sine_cfg["duration_seconds"]),
            "amplitude": 0.8,
            "stretch_alpha": float(sine_cfg["stretch_alpha"]),
        },
        "loop_target": {
            "bar_seconds": float(config["target"]["bar_seconds"]),
            "beats_per_bar": int(config["target"]["beats_per_bar"]),
            "beat_samples": int(round(float(config["target"]["bar_seconds"]) / int(config["target"]["beats_per_bar"]) * sr)),
        },
    }
    markers_path = root / paths["injected_markers"]
    markers_path.parent.mkdir(parents=True, exist_ok=True)
    markers_path.write_text(json.dumps(markers, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {
        "sample_rate": sr,
        "format": "int16 raw PCM mono",
        "files": {
            "drums": {"path": paths["drums_pcm"], "samples": total_samples, "seconds": total_samples / sr},
            "bass": {"path": paths["bass_pcm"], "samples": total_samples, "seconds": total_samples / sr},
            "keys": {"path": paths["keys_pcm"], "samples": total_samples, "seconds": total_samples / sr},
            "sine_check": {"path": paths["sine_pcm"], "samples": sine_n, "seconds": sine_n / sr},
        },
        "injected_markers": paths["injected_markers"],
        "seed": seed,
    }
    (sample_dir / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return markers


def main() -> None:
    import argparse

    from .config_util import load_config

    parser = argparse.ArgumentParser(description="生成固定种子整数 PCM 多轨样本")
    parser.add_argument("--root", default=None, help="仓库根目录（默认为 main.py 所在目录）")
    parser.add_argument("--config", default="config.json")
    args = parser.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    cfg = load_config(root, args.config)
    markers = generate_samples(root, cfg)
    print(f"[generate] 已生成 {len(markers['sections'])} 个段落的三轨 PCM 与注入标记 -> {root / 'samples'}")


if __name__ == "__main__":
    main()
