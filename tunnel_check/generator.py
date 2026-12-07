"""固定种子样本生成器：已知信道衰减、削波、脉冲干扰与气动噪声叠加，内嵌真值。

同一配置与种子下，波形、时延与真值完全可复现。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from . import dsp

CAPTURE_MARGIN_S = 0.5


def _delay_samples(spec: dict, cfg) -> int:
    """自检终端本地播放本地回采：固定基础时延加位置相关小偏移，
    保证同班次各终端绝对时间基准一致（气动噪声方可跨终端比对）。"""
    return int(2000 + round(spec["position_m"] * 0.5))


def _rng_for(seed: int, terminal_id: str) -> np.random.Generator:
    digest = hashlib.sha256(f"{seed}:{terminal_id}".encode("utf-8")).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "little"))


def default_scenario(cfg) -> list:
    """默认班次场景：覆盖正常、孤立凹陷、共模凹陷、削波、气动噪声、脉冲与复合故障。"""
    specs = [
        ("T01", 100.0, []),
        ("T02", 300.0, [{"type": "notch", "band": 1, "depth": 0.95}]),
        ("T03", 500.0, [{"type": "clip", "level": 0.30}]),
        ("T04", 700.0, [{"type": "aero"}]),
        ("T05", 900.0, [{"type": "notch", "band": 2, "depth": 0.95},
                          {"type": "clip", "level": 0.32}]),
        ("T06", 1100.0, [{"type": "aero"}]),
        ("T07", 1300.0, [{"type": "impulse", "count": 12, "amplitude": 0.8}]),
        ("T08", 1500.0, [{"type": "notch", "band": 3, "depth": 0.95}]),
        ("T09", 1700.0, [{"type": "notch", "band": 0, "depth": 0.95}]),
        ("T10", 1900.0, [{"type": "notch", "band": 0, "depth": 0.95}]),
        ("T11", 2100.0, []),
        ("T12", 2300.0, []),
    ]
    return [{"terminal_id": tid, "position_m": pos,
             "line_length_m": pos + 50.0, "faults": faults}
            for tid, pos, faults in specs]


def _channel_mag(freqs: np.ndarray) -> np.ndarray:
    """线路基础幅频：温和低通（无故障终端的公共信道）。"""
    return 1.0 / np.sqrt(1.0 + (freqs / 6000.0) ** 4)


def _apply_notch_mag(mag: np.ndarray, freqs: np.ndarray, f_lo: float, f_hi: float, depth: float):
    center = 0.5 * (f_lo + f_hi)
    width = (f_hi - f_lo) / 4.0
    dip = depth * np.exp(-0.5 * ((freqs - center) / width) ** 2)
    return mag * (1.0 - dip)


def _aero_burst(rng: np.random.Generator, n: int, fs: float, start_s: float, dur_s: float):
    """列车通过气动噪声：宽频带通噪声加缓起缓落包络，固定时间窗（多终端同时刻）。"""
    noise = rng.standard_normal(n)
    spec = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(n, 1.0 / fs)
    spec[(freqs < 200.0) | (freqs > 3500.0)] = 0.0
    burst = np.fft.irfft(spec, n)
    burst /= np.max(np.abs(burst)) + dsp.EPS
    env = np.zeros(n)
    i0, i1 = int(start_s * fs), min(n, int((start_s + dur_s) * fs))
    ramp = max(1, (i1 - i0) // 4)
    env[i0:i1] = 1.0
    env[i0:i0 + ramp] = np.linspace(0.0, 1.0, ramp)
    env[i1 - ramp:i1] = np.linspace(1.0, 0.0, ramp)
    return 0.70 * burst * env


def generate(out_dir, cfg, scenario=None) -> dict:
    """生成样本目录：send.npy、capture 文件、terminals.json、config.json、truth.json。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if scenario is None:
        scenario = default_scenario(cfg)
    fs = cfg.sample_rate
    send = dsp.sweep_reference(cfg)
    n_send = len(send)
    max_delay = max(_delay_samples(s, cfg) for s in scenario)
    n_cap = n_send + max_delay + int(CAPTURE_MARGIN_S * fs)
    n_cap += n_cap % 2  # 倒谱最小相位重构要求偶数长度
    freqs = np.fft.rfftfreq(n_cap, 1.0 / fs)
    aero_start_s = max_delay / fs + 0.5  # 多终端同一绝对时刻，且落在各自扫频段内
    np.save(out / "send.npy", send)
    cfg.save(out / "config.json")

    manifest, truth = [], {}
    for spec in scenario:
        tid = spec["terminal_id"]
        rng = _rng_for(cfg.seed, tid)
        delay = _delay_samples(spec, cfg)
        sig = np.zeros(n_cap)
        sig[delay:delay + n_send] = send
        mag = _channel_mag(freqs)
        for fault in spec["faults"]:
            if fault["type"] == "notch":
                band = cfg.bands[fault["band"]]
                mag = _apply_notch_mag(mag, freqs, band[0], band[1], fault["depth"])
        ch = dsp.minphase_from_mag(mag)
        sig = np.fft.irfft(np.fft.rfft(sig) * ch, n_cap)
        for fault in spec["faults"]:
            if fault["type"] == "aero":
                sig = sig + _aero_burst(rng, n_cap, fs, start_s=aero_start_s, dur_s=0.9)
            elif fault["type"] == "impulse":
                idx = rng.choice(np.arange(n_cap // 4, 3 * n_cap // 4),
                                 size=fault["count"], replace=False)
                sig[idx] += fault["amplitude"] * rng.choice([-1.0, 1.0], size=fault["count"])
        sig = sig + rng.standard_normal(n_cap) * (cfg.sweep_amplitude * 1e-4)
        for fault in spec["faults"]:
            if fault["type"] == "clip":
                level = fault["level"]
                sig = np.clip(sig, -level, level)
        cap_file = f"capture_{tid}.npz"
        np.savez(out / cap_file, data=sig, sample_rate=fs)
        manifest.append({
            "terminal_id": tid,
            "position_m": spec["position_m"],
            "line_length_m": spec["line_length_m"],
            "nominal_delay_samples": delay,
            "sample_rate": fs,
            "frame_length": cfg.frame_length,
            "frame_hop": cfg.frame_hop,
            "capture_file": cap_file,
        })
        truth[tid] = {"faults": [f["type"] for f in spec["faults"]],
                      "fault_detail": spec["faults"]}
    doc = {"config_hash": cfg.hash(), "send_file": "send.npy", "terminals": manifest}
    (out / "terminals.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"terminals": len(manifest), "out_dir": str(out)}
