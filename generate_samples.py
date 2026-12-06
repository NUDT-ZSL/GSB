#!/usr/bin/env python3
"""固定种子生成合成声景录音与和弦真值清单（离线，无外部依赖）。

生成三个样本到 data/：
  garden_morning.wav  普通信噪比和弦进行，含一段弱信噪比片段
  night_crickets.wav  含七和弦/六和弦的进行（覆盖 C6 与 Am7 同构情形）
  silent_wind.wav     纯风声虫鸣，无伴奏（用于 E_NOSIGNAL 验收）
"""
from __future__ import annotations

import json
import os
import wave

import numpy as np

from soundscape.chords import CHORD_TEMPLATES, NOTE_NAMES

SEED = 20261207
SR = 16000
CHORD_DUR = 2.0
OUT_DIR = "data"

PROGRESSIONS = {
    "garden_morning": ["C", "Am", "F", "G", "C", "Dm", "G", "C"],
    "night_crickets": ["Cmaj7", "Am7", "Dm7", "G7", "C6", "Fmaj7", "G7", "C"],
}
# garden_morning 中索引 5 的片段（Dm, 10-12s）为弱信噪比段
LOW_SNR = {"garden_morning": [5]}


def parse_label(label):
    for head_len in (2, 1):
        head = label[:head_len]
        if head in NOTE_NAMES:
            root = NOTE_NAMES.index(head)
            suffix = label[head_len:]
            for key, tpl in CHORD_TEMPLATES.items():
                if tpl["suffix"] == suffix:
                    return root, key
    raise ValueError(f"无法解析的和弦标签: {label}")


def synth_note(midi, dur, amp, rng):
    """加法合成单音：6 次谐波，幅度随谐波次数衰减，带起落包络。"""
    freq = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = np.zeros(n)
    for h in range(1, 7):
        phase = rng.uniform(0, 2 * np.pi)
        sig += (amp / h ** 0.8) * np.sin(2 * np.pi * freq * h * t + phase)
    attack = max(1, int(0.05 * SR))
    release = max(1, int(0.15 * SR))
    env = np.ones(n)
    env[:attack] = np.linspace(0, 1, attack)
    env[-release:] = np.linspace(1, 0, release)
    return sig * env


def synth_chord(label, dur, rng, gain=1.0):
    root_pc, key = parse_label(label)
    intervals = CHORD_TEMPLATES[key]["intervals"]
    sig = synth_note(36 + root_pc, dur, 0.30 * gain, rng)  # 低音声部
    for interval in intervals:
        sig += synth_note(60 + root_pc + interval, dur, 0.18 * gain, rng)
    return sig


def wind_noise(n, rng, level=1.0):
    """布朗噪声 + 单极点低通 + 慢速起伏，模拟风声。"""
    white = rng.standard_normal(n)
    brown = np.cumsum(white)
    brown /= np.max(np.abs(brown)) + 1e-12
    out = np.zeros(n)
    alpha = 0.04
    acc = 0.0
    for i in range(n):
        acc += alpha * (brown[i] - acc)
        out[i] = acc
    lfo = 0.6 + 0.4 * np.sin(2 * np.pi * 0.1 * np.arange(n) / SR)
    out *= lfo
    out /= np.sqrt(np.mean(out ** 2)) + 1e-12
    return out * 0.03 * level


def insect_noise(n, rng, chirp_rate=0.3, level=1.0):
    """随机时刻的高频短促虫鸣。"""
    out = np.zeros(n)
    chirp_len = int(0.03 * SR)
    t = np.arange(chirp_len) / SR
    n_chirps = int(n / SR / chirp_rate)
    for _ in range(n_chirps):
        pos = rng.integers(0, n - chirp_len)
        freq = rng.uniform(4200, 5800)
        out[pos:pos + chirp_len] += (
            0.05 * level * np.sin(2 * np.pi * freq * t) * np.exp(-t / 0.008))
    return out


def write_wav(path, sig):
    pcm = np.clip(sig, -1.0, 1.0)
    pcm = (pcm * 32767).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def generate():
    os.makedirs(OUT_DIR, exist_ok=True)
    rng = np.random.default_rng(SEED)
    manifest = {}

    for name, labels in PROGRESSIONS.items():
        n = int(len(labels) * CHORD_DUR * SR)
        mix = np.zeros(n)
        truth = []
        low_snr_idx = LOW_SNR.get(name, [])
        for i, label in enumerate(labels):
            start = int(i * CHORD_DUR * SR)
            stop = int((i + 1) * CHORD_DUR * SR)
            gain = 0.25 if i in low_snr_idx else 1.0
            mix[start:stop] += synth_chord(label, CHORD_DUR, rng, gain=gain)
            truth.append({"start_sec": round(i * CHORD_DUR, 6),
                          "end_sec": round((i + 1) * CHORD_DUR, 6),
                          "label": label})
        wind = wind_noise(n, rng)
        for i in low_snr_idx:  # 弱信噪比段风声增强
            start = int(i * CHORD_DUR * SR)
            stop = int((i + 1) * CHORD_DUR * SR)
            wind[start:stop] *= 2.5
        mix += wind
        mix += insect_noise(n, rng, chirp_rate=0.4 if "night" in name else 1.2)
        mix *= 0.9 / (np.max(np.abs(mix)) + 1e-12)
        write_wav(os.path.join(OUT_DIR, f"{name}.wav"), mix)
        truth_path = os.path.join(OUT_DIR, f"{name}.truth.json")
        with open(truth_path, "w", encoding="utf-8") as fh:
            json.dump({"sample_rate": SR, "chords": truth,
                       "low_snr_regions": [
                           {"start_sec": i * CHORD_DUR,
                            "end_sec": (i + 1) * CHORD_DUR}
                           for i in low_snr_idx]}, fh,
                      ensure_ascii=False, indent=2)
        manifest[name] = truth_path

    # 纯自然声样本：无可估计音高
    n = int(4.0 * SR)
    silent = wind_noise(n, rng, level=1.2) + insect_noise(n, rng, chirp_rate=0.5)
    silent *= 0.9 / (np.max(np.abs(silent)) + 1e-12)
    write_wav(os.path.join(OUT_DIR, "silent_wind.wav"), silent)
    manifest["silent_wind"] = None

    print("已生成样本:")
    for name, truth in manifest.items():
        print(f"  data/{name}.wav" + (f"  真值: {truth}" if truth else "  (无伴奏)"))


if __name__ == "__main__":
    generate()
