"""按固定整数种子生成试验批次、循环段划分与处置代价表。

生成结果全部落在 data/raw 下，纯本地计算，无网络依赖。
异常电池的早期信号被刻意做成"轻微"量级，需要四项特征联合建模才能稳定区分。
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import config


def _linspace_jittered(rng: np.random.Generator, n: int) -> np.ndarray:
    """带抖动的单调采样时刻（单位 min），模拟台架不等长采样。"""
    grid = np.linspace(0.0, 1.0, n)
    jitter = rng.normal(0.0, 0.35 / n, size=n)
    grid = grid + jitter
    grid[0] = 0.0
    grid = np.sort(grid)
    grid = np.clip(grid, 0.0, 1.0)
    grid[-1] = 1.0
    return grid


def _linear_slope(x: np.ndarray, y: np.ndarray) -> float:
    if x.size < 2 or np.ptp(x) <= 0:
        return float("nan")
    return float(np.polyfit(x, y, 1)[0])


def _make_cc_charge(rng, t: np.ndarray, cc_short: float, c: int) -> dict:
    base_dur = 48.0 * (1.0 - 0.12 * c / (config.N_CYCLES - 1))
    dur = base_dur * (1.0 - cc_short)
    time = t * dur
    current = -3.0 * (1.0 + rng.normal(0.0, 0.010, size=t.size))
    soc = np.clip(t, 0.0, 1.0)
    voltage = (
        3.55
        + 0.55 * (1.0 - np.exp(-3.0 * soc))
        + 0.12 * soc
        + rng.normal(0.0, 0.0055, size=t.size)
    )
    temp = (
        25.0
        + 6.0 * (1.0 - np.exp(-2.5 * t))
        + rng.normal(0.0, 0.14, size=t.size)
    )
    return {"time_min": time, "voltage_v": voltage, "current_a": current, "temp_c": temp}


def _make_cv_charge(rng, t: np.ndarray, temp_extra: float, c: int) -> dict:
    base_dur = 36.0 * (1.0 - 0.05 * c / (config.N_CYCLES - 1))
    dur = base_dur * (1.0 + 0.5 * max(temp_extra, 0.0))
    time = t * dur
    current = -3.0 * np.exp(-2.6 * t) * (1.0 + rng.normal(0.0, 0.015, size=t.size))
    voltage = np.full(t.size, 4.20) + rng.normal(0.0, 0.005, size=t.size)
    temp = (
        29.0
        + 5.0 * np.exp(-1.8 * t)
        + temp_extra * np.exp(-1.8 * t)
        + rng.normal(0.0, 0.14, size=t.size)
    )
    return {"time_min": time, "voltage_v": voltage, "current_a": current, "temp_c": temp}


def _make_rest(rng, t: np.ndarray) -> dict:
    dur = 12.0
    time = t * dur
    current = np.zeros_like(t) + rng.normal(0.0, 0.002, size=t.size)
    voltage = 4.12 - 0.10 * t + rng.normal(0.0, 0.004, size=t.size)
    temp = 32.0 - 5.0 * t + rng.normal(0.0, 0.12, size=t.size)
    return {"time_min": time, "voltage_v": voltage, "current_a": current, "temp_c": temp}


def _make_discharge(rng, t: np.ndarray, plateau_drop: float, c: int,
                    cell_cap: float) -> dict:
    base_dur = 60.0 * cell_cap * (1.0 - 0.10 * c / (config.N_CYCLES - 1))
    dur = base_dur
    time = t * dur
    current = 3.0 * (1.0 + rng.normal(0.0, 0.010, size=t.size))
    voltage = (
        4.02
        - plateau_drop * t
        - 0.18 * np.exp(-4.0 * t)
        - 0.16 * np.clip((t - 0.82) / 0.18, 0.0, 1.0) ** 2
        + rng.normal(0.0, 0.0055, size=t.size)
    )
    temp = (
        27.0
        + 7.0 * (1.0 - np.exp(-2.0 * t))
        + rng.normal(0.0, 0.14, size=t.size)
    )
    return {"time_min": time, "voltage_v": voltage, "current_a": current, "temp_c": temp}


def generate(seed: int = config.SEED, n_cells: int = config.N_CELLS,
             n_cycles: int = config.N_CYCLES, out_dir=None) -> dict:
    """生成完整试验批次，返回数据清单与汇总表，并写入 data/raw。"""
    out_dir = config.RAW_DIR if out_dir is None else out_dir
    out_dir = config.Path(out_dir) if not isinstance(out_dir, config.Path) else out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(seed)
    n_anom = int(round(n_cells * config.ANOMALY_RATIO))
    labels = np.zeros(n_cells, dtype=int)
    labels[:n_anom] = 1
    rng.shuffle(labels)

    cell_ids = np.array([f"C{idx:03d}" for idx in range(1, n_cells + 1)])
    severities = np.where(
        labels == 1,
        rng.uniform(0.26, 0.72, size=n_cells),
        rng.uniform(0.0, 0.18, size=n_cells),
    )
    cap_baseline = rng.normal(1.0, 0.02, size=n_cells)
    fade_baseline = np.abs(rng.normal(0.0036, 0.0012, size=n_cells))
    plateau_bias = np.abs(rng.normal(0.026, 0.008, size=n_cells))
    cc_bias = rng.normal(0.0, 0.017, size=n_cells)
    temp_bias = rng.normal(0.0, 0.40, size=n_cells)

    pos_idx = np.where(labels == 1)[0]
    neg_idx = np.where(labels == 0)[0]
    confirmed = np.zeros(n_cells, dtype=bool)
    confirmed[pos_idx[: config.N_CONFIRMED_POS]] = True
    confirmed[neg_idx[: config.N_CONFIRMED_NEG]] = True

    # 确定性缺失窗口：用于验证缺失窗口固定回退规则。
    missing_lo = n_cycles - config.LATE_CYCLES
    missing_segments = {
        cell_ids[pos_idx[0]]: [(c, "discharge")
                               for c in range(missing_lo, n_cycles)],
        cell_ids[neg_idx[0]]: [(c, seg)
                               for c in range(missing_lo, n_cycles)
                               for seg in ("cc_charge", "cv_charge")],
    }

    segment_rows: list[dict] = []
    waveforms: dict[str, dict[tuple, dict]] = {}
    for i, cell_id in enumerate(cell_ids):
        cell_wave: dict[tuple, dict] = {}
        cell_cap = cap_baseline[i] * (1.0 - 0.12 * severities[i])
        cell_fade = fade_baseline[i] * (1.0 + 2.2 * severities[i])
        for c in range(n_cycles):
            cycle_factor = c / max(n_cycles - 1, 1)
            cycle_severity = severities[i] * (0.35 + 0.65 * cycle_factor)
            n_samples = int(rng.integers(150, 220))
            t = _linspace_jittered(rng, n_samples)
            plateau_drop = (
                plateau_bias[i] * (0.6 + 0.4 * cycle_factor)
                + 0.105 * cycle_severity
            )
            cc_short = 0.19 * cycle_severity + cc_bias[i] * (
                0.7 + 0.3 * cycle_factor)
            temp_extra = 2.1 * cycle_severity + temp_bias[i] * (
                0.7 + 0.3 * cycle_factor)
            builders = {
                "cc_charge": lambda: _make_cc_charge(rng, t, cc_short, c),
                "rest": lambda: _make_rest(rng, t),
                "discharge": lambda: _make_discharge(
                    rng, t, plateau_drop, c,
                    cell_cap * (1.0 - cell_fade * c),
                ),
                "cv_charge": lambda: _make_cv_charge(rng, t, temp_extra, c),
            }
            for seg in config.SEGMENTS:
                missing = (cell_id in missing_segments
                           and (c, seg) in missing_segments[cell_id])
                if missing:
                    continue
                wave = builders[seg]()
                cell_wave[(c, seg)] = wave
                segment_rows.append({
                    "batch_id": config.BATCH_ID,
                    "cell_id": cell_id,
                    "cycle": c,
                    "segment": seg,
                    "n_samples": wave["time_min"].size,
                    "duration_min": float(wave["time_min"][-1]),
                })
        waveforms[cell_id] = cell_wave

    cells_df = pd.DataFrame({
        "batch_id": config.BATCH_ID,
        "cell_id": cell_ids,
        "true_label": labels,
        "confirmed": confirmed.astype(int),
        "severity": np.round(severities, 6),
        "capacity_ah_nominal": np.round(cap_baseline, 6),
    })
    segments_df = pd.DataFrame(segment_rows)
    cost_df = pd.DataFrame([
        {"action_if_normal": "send_inspect", "outcome": "false_positive",
         "cost": config.COST_FP, "description": "正常电池误送检（误检）"},
        {"action_if_abnormal": "keep_service", "outcome": "false_negative",
         "cost": config.COST_FN, "description": "异常电池留服役（漏判）"},
        {"action_if_normal": "keep_service", "outcome": "true_negative", "cost": 0.0,
         "description": "正常电池继续服役"},
        {"action_if_abnormal": "send_inspect", "outcome": "true_positive", "cost": 0.0,
         "description": "异常电池送检观察"},
    ])

    np.savez_compressed(
        out_dir / "waveforms.npz",
        **{f"{cell_id}::{c}::{seg}": np.column_stack(
            [w["time_min"], w["voltage_v"], w["current_a"], w["temp_c"]]
        ) for cell_id, cell_wave in waveforms.items() for (c, seg), w in cell_wave.items()},
    )
    cells_df.to_csv(out_dir / "cells.csv", index=False)
    segments_df.to_csv(out_dir / "segments.csv", index=False)
    cost_df.to_csv(out_dir / "cost_table.csv", index=False)
    meta = {
        "seed": seed,
        "batch_id": config.BATCH_ID,
        "n_cells": n_cells,
        "n_cycles": n_cycles,
        "n_anomaly": int(labels.sum()),
        "n_confirmed": int(confirmed.sum()),
        "missing_segments": {k: v for k, v in missing_segments.items()},
        "cost_fp": config.COST_FP,
        "cost_fn": config.COST_FN,
    }
    with open(out_dir / "meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    return {"cells": cells_df, "segments": segments_df, "cost": cost_df,
            "waveforms": waveforms, "meta": meta}


def load_waveforms(path=None) -> dict[str, dict[tuple, np.ndarray]]:
    """从 npz 读取分循环分段采样序列。"""
    path = config.RAW_DIR / "waveforms.npz" if path is None else path
    with np.load(path) as data:
        out: dict[str, dict[tuple, np.ndarray]] = {}
        for key in data.files:
            cell_id, cycle, seg = key.split("::")
            out.setdefault(cell_id, {})[(int(cycle), seg)] = data[key]
    return out
