"""固定种子合成样本生成器。

按批次配置注入：
- 已知谱峰（位置/峰高/宽度）到检测曲线序列；
- 本底噪声（曲线域 + 采样通道录音域，同一噪声谱形）；
- 泵脉冲（曲线窄尖峰 + 录音周期性阻尼脉冲/谐波）；
- 气泡声事件区间（曲线密集毛刺与随机尖峰 + 录音宽带爆发与气泡啁啾）。

所有随机数来自按 ``(seed, 通道, 用途)`` 派生的 ``numpy.random.Generator``，
输出文件不含时间戳，同一配置重复运行逐字节一致。
"""

from __future__ import annotations

import csv
import json
import wave
import zlib
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from scipy.signal import butter, sosfilt

from . import __version__
from .config import BatchConfig, load_batch_config


CURVE_HEADER = ["time_s", "value"]
PEAK_TRUTH_HEADER = [
    "batch_id", "channel", "peak_id", "true_t_s", "true_amplitude",
    "true_sigma_s", "true_width_baseline_s", "true_resolution_prev",
    "ideal_t_s", "ideal_height", "ideal_width_valley_s", "ideal_resolution_prev",
]
EVENT_TRUTH_HEADER = [
    "batch_id", "channel", "event_id", "start_s", "end_s", "duration_s",
    "curve_burst_std", "audio_level",
]


def _rng(seed: int, *tags: int) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence([int(seed), *tags]))


def _tag(text: str) -> int:
    """字符串标识 -> 稳定整数标签（不使用进程随机化的内置 hash）。"""

    return zlib.crc32(text.encode("utf-8")) & 0xFFFF


def write_csv(path: Path, header: list[str], rows: Iterable[list[Any]], float_fmt: str = "%.6f") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            rendered: list[Any] = []
            for value in row:
                if isinstance(value, (float, np.floating)):
                    rendered.append(float_fmt % float(value))
                elif isinstance(value, (np.integer,)):
                    rendered.append(int(value))
                elif value is None:
                    rendered.append("")
                else:
                    rendered.append(value)
            writer.writerow(rendered)


def write_wav(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    """写单声道 16-bit PCM WAV；``wave`` 不写入任何元数据时间戳。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(np.asarray(audio, dtype=np.float64), -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(pcm16.tobytes())


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """读取本工具写出的 PCM16 WAV，返回 float64 波形与采样率。"""

    with wave.open(str(path), "rb") as wav:
        sample_rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        frames = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError(f"仅支持 16-bit PCM WAV: {path} (sampwidth={width})")
    data = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, int(sample_rate)


def _colored_noise(rng: np.random.Generator, n: int, fs: int, level: float,
                   cutoff_ratio: float = 0.30, hum_hz: float = 50.0) -> np.ndarray:
    """低通着色噪声 + 轻微工频嗡嗡声，RMS 约等于 ``level``。"""

    white = rng.standard_normal(n)
    # cutoff_ratio 为相对于 Nyquist 的归一化截止频率（1.0 = fs/2）
    sos = butter(4, cutoff_ratio, btype="low", output="sos")
    colored = sosfilt(sos, white)
    colored = colored / (np.std(colored) + 1e-12) * level
    t = np.arange(n) / fs
    hum = 0.12 * level * np.sin(2.0 * np.pi * hum_hz * t + rng.uniform(0, 6.28))
    return colored + hum


def _bandpass_burst(rng: np.random.Generator, n: int, fs: int, level: float,
                    low_hz: float = 300.0, high_hz: float = 3200.0) -> np.ndarray:
    white = rng.standard_normal(n)
    sos = butter(4, [low_hz, min(high_hz, fs / 2 * 0.95)], btype="band",
                 output="sos", fs=fs)
    burst = sosfilt(sos, white)
    return burst / (np.std(burst) + 1e-12) * level


def _gaussian(t: np.ndarray, center: float, amplitude: float, sigma: float) -> np.ndarray:
    return amplitude * np.exp(-((t - center) ** 2) / (2.0 * sigma ** 2))


def build_curve(cfg: BatchConfig, channel: str, channel_index: int) -> tuple[np.ndarray, np.ndarray]:
    """生成某通道的检测曲线数值序列（含注入干扰）。"""

    fs = cfg.curve_fs
    n = int(round(cfg.duration_s * fs))
    t = np.arange(n, dtype=np.float64) / fs
    rng = _rng(cfg.seed, channel_index, 11)
    baseline_cfg = cfg.raw.get("baseline", {})
    offset = float(baseline_cfg.get("offset", 0.0))
    drift_amp = float(baseline_cfg.get("drift_amp", 0.0))
    drift_period = float(baseline_cfg.get("drift_period_s", 60.0))
    phase = float(baseline_cfg.get("phase", 0.0))
    y = np.full(n, offset, dtype=np.float64)
    if drift_amp:
        y += drift_amp * np.sin(2.0 * np.pi * t / drift_period + phase)

    for peak in cfg.peaks_for(channel):
        y += _gaussian(t, float(peak["t_s"]), float(peak["amplitude"]), float(peak["sigma_s"]))

    pump = cfg.raw.get("pump", {}) or {}
    if pump.get("enabled"):
        period = float(pump["period_s"])
        tk = float(pump.get("start_s", 0.0))
        end = float(pump.get("end_s", cfg.duration_s))
        while tk <= end + 1e-9:
            y += _gaussian(t, tk, float(pump["curve_amplitude"]), float(pump["curve_sigma_s"]))
            tk += period

    for event in cfg.events_for(channel):
        start = float(event["start_s"])
        end = float(event["end_s"])
        i0 = max(0, int(np.floor(start * fs)))
        i1 = min(n, int(np.ceil(end * fs)))
        if i1 <= i0:
            continue
        seg_t = t[i0:i1]
        u = np.clip((seg_t - start) / max(end - start, 1e-9), 0.0, 1.0)
        envelope = np.sin(np.pi * u) ** 0.7
        burst_rng = _rng(cfg.seed, channel_index, 21, _tag(str(event.get("id", "B"))))
        burst = burst_rng.standard_normal(i1 - i0) * float(event.get("curve_burst_std", 0.2))
        y[i0:i1] += burst * envelope
        spike_rng = _rng(cfg.seed, channel_index, 22, _tag(str(event["id"])))
        spike_count = int(event.get("curve_spike_count", 0))
        for _ in range(spike_count):
            center = spike_rng.uniform(start + 0.03, max(start + 0.04, end - 0.03))
            amplitude = spike_rng.uniform(0.5, 1.0) * float(event.get("curve_spike_amp", 0.5))
            sigma = spike_rng.uniform(0.03, 0.09)
            y += _gaussian(t, center, amplitude, sigma)

    bg_cfg = cfg.raw.get("background", {})
    bg_std = float(bg_cfg.get("curve_std", 0.02))
    noise_rng = _rng(cfg.seed, channel_index, 31)
    noise = noise_rng.standard_normal(n) * bg_std
    noise = sosfilt(butter(3, 0.35, btype="low", output="sos"), noise)
    noise = noise / (np.std(noise) + 1e-12) * bg_std
    y += noise
    return t, y


def build_audio(cfg: BatchConfig, channel: str, channel_index: int) -> np.ndarray:
    """生成某通道同步采样通道录音（含本底/泵脉冲/气泡声）。"""

    fs = cfg.audio_fs
    n = int(round(cfg.duration_s * fs))
    t = np.arange(n, dtype=np.float64) / fs
    bg_cfg = cfg.raw.get("background", {})
    bg_level = float(bg_cfg.get("audio_level", 0.05))
    audio = _colored_noise(_rng(cfg.seed, channel_index, 41), n, fs, bg_level)

    pump = cfg.raw.get("pump", {}) or {}
    if pump.get("enabled"):
        amp = float(pump["audio_amplitude"])
        carrier = float(pump.get("carrier_hz", 110.0))
        decay = float(pump.get("decay_s", 0.018))
        period = float(pump["period_s"])
        tk = float(pump.get("start_s", 0.0))
        end = float(pump.get("end_s", cfg.duration_s))
        pulse_rng = _rng(cfg.seed, channel_index, 42)
        while tk <= end + 1e-9:
            dt = t - tk
            gate = (dt >= 0.0) & (dt < 4.0 * decay + 0.02)
            pulse = np.zeros(n)
            pulse[gate] = np.exp(-dt[gate] / decay) * np.sin(
                2.0 * np.pi * carrier * dt[gate] + pulse_rng.uniform(0, 6.28)
            )
            thump = _gaussian(t, tk, amp * 0.9, 0.018)
            audio += amp * pulse + thump
            tk += period

    for event in cfg.events_for(channel):
        start = float(event["start_s"])
        end = float(event["end_s"])
        level = float(event.get("audio_level", 0.5))
        i0 = max(0, int(np.floor(start * fs)))
        i1 = min(n, int(np.ceil(end * fs)))
        if i1 > i0:
            seg_n = i1 - i0
            burst = _bandpass_burst(
                _rng(cfg.seed, channel_index, 51, _tag(str(event["id"]))),
                seg_n, fs, level,
            )
            seg_t = t[i0:i1]
            u = np.clip((seg_t - start) / max(end - start, 1e-9), 0.0, 1.0)
            envelope = np.sin(np.pi * u) ** 0.6
            audio[i0:i1] += burst * envelope
        blip_rng = _rng(cfg.seed, channel_index, 52, _tag(str(event["id"])))
        for _ in range(int(event.get("blip_count", 0))):
            center = blip_rng.uniform(start + 0.05, max(start + 0.06, end - 0.05))
            freq = blip_rng.uniform(350.0, 1900.0)
            width = blip_rng.uniform(0.05, 0.16)
            local = np.abs(t - center) < width
            audio[local] += (
                level * 0.7
                * np.exp(-((t[local] - center) / (width * 0.55)) ** 2)
                * np.sin(2.0 * np.pi * freq * (t[local] - center)
                         + blip_rng.uniform(0, 6.28))
            )
    return np.clip(audio, -0.98, 0.98)


def build_reference(cfg: BatchConfig) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """生成本批标称设备本底噪声参考片段（录音 + 曲线域参考序列）。"""

    ref = cfg.raw.get("noise_reference", {})
    ref_seed = int(ref.get("seed", cfg.seed + 777))
    ref_dur = float(ref.get("duration_s", 12.0))
    audio_fs = cfg.audio_fs
    curve_fs = cfg.curve_fs
    audio_n = int(round(ref_dur * audio_fs))
    curve_n = int(round(ref_dur * curve_fs))
    ref_audio = _colored_noise(
        _rng(ref_seed, 1), audio_n, audio_fs, float(ref.get("audio_level", 0.05))
    )
    curve_noise = _rng(ref_seed, 2).standard_normal(curve_n) * float(ref.get("curve_std", 0.02))
    curve_noise = sosfilt(butter(3, 0.35, btype="low", output="sos"), curve_noise)
    curve_noise = curve_noise / (np.std(curve_noise) + 1e-12) * float(ref.get("curve_std", 0.02))
    ref_t = np.arange(curve_n) / curve_fs
    return ref_audio, ref_t, curve_noise


def _ideal_curve(cfg: BatchConfig, channel: str) -> np.ndarray:
    """仅含基线与注入峰的理想曲线，用于真值几何度量。"""

    fs = cfg.curve_fs
    n = int(round(cfg.duration_s * fs))
    t = np.arange(n) / fs
    baseline_cfg = cfg.raw.get("baseline", {})
    y = np.full(n, float(baseline_cfg.get("offset", 0.0)))
    drift_amp = float(baseline_cfg.get("drift_amp", 0.0))
    if drift_amp:
        y += drift_amp * np.sin(
            2.0 * np.pi * t / float(baseline_cfg.get("drift_period_s", 60.0))
            + float(baseline_cfg.get("phase", 0.0))
        )
    for peak in cfg.peaks_for(channel):
        y += _gaussian(t, float(peak["t_s"]), float(peak["amplitude"]), float(peak["sigma_s"]))
    return y


def _truth_rows(cfg: BatchConfig) -> tuple[list[list[Any]], list[list[Any]]]:
    from .peaks import measure_peaks
    from .config import load_pipeline_config

    smooth_window_s = float(
        load_pipeline_config().section("curve").get("smooth_window_s", 0.40)
    )

    peak_rows: list[list[Any]] = []
    event_rows: list[list[Any]] = []
    for channel_index, channel in enumerate(cfg.channels):
        peaks = sorted(cfg.peaks_for(channel), key=lambda p: float(p["t_s"]))
        ideal_t = np.arange(int(round(cfg.duration_s * cfg.curve_fs))) / cfg.curve_fs
        ideal_y = _ideal_curve(cfg, channel)
        ideal_records = measure_peaks(
            ideal_t, ideal_y,
            smooth_window_s=smooth_window_s, polyorder=3,
            min_prominence_sigma=0.0, min_prominence_abs=0.01,
            min_height_abs=0.01, valley_prominence_frac=0.01,
            valley_search_s=8.0, baseline_level_frac=0.05,
            noise_sigma=0.0,
        )
        ideal_by_id: dict[str, dict[str, Any]] = {}
        for record in ideal_records:
            nearest = min(peaks, key=lambda p: abs(float(p["t_s"]) - record.time_s), default=None)
            if nearest is not None and abs(float(nearest["t_s"]) - record.time_s) < 0.5:
                ideal_by_id[str(nearest["id"])] = record.as_dict()
        for index, peak in enumerate(peaks):
            sigma = float(peak["sigma_s"])
            width_base = 4.0 * sigma
            resolution_prev = ""
            if index > 0:
                prev = peaks[index - 1]
                w_prev = 4.0 * float(prev["sigma_s"])
                resolution_prev = 2.0 * (float(peak["t_s"]) - float(prev["t_s"])) / (
                    width_base + w_prev
                )
            ideal = ideal_by_id.get(str(peak["id"]), {})
            peak_rows.append([
                cfg.batch_id, channel, peak["id"], float(peak["t_s"]),
                float(peak["amplitude"]), sigma, width_base, resolution_prev,
                ideal.get("time_s", ""), ideal.get("height", ""),
                ideal.get("width_valley_s", ""), ideal.get("resolution_prev", ""),
            ])
        for event in cfg.events_for(channel):
            start = float(event["start_s"])
            end = float(event["end_s"])
            event_rows.append([
                cfg.batch_id, channel, event["id"], start, end, end - start,
                float(event.get("curve_burst_std", 0.0)),
                float(event.get("audio_level", 0.0)),
            ])
    return peak_rows, event_rows


def generate_batch(config: str | Path | BatchConfig | dict[str, Any],
                   data_root: str | Path) -> Path:
    """生成一个完整批次目录，返回批次目录路径。"""

    if isinstance(config, BatchConfig):
        cfg = config
    elif isinstance(config, dict):
        cfg = BatchConfig(raw=config)
    else:
        cfg = load_batch_config(config)

    root = Path(data_root) / cfg.batch_id
    (root / "curves").mkdir(parents=True, exist_ok=True)
    (root / "audio").mkdir(parents=True, exist_ok=True)
    (root / "noise_ref").mkdir(parents=True, exist_ok=True)
    (root / "truth").mkdir(parents=True, exist_ok=True)

    with open(root / "batch.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump(cfg.raw, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    ref_audio, ref_t, ref_curve = build_reference(cfg)
    write_wav(root / "noise_ref" / "bg_reference.wav", ref_audio, cfg.audio_fs)
    write_csv(
        root / "noise_ref" / "bg_reference_curve.csv",
        [*CURVE_HEADER],
        [[float(tt), float(vv)] for tt, vv in zip(ref_t, ref_curve)],
    )

    for channel_index, channel in enumerate(cfg.channels):
        t_curve, curve = build_curve(cfg, channel, channel_index)
        write_csv(
            root / "curves" / f"{channel}.csv",
            CURVE_HEADER,
            [[float(tt), float(vv)] for tt, vv in zip(t_curve, curve)],
        )
        audio = build_audio(cfg, channel, channel_index)
        write_wav(root / "audio" / f"{channel}.wav", audio, cfg.audio_fs)

    peak_rows, event_rows = _truth_rows(cfg)
    write_csv(root / "truth" / "peaks_true.csv", PEAK_TRUTH_HEADER, peak_rows)
    write_csv(root / "truth" / "events_true.csv", EVENT_TRUTH_HEADER, event_rows)
    meta = {
        "batch_id": cfg.batch_id,
        "generator": "dairy_lab.synthetic",
        "generator_version": __version__,
        "seed": cfg.seed,
        "config_version": cfg.config_version,
        "channels": cfg.channels,
        "duration_s": cfg.duration_s,
        "curve_fs": cfg.curve_fs,
        "audio_fs": cfg.audio_fs,
        "peak_count": len(peak_rows),
        "event_count": len(event_rows),
    }
    with open(root / "truth" / "generation_meta.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return root


def hash_tree(root: str | Path) -> dict[str, str]:
    """对目录下所有文件计算相对路径 -> sha256，用于逐字节一致性核对。"""

    import hashlib

    root = Path(root)
    hashes: dict[str, str] = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        hashes[str(path.relative_to(root))] = digest.hexdigest()
    return hashes
