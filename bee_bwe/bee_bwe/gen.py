"""固定种子确定性蜂箱声景生成器。

三个场景各自产出**成对**的窄带（8kHz / 16-bit / mono）与宽带参考
（16kHz / 16-bit / mono）PCM，以及含事件区间与合成参数的真值 JSON：

* ``stable_hum`` 稳定嗡鸣：低频谐波栈 + 缓慢调幅，高频带能量极低；
* ``nest_building`` 正常筑巢：较柔的低频嗡鸣 + 种子化筑巢摩擦噪声事件；
* ``swarm_pulse`` 含短促振翅脉冲：背景嗡鸣 + 多个明亮高次谐波脉冲
  （能量延伸到 5–7.5kHz，NB 经 3.4kHz 抗混叠低通 + 2 倍抽取后丢失
  高次谐波，仅保留低次谐波供外推）。

所有随机量来自 ``np.random.default_rng(整数种子)``，所有输出量化路径
固定，JSON 键排序且不含时间戳，因此重跑产物逐字节一致。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import __version__
from .pcm import sha256_file, write_pcm_wav

SR_NB = 8000
SR_WB = 16000
NB_CUTOFF_HZ = 3400.0
DEFAULT_SEED = 20261207
DEFAULT_DURATION_S = 8.0

SCENE_STABLE_HUM = "stable_hum"
SCENE_NEST_BUILDING = "nest_building"
SCENE_SWARM_PULSE = "swarm_pulse"
SCENES = (SCENE_STABLE_HUM, SCENE_NEST_BUILDING, SCENE_SWARM_PULSE)
SCENE_TITLES = {
    SCENE_STABLE_HUM: "稳定嗡鸣（持续低频，高频缺失）",
    SCENE_NEST_BUILDING: "正常筑巢（低频嗡鸣 + 摩擦噪声）",
    SCENE_SWARM_PULSE: "含短促振翅脉冲（分蜂前异常振翅）",
}


def default_frame_config() -> dict[str, Any]:
    """生成器与流水线共用的默认分帧/频带/阈值配置。"""
    return {
        "frame_length": 800,
        "frame_shift": 400,
        "window": "sqrt_periodic_hann",
        "output_sample_rate": SR_WB,
        "frequency_scale_hz": 10,
        "bands": {
            "low": {
                "id": "low_anchor_0_3400hz",
                "lo_hz": 0,
                "hi_hz": 3400,
                "role": "observed_narrowband_anchor",
            },
            "high": {
                "id": "high_extended_3400_7600hz",
                "lo_hz": 3400,
                "hi_hz": 7600,
                "role": "extrapolated_wideband_target",
            },
        },
        "harmonic": {
            "min_f0_hz": 80,
            "max_f0_hz": 400,
            "peak_prominence_db": 6.0,
            "peak_floor_margin_db": 8.0,
            "peak_prom_window_hz": 240,
            "harmonic_tolerance_ticks": 1.5,
            "min_matched_harmonics": 3,
            "max_peaks": 32,
            "envelope_smooth_bins": 31,
            "default_slope_db_per_khz": -6.0,
        "default_rolloff_exponent": -1.3,
            "extrap_amp_ceiling_factor": 4.0,
            "line_kernel_halfwidth_bins": 2,
        },
        "phase": {"rule": "weighted_peak_linear_continuation"},
        "energy_budget": {"low_conservation_max_rel": 0.02},
        "confidence": {
            "low_threshold": 0.60,
            "gain_ratio_ceiling": 0.18,
            "gain_ratio_floor": 0.005,
            "gain_outlier_z": 3.5,
            "harmonic_score_min": 0.45,
            "rolloff_exponent_range": [-4.0, 0.5],
        },
        "reference": {
            "sd_max_db": 8.0,
            "band_energy_diff_max_db": 6.0,
            "wb_missing_high_ratio_db": -30.0,
            "lsd_floor_db": -55.0,
            "sd_eval_lo_hz": 20,
            "sd_eval_hi_hz": 7600,
        },
    }


def deterministic_json_dump(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def windowed_sinc_lowpass(x: np.ndarray, sample_rate: int, cutoff_hz: float, taps: int = 129) -> np.ndarray:
    """Hamming 加窗 sinc 低通（确定性 FIR，``mode='same'`` 对齐）。"""
    if taps % 2 == 0:
        taps += 1
    center = (taps - 1) / 2.0
    k = np.arange(taps, dtype=np.float64) - center
    fc = cutoff_hz / sample_rate
    kernel = 2.0 * fc * np.sinc(2.0 * fc * k)
    kernel = kernel * np.hamming(taps)
    kernel /= kernel.sum()
    return np.convolve(x, kernel, mode="same")


def harmonic_stack(
    n_samples: int,
    sample_rate: int,
    f0_hz: float,
    amplitudes: np.ndarray,
    *,
    phase_offsets: np.ndarray | None = None,
    f0_curve: np.ndarray | None = None,
) -> np.ndarray:
    """叠加谐波余弦；可给逐采样基频曲线（相位积分，确定性）。"""
    if f0_curve is None:
        t = np.arange(n_samples, dtype=np.float64) / sample_rate
        base_phase = 2.0 * np.pi * f0_hz * t
    else:
        curve = np.asarray(f0_curve, dtype=np.float64)
        base_phase = 2.0 * np.pi * np.cumsum(curve) / sample_rate
    signal = np.zeros(n_samples, dtype=np.float64)
    offsets = phase_offsets if phase_offsets is not None else np.zeros(len(amplitudes))
    for order, amplitude in enumerate(amplitudes, start=1):
        if amplitude == 0.0:
            continue
        signal += float(amplitude) * np.cos(order * base_phase + float(offsets[order - 1]))
    return signal


def shaped_noise(
    rng: np.random.Generator,
    n_samples: int,
    sample_rate: int,
    cutoff_hz: float,
    *,
    highpass_hz: float = 0.0,
) -> np.ndarray:
    noise = rng.standard_normal(n_samples)
    low = windowed_sinc_lowpass(noise, sample_rate, cutoff_hz, taps=129)
    if highpass_hz > 0.0:
        low_below = windowed_sinc_lowpass(noise, sample_rate, highpass_hz, taps=129)
        return low - low_below
    return low


def pulse_envelope(n_samples: int, sample_rate: int, duration_s: float, attack_s: float = 0.008) -> np.ndarray:
    u = np.arange(n_samples, dtype=np.float64) / sample_rate
    decay_tau = max(duration_s / 3.2, attack_s * 2.0)
    attack = np.clip(u / max(attack_s, 1e-6), 0.0, 1.0)
    decay = np.exp(-np.maximum(0.0, u - attack_s) / decay_tau)
    return attack * decay


def _scene_stable_hum(rng: np.random.Generator, n: int, seed: int) -> tuple[np.ndarray, dict[str, Any]]:
    t = np.arange(n, dtype=np.float64) / SR_WB
    f0 = 120.0
    vibrato = 1.2 * np.sin(2.0 * np.pi * 0.11 * t + 0.7)
    f0_curve = f0 + vibrato
    orders = np.arange(1, 49)
    amplitudes = 0.18 * orders ** (-2.0)
    hum = harmonic_stack(n, SR_WB, f0, amplitudes, f0_curve=f0_curve)
    am = 0.90 + 0.10 * np.sin(2.0 * np.pi * 0.6 * t + 0.2)
    hum *= am
    noise = shaped_noise(rng, n, SR_WB, 1800.0) * 0.012
    signal = hum + noise
    truth = {
        "scene": SCENE_STABLE_HUM,
        "scene_title": SCENE_TITLES[SCENE_STABLE_HUM],
        "seed": seed,
        "sample_rate_wb": SR_WB,
        "sample_rate_nb": SR_NB,
        "duration_s": n / SR_WB,
        "synthesis": {
            "f0_hz": f0,
            "vibrato_depth_hz": 1.2,
            "vibrato_rate_hz": 0.11,
            "harmonic_orders": int(len(orders)),
            "amplitude_profile": "A_n = 0.18 * n^-2.0（陡峭滚降，3.4kHz 以上能量极低）",
            "amplitude_modulation": "0.90 + 0.10*sin(2pi*0.6t+0.2)",
            "noise_lowpass_hz": 1800.0,
            "noise_gain": 0.012,
            "nb_lowpass_cutoff_hz": NB_CUTOFF_HZ,
            "nb_decimation": 2,
        },
        "events": [],
        "wing_pulse_intervals_s": [],
    }
    return signal, truth


def _scene_nest_building(rng: np.random.Generator, n: int, seed: int) -> tuple[np.ndarray, dict[str, Any]]:
    t = np.arange(n, dtype=np.float64) / SR_WB
    f0 = 180.0
    orders = np.arange(1, 41)
    amplitudes = 0.10 * orders ** (-1.50)
    hum = harmonic_stack(n, SR_WB, f0, amplitudes)
    hum *= 0.88 + 0.12 * np.sin(2.0 * np.pi * 0.43 * t + 1.1)
    bed_noise = shaped_noise(rng, n, SR_WB, 1200.0) * 0.020
    signal = hum + bed_noise

    event_count = 16
    base_positions = np.linspace(0.45, 7.35, event_count)
    starts = np.sort(base_positions + rng.uniform(-0.16, 0.16, size=event_count))
    events: list[dict[str, Any]] = []
    for idx, start_s in enumerate(starts):
        duration_s = float(rng.uniform(0.12, 0.45))
        gain = float(rng.uniform(0.10, 0.22))
        start_sample = int(round(start_s * SR_WB))
        length = int(round(duration_s * SR_WB))
        end_sample = min(n, start_sample + length)
        local_n = end_sample - start_sample
        if local_n <= 0:
            continue
        rustle = shaped_noise(rng, local_n, SR_WB, 4800.0, highpass_hz=300.0)
        rustle /= max(np.std(rustle), 1e-9)
        envelope = pulse_envelope(local_n, SR_WB, duration_s, attack_s=0.006)
        signal[start_sample:end_sample] += gain * rustle * envelope
        events.append(
            {
                "event_index": idx,
                "kind": "nest_rustle",
                "start_s": round(start_sample / SR_WB, 6),
                "end_s": round(end_sample / SR_WB, 6),
                "duration_s": round(duration_s, 6),
                "gain": round(gain, 6),
                "bandpass_hz": [300, 4800],
            }
        )
    truth = {
        "scene": SCENE_NEST_BUILDING,
        "scene_title": SCENE_TITLES[SCENE_NEST_BUILDING],
        "seed": seed,
        "sample_rate_wb": SR_WB,
        "sample_rate_nb": SR_NB,
        "duration_s": n / SR_WB,
        "synthesis": {
            "f0_hz": f0,
            "harmonic_orders": int(len(orders)),
            "amplitude_profile": "A_n = 0.10 * n^-1.50",
            "rustle_event_count": len(events),
            "rustle_bandpass_hz": [300, 4800],
            "nb_lowpass_cutoff_hz": NB_CUTOFF_HZ,
            "nb_decimation": 2,
        },
        "events": events,
        "wing_pulse_intervals_s": [],
    }
    return signal, truth


def _scene_swarm_pulse(rng: np.random.Generator, n: int, seed: int) -> tuple[np.ndarray, dict[str, Any]]:
    t = np.arange(n, dtype=np.float64) / SR_WB
    f0_bed = 120.0
    bed_orders = np.arange(1, 41)
    bed_amps = 0.10 * bed_orders ** (-1.50)
    bed = harmonic_stack(n, SR_WB, f0_bed, bed_amps)
    bed *= 0.9 + 0.1 * np.sin(2.0 * np.pi * 0.5 * t + 0.4)
    signal = bed + shaped_noise(rng, n, SR_WB, 1600.0) * 0.010

    pulse_count = 12
    base_positions = np.linspace(0.6, 7.2, pulse_count)
    starts = np.sort(base_positions + rng.uniform(-0.12, 0.12, size=pulse_count))
    f0_choices = np.array([220, 240, 260], dtype=np.int64)
    intervals: list[list[float]] = []
    events: list[dict[str, Any]] = []
    for idx, start_s in enumerate(starts):
        f0_pulse = int(f0_choices[int(rng.integers(0, len(f0_choices)))])
        duration_s = float(rng.uniform(0.09, 0.20))
        amplitude_scale = float(rng.uniform(0.09, 0.13))
        start_sample = int(round(start_s * SR_WB))
        length = int(round(duration_s * SR_WB))
        end_sample = min(n, start_sample + length)
        local_n = end_sample - start_sample
        if local_n <= 0:
            continue
        max_order = min(30, int(np.floor(7500.0 / f0_pulse)))
        orders = np.arange(1, max_order + 1)
        freqs = orders * f0_pulse
        profile = orders ** (-0.70) * (
            1.0 + 0.9 * np.exp(-((freqs - 5400.0) / 1100.0) ** 2)
        )
        amplitudes = amplitude_scale * profile
        pulse = harmonic_stack(local_n, SR_WB, float(f0_pulse), amplitudes)
        envelope = pulse_envelope(local_n, SR_WB, duration_s, attack_s=0.008)
        signal[start_sample:end_sample] += pulse * envelope
        interval = [round(start_sample / SR_WB, 6), round(end_sample / SR_WB, 6)]
        intervals.append(interval)
        events.append(
            {
                "event_index": idx,
                "kind": "wing_pulse",
                "start_s": interval[0],
                "end_s": interval[1],
                "duration_s": round(duration_s, 6),
                "f0_hz": f0_pulse,
                "amplitude_scale": amplitude_scale,
                "harmonic_orders": int(max_order),
                "amplitude_profile": "A_n = scale * n^-0.70 * (1 + 0.9*exp(-((n f0 - 5400)/1100)^2))",
            }
        )
    truth = {
        "scene": SCENE_SWARM_PULSE,
        "scene_title": SCENE_TITLES[SCENE_SWARM_PULSE],
        "seed": seed,
        "sample_rate_wb": SR_WB,
        "sample_rate_nb": SR_NB,
        "duration_s": n / SR_WB,
        "synthesis": {
            "background_f0_hz": f0_bed,
            "pulse_count": len(events),
            "pulse_f0_choices_hz": [220, 240, 260],
            "pulse_duration_range_s": [0.09, 0.20],
            "nb_lowpass_cutoff_hz": NB_CUTOFF_HZ,
            "nb_decimation": 2,
        },
        "events": events,
        "wing_pulse_intervals_s": intervals,
    }
    return signal, truth


SCENE_RENDERERS: dict[str, Callable[[np.random.Generator, int, int], tuple[np.ndarray, dict[str, Any]]]] = {
    SCENE_STABLE_HUM: _scene_stable_hum,
    SCENE_NEST_BUILDING: _scene_nest_building,
    SCENE_SWARM_PULSE: _scene_swarm_pulse,
}


@dataclass
class GeneratedDataset:
    dataset_dir: Path
    manifest_path: Path
    meta_path: Path
    checksums: dict[str, str]
    recordings: list[dict[str, Any]]


def render_scene(scene: str, seed: int, duration_s: float = DEFAULT_DURATION_S) -> tuple[np.ndarray, np.ndarray, dict[str, Any], float]:
    """渲染单个场景，返回 ``(wb_float, nb_float, truth, final_level_gain)``。"""
    if scene not in SCENE_RENDERERS:
        raise ValueError(f"未知场景 {scene!r}，可选 {SCENES}")
    n_wb = int(round(duration_s * SR_WB))
    scene_index = SCENES.index(scene)
    rng = np.random.default_rng(int(seed) * 1000 + scene_index * 97 + 17)
    wb, truth = SCENE_RENDERERS[scene](rng, n_wb, int(seed))

    peak = float(np.max(np.abs(wb))) if wb.size else 0.0
    level_gain = 1.0
    if peak > 0.95:
        level_gain = 0.95 / peak
        wb = wb * level_gain
    truth["final_level_gain"] = level_gain
    truth["wb_peak_before_quantize"] = peak

    nb_filtered = windowed_sinc_lowpass(wb, SR_WB, NB_CUTOFF_HZ, taps=129)
    nb = nb_filtered[::2]
    expected_nb = int(round(duration_s * SR_NB))
    if nb.shape[0] != expected_nb:
        nb = nb[:expected_nb]
    return wb, nb, truth, level_gain


def generate_dataset(
    out_root: str | Path,
    seed: int = DEFAULT_SEED,
    scenes: tuple[str, ...] = SCENES,
    duration_s: float = DEFAULT_DURATION_S,
    dataset_id: str | None = None,
) -> GeneratedDataset:
    """在 ``out_root/<dataset_id>`` 下生成完整数据集与 manifest。"""
    out_root = Path(out_root)
    dataset_id = dataset_id or f"bee_seed{int(seed)}"
    dataset_dir = out_root / dataset_id
    audio_dir = dataset_dir / "audio"
    truth_dir = dataset_dir / "truth"
    audio_dir.mkdir(parents=True, exist_ok=True)
    truth_dir.mkdir(parents=True, exist_ok=True)

    frame_config = default_frame_config()
    manifest_recordings: list[dict[str, Any]] = []
    meta_recordings: list[dict[str, Any]] = []
    checksums: dict[str, str] = {}

    for scene in scenes:
        recording_id = scene
        wb, nb, truth, _level = render_scene(scene, seed, duration_s)
        nb_name = f"{recording_id}_nb8k_i16_mono.wav"
        wb_name = f"{recording_id}_wb16k_i16_mono.wav"
        truth_name = f"{recording_id}.truth.json"
        nb_path = audio_dir / nb_name
        wb_path = audio_dir / wb_name
        truth_path = truth_dir / truth_name

        write_pcm_wav(nb_path, nb, SR_NB, bits=16, channels=1)
        write_pcm_wav(wb_path, wb, SR_WB, bits=16, channels=1)
        truth_path.write_bytes(deterministic_json_dump(truth))

        nb_digest = sha256_file(nb_path)
        wb_digest = sha256_file(wb_path)
        truth_digest = sha256_file(truth_path)
        checksums[f"audio/{nb_name}"] = nb_digest
        checksums[f"audio/{wb_name}"] = wb_digest
        checksums[f"truth/{truth_name}"] = truth_digest

        description = (
            f"固定种子 {seed} 本地生成；场景={SCENE_TITLES[scene]}；"
            f"窄带 8000Hz/16bit/mono，由 16kHz 宽带合成信号经 "
            f"{NB_CUTOFF_HZ:.0f}Hz FIR 低通与 2 倍抽取得到；"
            f"真值元数据 truth/{truth_name}"
        )
        manifest_recordings.append(
            {
                "recording_id": recording_id,
                "source_path": f"audio/{nb_name}",
                "source_description": description,
                "sample_rate": SR_NB,
                "sample_width_bits": 16,
                "channels": 1,
                "reference_path": f"audio/{wb_name}",
                "reference_sample_rate": SR_WB,
                "reference_sample_width_bits": 16,
                "truth_metadata": f"truth/{truth_name}",
                "scene": scene,
                "seed": int(seed),
            }
        )
        meta_recordings.append(
            {
                "recording_id": recording_id,
                "scene": scene,
                "nb_file": f"audio/{nb_name}",
                "wb_reference_file": f"audio/{wb_name}",
                "truth_file": f"truth/{truth_name}",
                "nb_sha256": nb_digest,
                "wb_sha256": wb_digest,
                "truth_sha256": truth_digest,
                "nb_samples": int(nb.shape[0]),
                "wb_samples": int(wb.shape[0]),
            }
        )

    manifest = {
        "schema_version": "1.0",
        "tool": "bee-bwe-evidence",
        "generator_version": __version__,
        "dataset_id": dataset_id,
        "seed": int(seed),
        "duration_s": duration_s,
        "frame_config": frame_config,
        "recordings": manifest_recordings,
    }
    manifest_path = dataset_dir / "manifest.json"
    manifest_path.write_bytes(deterministic_json_dump(manifest))
    checksums["manifest.json"] = sha256_file(manifest_path)

    meta = {
        "tool": "bee-bwe-evidence",
        "generator_version": __version__,
        "dataset_id": dataset_id,
        "seed": int(seed),
        "duration_s": duration_s,
        "scenes": list(scenes),
        "sample_rates": {"narrowband_hz": SR_NB, "wideband_reference_hz": SR_WB},
        "determinism": "PCG64(seed-derived integer seeds) + fixed quantize + sorted JSON; no wall-clock fields",
        "recordings": meta_recordings,
        "all_file_sha256": checksums,
    }
    meta_path = dataset_dir / "dataset_meta.json"
    meta_path.write_bytes(deterministic_json_dump(meta))
    checksums["dataset_meta.json"] = sha256_file(meta_path)

    return GeneratedDataset(
        dataset_dir=dataset_dir,
        manifest_path=manifest_path,
        meta_path=meta_path,
        checksums=checksums,
        recordings=meta_recordings,
    )


def dataset_file_bytes(dataset_dir: str | Path) -> dict[str, bytes]:
    """读取数据集目录内全部产物字节（用于逐字节重跑比对）。"""
    root = Path(dataset_dir)
    result: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[str(path.relative_to(root))] = path.read_bytes()
    return result
