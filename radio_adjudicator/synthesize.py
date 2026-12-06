"""固定种子射电频谱合成样本生成器。

生成内容（全部本地、确定性）:
- spectrum.npz: freq_mhz / time_s / intensity 二维强度数组
- pointing.json: 逐采样时刻天线指向 (ra_deg, dec_deg)
- schedule.json: 观测时刻表块
- truth.json: 与强度数组分开保存的逐事件真值标注
- batch_meta.json: 批次元信息与配置版本/种子
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .paths import dump_json, load_json, resolve_path, sha256_file


def freq_axis(batch_cfg: dict[str, Any]) -> np.ndarray:
    spec = batch_cfg["freq_axis"]
    return np.linspace(spec["f_start_mhz"], spec["f_stop_mhz"], int(spec["n_channels"]))


def time_axis(batch_cfg: dict[str, Any]) -> np.ndarray:
    spec = batch_cfg["time_axis"]
    return np.arange(int(spec["n_frames"]), dtype=float) * float(spec["dt_s"]) + float(spec.get("t_start_s", 0.0))


def channel_width_mhz(freq_mhz: np.ndarray) -> float:
    return float(np.median(np.diff(freq_mhz)))


def freq_to_channel(freq_mhz: np.ndarray, f_mhz: float) -> float:
    return float((f_mhz - freq_mhz[0]) / channel_width_mhz(freq_mhz))


def smoothstep(x: np.ndarray | float) -> np.ndarray:
    x = np.clip(np.asarray(x, dtype=float), 0.0, 1.0)
    return 3.0 * x * x - 2.0 * x * x * x


def render_envelope(spec: dict[str, Any], n_frames: int) -> np.ndarray:
    """按形态规格生成长度 n_frames 的归一化时间包络（峰值约为 1，非负）。"""
    kind = spec.get("kind", "trapezoid")
    n = int(n_frames)
    u = np.linspace(0.0, 1.0, n)
    env = np.zeros(n, dtype=float)

    if kind == "trapezoid":
        rise_len = max(1, int(round(float(spec.get("rise_frac", 0.25)) * n)))
        decay_len = max(1, int(round(float(spec.get("decay_frac", 0.30)) * n)))
        plateau_start = rise_len
        plateau_end = n - decay_len
        if plateau_end < plateau_start:
            plateau_start, plateau_end = 0, n
        for i in range(n):
            if i < plateau_start:
                x = i / max(1, rise_len - 1)
                env[i] = float(smoothstep(x))
            elif i >= plateau_end:
                x = (i - plateau_end) / max(1, decay_len - 1)
                env[i] = 1.0 - float(smoothstep(x))
            else:
                env[i] = 1.0
        ripple_amp = float(spec.get("ripple_amp", 0.0))
        if ripple_amp > 0:
            period = max(2.0, float(spec.get("ripple_period_frames", 10.0)))
            env = env * (1.0 + ripple_amp * np.sin(2.0 * np.pi * np.arange(n) / period))

    elif kind == "multi_peak":
        base = float(spec.get("base_level", 0.2))
        width_frac = float(spec.get("peak_width_frac", 0.08))
        env[:] = base
        for peak in spec.get("peaks", []):
            pos = float(peak["pos_frac"])
            amp = float(peak.get("amp", 1.0))
            sigma = width_frac
            env += amp * np.exp(-0.5 * ((u - pos) / sigma) ** 2)
        env = env / max(float(env.max()), 1e-9)

    elif kind == "switching":
        period = max(2, int(spec.get("period_frames", 8)))
        duty = float(spec.get("duty", 0.5))
        phase = np.arange(n) % period
        env = (phase < period * duty).astype(float)
        smooth_frames = float(spec.get("edge_smooth_frames", 0.0))
        if smooth_frames > 0:
            radius = max(1, int(round(smooth_frames)))
            kernel = np.ones(2 * radius + 1) / (2 * radius + 1)
            env = np.convolve(env, kernel, mode="same")
            env = np.clip(env, 0.0, 1.0)

    elif kind == "single_gaussian":
        center = float(spec.get("center_frac", 0.4))
        width = float(spec.get("width_frac", 0.1))
        env = np.exp(-0.5 * ((u - center) / width) ** 2)

    else:  # 未知形态退化为平坦段
        env[:] = 1.0

    return np.clip(env, 0.0, None)


def build_pointing(batch_cfg: dict[str, Any], refs_doc: dict[str, Any], rng: np.random.Generator):
    """生成逐帧天线指向；时刻表块决定跟踪目标，deviation_events 叠加指向偏离。"""
    n_frames = int(batch_cfg["time_axis"]["n_frames"])
    sources = {s["source_id"]: s for s in refs_doc.get("sources", [])}
    ra = np.zeros(n_frames, dtype=float)
    dec = np.zeros(n_frames, dtype=float)
    track_noise = float(batch_cfg.get("pointing", {}).get("track_noise_deg", 0.03))

    blocks = sorted(batch_cfg.get("schedule", []), key=lambda b: int(b["start_frame"]))
    for t in range(n_frames):
        block = None
        for candidate in blocks:
            if int(candidate["start_frame"]) <= t <= int(candidate["end_frame"]):
                block = candidate
                break
        if block is None and blocks:
            block = blocks[0] if t < int(blocks[0]["start_frame"]) else blocks[-1]
        source = sources.get(block["target_source_id"]) if block else None
        if source is not None:
            ra[t] = float(source["ra_deg"]) + rng.normal(0.0, track_noise)
            dec[t] = float(source["dec_deg"]) + rng.normal(0.0, track_noise)
        else:
            ra[t] = 0.0
            dec[t] = 0.0

    deviations = batch_cfg.get("pointing", {}).get("deviation_events", [])
    dev_records = []
    for dev in deviations:
        t0 = int(dev["start_frame"])
        t1 = int(dev["end_frame"])
        offset = float(dev["offset_deg"])
        component = dev.get("component", "dec_deg")
        if component == "ra_deg":
            ra[t0 : t1 + 1] += offset
        else:
            dec[t0 : t1 + 1] += offset
        dev_records.append(
            {
                "start_frame": t0,
                "end_frame": t1,
                "offset_deg": offset,
                "component": component,
                "note": dev.get("note", ""),
            }
        )
    return ra, dec, dev_records


def _support_channels(fc_ch: float, sigma_ch: float, n_freq: int, level_frac: float = 0.1):
    """高斯频域剖面 >= level_frac 峰值的通道支撑范围。"""
    d_max = float(sigma_ch) * float(np.sqrt(2.0 * np.log(1.0 / level_frac)))
    f_lo = int(np.floor(max(0.0, fc_ch - d_max)))
    f_hi = int(np.ceil(min(n_freq - 1.0, fc_ch + d_max)))
    return f_lo, f_hi


def render_batch(batch_cfg: dict[str, Any], refs_doc: dict[str, Any]) -> dict[str, Any]:
    """渲染单个批次，返回强度数组、轴、指向、时刻表与真值事件。"""
    seed = int(batch_cfg.get("seed", 0))
    rng = np.random.default_rng(seed)
    freq_mhz = freq_axis(batch_cfg)
    time_s = time_axis(batch_cfg)
    n_freq = freq_mhz.size
    n_time = time_s.size
    df_mhz = channel_width_mhz(freq_mhz)

    noise_sigma = float(batch_cfg.get("noise_sigma", 1.0))
    dc_cfg = batch_cfg.get("dc_level_mhz", {"center": 100.0, "spread": 2.0})
    dc_center = float(dc_cfg.get("center", 100.0))
    dc_spread = float(dc_cfg.get("spread", 0.0))
    dc = dc_center + dc_spread * np.sin(2.0 * np.pi * np.arange(n_freq) / max(8.0, n_freq / 3.0))
    dc += rng.normal(0.0, dc_spread * 0.15, size=n_freq)

    drift_cfg = batch_cfg.get("slow_drift", {})
    drift_amp = float(drift_cfg.get("amplitude", 0.0))
    drift_period = float(drift_cfg.get("period_frames", n_time))
    freq_phase = float(drift_cfg.get("freq_phase", 0.0))
    tt = np.arange(n_time)[:, None]
    ff = np.arange(n_freq)[None, :]
    drift = drift_amp * np.sin(2.0 * np.pi * tt / drift_period + freq_phase * ff / max(1.0, n_freq))

    intensity = dc[None, :] + drift + rng.normal(0.0, noise_sigma, size=(n_time, n_freq))

    pointing_ra, pointing_dec, dev_records = build_pointing(batch_cfg, refs_doc, rng)
    sources = {s["source_id"]: s for s in refs_doc.get("sources", [])}

    truth_events: list[dict[str, Any]] = []
    for ev in batch_cfg.get("events", []):
        t0 = int(ev["start_frame"])
        t1 = int(ev["end_frame"])
        if t1 < t0 or t1 >= n_time or t0 < 0:
            raise ValueError(f"事件 {ev.get('event_id')} 时间帧范围越界: {t0}..{t1} / {n_time}")
        fc_mhz = float(ev["center_freq_mhz"])
        fc_ch = freq_to_channel(freq_mhz, fc_mhz)
        sigma_ch = float(ev["freq_sigma_channels"])
        amplitude = float(ev["amplitude"])

        freq_profile = amplitude * np.exp(-0.5 * ((np.arange(n_freq) - fc_ch) / sigma_ch) ** 2)
        env = render_envelope(ev.get("envelope", {"kind": "trapezoid"}), t1 - t0 + 1)
        intensity[t0 : t1 + 1, :] += env[:, None] * freq_profile[None, :]

        f_lo, f_hi = _support_channels(fc_ch, sigma_ch, n_freq)
        source = sources.get(ev.get("source_id")) if ev.get("source_id") else None
        offset_deg = ev.get("injected_pointing_offset_deg")
        if source is not None and offset_deg is None:
            mid = (t0 + t1) // 2
            offset_deg = float(
                np.hypot(pointing_ra[mid] - float(source["ra_deg"]), pointing_dec[mid] - float(source["dec_deg"]))
            )

        truth_events.append(
            {
                "event_id": ev["event_id"],
                "truth_label": ev["truth_label"],
                "scenario": ev.get("scenario", ""),
                "morphology_ref": ev.get("morphology_ref", ""),
                "source_id": ev.get("source_id"),
                "pointing_consistent": ev.get("pointing_consistent"),
                "injected_pointing_offset_deg": offset_deg,
                "start_frame": t0,
                "end_frame": t1,
                "start_time_s": float(time_s[t0]),
                "end_time_s": float(time_s[t1]),
                "duration_s": float((t1 - t0 + 1) * float(batch_cfg["time_axis"].get("dt_s", 1.0))),
                "center_freq_mhz": fc_mhz,
                "freq_channel_center": round(fc_ch, 3),
                "freq_sigma_channels": sigma_ch,
                "freq_channel_start": f_lo,
                "freq_channel_end": f_hi,
                "bandwidth_mhz_support": float((freq_mhz[f_hi] - freq_mhz[f_lo]) + df_mhz),
                "amplitude_peak": amplitude,
                "note": ev.get("note", ""),
            }
        )

    return {
        "batch_id": batch_cfg["batch_id"],
        "seed": seed,
        "freq_mhz": freq_mhz,
        "time_s": time_s,
        "intensity": intensity,
        "pointing_ra_deg": pointing_ra,
        "pointing_dec_deg": pointing_dec,
        "schedule": deepcopy(batch_cfg.get("schedule", [])),
        "pointing_deviations": dev_records,
        "truth_events": truth_events,
        "batch_cfg": batch_cfg,
    }


def generate_all(gen_config_path: str | Path, output_root: str | Path | None = None) -> list[Path]:
    """按生成配置生成全部批次并落盘，返回写入的批次目录列表。"""
    gen_cfg = load_json(gen_config_path)
    refs_path = resolve_path(gen_cfg.get("references_path"), "references/morphology_refs.json")
    refs_doc = load_json(refs_path)
    root = Path(output_root) if output_root else resolve_path(gen_cfg.get("output_root"), "data/batches")
    if not root.is_absolute():
        root = resolve_path(root, "data/batches")

    written: list[Path] = []
    for batch_cfg in gen_cfg["batches"]:
        batch = render_batch(batch_cfg, refs_doc)
        batch_dir = root / batch["batch_id"]
        batch_dir.mkdir(parents=True, exist_ok=True)

        np.savez_compressed(
            batch_dir / "spectrum.npz",
            freq_mhz=batch["freq_mhz"],
            time_s=batch["time_s"],
            intensity=batch["intensity"],
        )
        dump_json(
            batch_dir / "pointing.json",
            {
                "batch_id": batch["batch_id"],
                "axes": ["frame_index"],
                "ra_deg": [float(x) for x in batch["pointing_ra_deg"]],
                "dec_deg": [float(x) for x in batch["pointing_dec_deg"]],
                "deviation_events": batch["pointing_deviations"],
            },
        )
        dump_json(batch_dir / "schedule.json", {"batch_id": batch["batch_id"], "blocks": batch["schedule"]})
        dump_json(
            batch_dir / "truth.json",
            {
                "batch_id": batch["batch_id"],
                "generator_config_version": gen_cfg.get("config_version", ""),
                "seed": batch["seed"],
                "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "truth_separate_from_array": True,
                "events": batch["truth_events"],
            },
        )
        config_sha = sha256_file(gen_config_path)
        dump_json(
            batch_dir / "batch_meta.json",
            {
                "batch_id": batch["batch_id"],
                "night": batch_cfg.get("night", ""),
                "generator_config_version": gen_cfg.get("config_version", ""),
                "generator_config_sha256": config_sha,
                "seed": batch["seed"],
                "n_freq": int(batch["freq_mhz"].size),
                "n_frames": int(batch["time_s"].size),
                "dt_s": float(batch_cfg["time_axis"].get("dt_s", 1.0)),
                "freq_start_mhz": float(batch["freq_mhz"][0]),
                "freq_stop_mhz": float(batch["freq_mhz"][-1]),
                "intensity_file": "spectrum.npz",
                "truth_file": "truth.json",
            },
        )
        written.append(batch_dir)
        print(f"[generate] {batch['batch_id']}: {batch['intensity'].shape[0]} 帧 x {batch['intensity'].shape[1]} 通道, "
              f"{len(batch['truth_events'])} 个真值事件 -> {batch_dir}")
    return written
