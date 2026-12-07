"""等间隔重采样、分窗统计与四项特征提取。

重采样把任意长度的原始采样序列映射到固定长度（GRID_SIZE）的等间隔网格，
全部计算只使用确定性 NumPy 运算：同一输入重复运行结果逐位一致。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config


def resample_uniform(wave: np.ndarray, grid_size: int = config.GRID_SIZE) -> np.ndarray:
    """把 (time, voltage, current, temp) 序列重采样到等间隔时间网格。"""
    wave = np.asarray(wave, dtype=np.float64)
    order = np.argsort(wave[:, 0], kind="mergesort")
    wave = wave[order]
    time = wave[:, 0]
    _, unique_idx = np.unique(time, return_index=True)
    wave = wave[np.sort(unique_idx)]
    time = wave[:, 0]
    if time.size < 2:
        return np.full((grid_size, 4), np.nan, dtype=np.float64)
    grid = np.linspace(time[0], time[-1], grid_size)
    out = np.empty((grid_size, 4), dtype=np.float64)
    out[:, 0] = grid
    for col in range(1, 4):
        out[:, col] = np.interp(grid, time, wave[:, col])
    return out


def _slope(y: np.ndarray, x: np.ndarray | None = None) -> float:
    if y.size < 2:
        return float("nan")
    if x is None:
        x = np.arange(y.size, dtype=np.float64)
    if np.ptp(x) <= 0:
        return float("nan")
    return float(np.polyfit(x, y, 1)[0])


def _window_mask(grid: np.ndarray, lo: float, hi: float) -> np.ndarray:
    span = grid[-1] - grid[0]
    if span <= 0:
        return np.zeros_like(grid, dtype=bool)
    frac = (grid - grid[0]) / span
    return (frac >= lo) & (frac <= hi)


def plateau_slope(discharge_grid: np.ndarray) -> float:
    """放电中段（归一化时间 20%~70%）电压平台斜率。"""
    mask = _window_mask(discharge_grid[:, 0], *config.DISCHARGE_PLATEAU_WINDOW)
    if mask.sum() < 2:
        return float("nan")
    frac = (discharge_grid[mask, 0] - discharge_grid[mask, 0][0])
    return _slope(discharge_grid[mask, 1], frac)


def cc_duration_ratio(cc_grid: np.ndarray, cv_grid: np.ndarray) -> float:
    cc_dur = cc_grid[-1, 0] - cc_grid[0, 0]
    cv_dur = cv_grid[-1, 0] - cv_grid[0, 0]
    total = cc_dur + cv_dur
    if total <= 0:
        return float("nan")
    return float(cc_dur / total)


def charge_end_temp_rate(cv_grid: np.ndarray) -> float:
    """CV 充电段后 30% 的温度对时间（min）回归斜率。"""
    mask = _window_mask(cv_grid[:, 0], config.CV_LATE_WINDOW, 1.0)
    if mask.sum() < 2:
        return float("nan")
    return _slope(cv_grid[mask, 3], cv_grid[mask, 0])


def discharge_capacity(discharge_grid: np.ndarray) -> float:
    """梯形积分放电电流得到本次循环放电容量（A·min）。"""
    time = discharge_grid[:, 0]
    current = discharge_grid[:, 2]
    if time.size < 2:
        return float("nan")
    return float(np.trapezoid(current, time))


def extract_cell(cell_id: str, cell_wave: dict[tuple, np.ndarray],
                 n_cycles: int) -> dict:
    """对单块电池逐循环提取四项特征，并标注缺失窗口。"""
    per_cycle: dict[int, dict] = {}
    missing_notes: list[str] = []
    for cycle in range(n_cycles):
        row: dict[str, float] = {}
        if (cycle, "discharge") in cell_wave:
            dis = resample_uniform(cell_wave[(cycle, "discharge")])
            row["f_plateau_slope"] = plateau_slope(dis)
            row["capacity"] = discharge_capacity(dis)
        else:
            row["f_plateau_slope"] = float("nan")
            row["capacity"] = float("nan")
            missing_notes.append(f"cycle{cycle}:discharge")
        if (cycle, "cc_charge") in cell_wave and (cycle, "cv_charge") in cell_wave:
            cc = resample_uniform(cell_wave[(cycle, "cc_charge")])
            cv = resample_uniform(cell_wave[(cycle, "cv_charge")])
            row["f_cc_duration_ratio"] = cc_duration_ratio(cc, cv)
            row["f_charge_end_temp_rate"] = charge_end_temp_rate(cv)
        else:
            row["f_cc_duration_ratio"] = float("nan")
            row["f_charge_end_temp_rate"] = float("nan")
            for seg in ("cc_charge", "cv_charge"):
                if (cycle, seg) not in cell_wave:
                    missing_notes.append(f"cycle{cycle}:{seg}")
        per_cycle[cycle] = row

    late = list(range(max(0, n_cycles - config.LATE_CYCLES), n_cycles))

    def late_mean(name: str) -> float:
        vals = np.array([per_cycle[c][name] for c in late], dtype=np.float64)
        vals = vals[~np.isnan(vals)]
        return float(vals.mean()) if vals.size else float("nan")

    capacities, cap_cycles = [], []
    for cycle in range(n_cycles):
        cap = per_cycle[cycle]["capacity"]
        if not np.isnan(cap):
            capacities.append(cap)
            cap_cycles.append(cycle)
    if len(capacities) >= 3 and np.ptp(cap_cycles) > 0:
        cap = np.array(capacities, dtype=np.float64)
        fade_slope = _slope(cap, np.array(cap_cycles, dtype=np.float64))
        fade_rate = float(fade_slope / cap.mean()) if cap.mean() != 0 else float("nan")
    else:
        fade_rate = float("nan")

    return {
        "cell_id": cell_id,
        "f_plateau_slope": late_mean("f_plateau_slope"),
        "f_cc_duration_ratio": late_mean("f_cc_duration_ratio"),
        "f_charge_end_temp_rate": late_mean("f_charge_end_temp_rate"),
        "f_capacity_fade_rate": fade_rate,
        "missing_windows": ";".join(missing_notes),
    }


def apply_fallback(features_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """批次内固定回退：缺失值 -> 列中位数；整列缺失 -> 0.0。

    列顺序固定为 config.FEATURE_NAMES，重复执行结果一致。
    """
    out = features_df.copy()
    flags = pd.DataFrame({"cell_id": out["cell_id"]})
    for name in config.FEATURE_NAMES:
        col = out[name].to_numpy(dtype=np.float64)
        nan_mask = np.isnan(col)
        fill_value = 0.0
        if not nan_mask.all():
            fill_value = float(np.median(col[~nan_mask]))
        out.loc[nan_mask, name] = fill_value
        flags[f"{name}_fallback"] = nan_mask.astype(int)
        flags[f"{name}_fill_value"] = fill_value
    out = out[["cell_id", *config.FEATURE_NAMES, "missing_windows"]]
    return out, flags


def build_feature_table(waveforms: dict, n_cycles: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = [extract_cell(cell_id, wave, n_cycles) for cell_id, wave in waveforms.items()]
    raw = pd.DataFrame(rows).sort_values("cell_id", kind="mergesort").reset_index(drop=True)
    filled, flags = apply_fallback(raw)
    return filled, flags
