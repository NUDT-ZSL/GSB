"""固定种子闸站环境录音生成器。

按指定采样率合成背景水流与水泵轰鸣，按给定起止采样点注入
启闭机动作 / 水流突变 / 异常敲击三类事件；同一配置重复生成逐字节一致。
"""

from __future__ import annotations

import csv
import hashlib
import json
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

EVENT_HOIST = "hoist"          # 启闭机动作
EVENT_SURGE = "water_surge"    # 水流突变
EVENT_KNOCK = "knock"          # 异常敲击
EVENT_TYPES = (EVENT_HOIST, EVENT_SURGE, EVENT_KNOCK)


@dataclass
class EventSpec:
    type: str
    start_sample: int
    end_sample: int
    params: dict = field(default_factory=dict)


@dataclass
class GeneratorConfig:
    sample_rate: int = 16000
    duration_s: float = 90.0
    seed: int = 20261207
    water_rms: float = 0.045
    pump_rms: float = 0.02
    events: list = field(default_factory=list)


def _spectral_shaped_noise(rng: np.random.Generator, n: int, sr: int,
                           cutoff: float, order: int = 2) -> np.ndarray:
    white = rng.standard_normal(n)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    shape = 1.0 / np.sqrt(1.0 + (freqs / cutoff) ** (2 * order))
    out = np.fft.irfft(spec * shape, n)
    return out / (np.std(out) + 1e-12)


def _background(cfg: GeneratorConfig, rng: np.random.Generator, n: int) -> np.ndarray:
    sr = cfg.sample_rate
    t = np.arange(n) / sr
    water = cfg.water_rms * _spectral_shaped_noise(rng, n, sr, cutoff=350.0, order=2)
    hum = np.zeros(n)
    for k, amp in enumerate((1.0, 0.45, 0.2)):
        phase = rng.uniform(0.0, 2.0 * np.pi)
        hum += amp * np.sin(2.0 * np.pi * 50.0 * (k + 1) * t + phase)
    hum *= cfg.pump_rms / np.max(np.abs(hum))
    return water + hum


def _synth_hoist(rng: np.random.Generator, n: int, sr: int) -> np.ndarray:
    t = np.arange(n) / sr
    motor = _spectral_shaped_noise(rng, n, sr, cutoff=500.0, order=3)
    sweep = np.sin(2.0 * np.pi * (80.0 + 40.0 * t / max(t[-1], 1e-9)) * t
                   + rng.uniform(0.0, 2.0 * np.pi))
    sig = 0.8 * motor + 0.6 * sweep
    attack = min(int(0.30 * sr), n // 4)
    decay = min(int(0.50 * sr), n // 4)
    env = np.ones(n)
    env[:attack] = np.linspace(0.0, 1.0, attack) ** 2
    env[-decay:] = np.linspace(1.0, 0.0, decay) ** 2
    sig *= env
    return sig / (np.max(np.abs(sig)) + 1e-12)


def _synth_surge(rng: np.random.Generator, n: int, sr: int) -> np.ndarray:
    sig = _spectral_shaped_noise(rng, n, sr, cutoff=1800.0, order=2)
    ramp = min(int(0.25 * sr), n // 4)
    env = np.ones(n)
    env[:ramp] = np.linspace(0.0, 1.0, ramp)
    env[-ramp:] = np.linspace(1.0, 0.0, ramp)
    sig *= env
    return sig / (np.max(np.abs(sig)) + 1e-12)


def _synth_knock(rng: np.random.Generator, n: int, sr: int) -> np.ndarray:
    t = np.arange(n) / sr
    sig = np.zeros(n)
    for _ in range(3):
        f0 = rng.uniform(600.0, 2400.0)
        tau = rng.uniform(0.02, 0.06)
        phase = rng.uniform(0.0, 2.0 * np.pi)
        sig += rng.uniform(0.5, 1.0) * np.sin(2.0 * np.pi * f0 * t + phase) * np.exp(-t / tau)
    return sig / (np.max(np.abs(sig)) + 1e-12)


_SYNTH = {EVENT_HOIST: _synth_hoist, EVENT_SURGE: _synth_surge, EVENT_KNOCK: _synth_knock}


def synthesize(cfg: GeneratorConfig) -> tuple:
    rng = np.random.default_rng(cfg.seed)
    n = int(round(cfg.duration_s * cfg.sample_rate))
    signal = _background(cfg, rng, n)
    events = sorted(cfg.events, key=lambda e: e.start_sample)
    for ev in events:
        if ev.type not in _SYNTH:
            raise ValueError(f"未知事件类型: {ev.type}")
        if not (0 <= ev.start_sample < ev.end_sample <= n):
            raise ValueError(f"事件起止采样点越界: {ev}")
        length = ev.end_sample - ev.start_sample
        amp = float(ev.params.get("amplitude", 0.35))
        signal[ev.start_sample:ev.end_sample] += amp * _SYNTH[ev.type](rng, length, cfg.sample_rate)
    return signal, events


def write_wav(path: Path, signal: np.ndarray, sample_rate: int) -> str:
    pcm = (np.clip(signal, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_wav(path: Path) -> tuple:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0, sr


def default_event_layout(cfg: GeneratorConfig) -> list:
    sr = cfg.sample_rate

    def sec(v: float) -> int:
        return int(round(v * sr))

    return [
        EventSpec(EVENT_HOIST, sec(10.0), sec(13.2), {"amplitude": 0.40}),
        EventSpec(EVENT_KNOCK, sec(18.0), sec(18.18), {"amplitude": 0.50}),
        EventSpec(EVENT_SURGE, sec(25.0), sec(31.0), {"amplitude": 0.45}),
        EventSpec(EVENT_HOIST, sec(40.0), sec(43.0), {"amplitude": 0.40}),
        EventSpec(EVENT_KNOCK, sec(41.2), sec(41.35), {"amplitude": 0.45}),
        EventSpec(EVENT_HOIST, sec(55.0), sec(57.4), {"amplitude": 0.40}),
        EventSpec(EVENT_SURGE, sec(57.6), sec(62.0), {"amplitude": 0.45}),
        EventSpec(EVENT_KNOCK, sec(70.0), sec(70.25), {"amplitude": 0.55}),
        EventSpec(EVENT_HOIST, sec(78.0), sec(81.0), {"amplitude": 0.40}),
    ]


def generate_logs(cfg: GeneratorConfig, events: list, out_dir: Path) -> None:
    rng = np.random.default_rng(cfg.seed + 1)
    sr = cfg.sample_rate
    gate_rows, device_rows, level_rows = [], [], []
    for ev in events:
        t0 = ev.start_sample / sr
        if ev.type == EVENT_HOIST:
            jitter = 20.0 if abs(t0 - 78.0) < 0.5 else float(rng.uniform(-2.0, 2.0))
            action = "gate_open" if int(t0) % 2 == 0 else "gate_close"
            gate_rows.append((f"{t0 + jitter:.3f}", "hoist_1", action))
        elif ev.type == EVENT_SURGE:
            jitter = float(rng.uniform(-2.0, 2.0))
            device_rows.append((f"{t0 + jitter:.3f}", "pump_1", "state_change"))
            level_rows.append((f"{t0 + float(rng.uniform(-3.0, 3.0)):.3f}", "level_1", "level_step"))
    level_rows.append((f"{70.0 + float(rng.uniform(-4.0, 4.0)):.3f}", "level_1", "level_step"))
    for rows, name, header in (
        (gate_rows, "gate_log.csv", ("time_s", "device", "action")),
        (device_rows, "device_log.csv", ("time_s", "device", "action")),
        (level_rows, "water_level.csv", ("time_s", "sensor", "action")),
    ):
        rows.sort(key=lambda r: float(r[0]))
        with open(out_dir / name, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            writer.writerows(rows)


def generate_dataset(out_dir: Path, cfg: GeneratorConfig | None = None) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = cfg or GeneratorConfig()
    if not cfg.events:
        cfg.events = default_event_layout(cfg)
    signal, events = synthesize(cfg)
    sha = write_wav(out_dir / "recording.wav", signal, cfg.sample_rate)
    truth = {
        "sample_rate": cfg.sample_rate,
        "num_samples": int(signal.shape[0]),
        "seed": cfg.seed,
        "sha256": sha,
        "events": [asdict(e) for e in events],
    }
    (out_dir / "events_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
    generate_logs(cfg, events, out_dir)
    return truth
