"""逐终端逐层级事件总量重建（业务要求 2）。

合成方法（样本量加权的分层扩张）：
- 每个覆盖窗口 w 内观测到 k_w 个事件，终端实际执行的有效采样率
  ``r_eff_w = 配置采样率 sample_rate * 终端电量策略占空比 report_duty``；
- 窗口扩张估计 ``e_w = k_w / r_eff_w``，窗口内抽样波动方差（二项抽样 plug-in）
  ``v_w = k_w * (1 - r_eff_w) / r_eff_w**2``；
- 按样本量加权合成：总样本 K = Σ k_w，每个样本在窗口 w 代表 1/r_eff_w 个真实事件，
  故 ``N_hat = K * Σ_w (k_w/K) * (1/r_eff_w) = Σ_w k_w/r_eff_w``；
- 置信区间由各窗口波动独立合成 ``se = sqrt(Σ v_w)``，取配置 z 分位；
- 整层全采（所有窗口 r_eff=1）时 v_w=0、N_hat=K，估计退化为精确计数。
"""
from __future__ import annotations

import math
from typing import Any

from . import config as C
from .inputs import Dataset


def task_window_rate_info(ds: Dataset, task_id: str) -> list[dict[str, Any]]:
    term = ds.terminals[task_id.split(":", 1)[0]]
    duty = float(term["report_duty"])
    info = []
    for w in ds.windows_of(task_id):
        rate_cfg = float(w["sample_rate"])
        rate_eff = min(1.0, rate_cfg * duty)
        info.append({"window_seq": w["window_seq"], "start_min": w["window_start_min"],
                     "end_min": w["window_end_min"], "start_ts": w["window_start_ts"],
                     "end_ts": w["window_end_ts"], "rate_config": rate_cfg,
                     "report_duty": duty, "rate_effective": rate_eff,
                     "load_units": w["load_units"]})
    return info


def reconstruct_task(ds: Dataset, task_id: str,
                     counts: dict[tuple[str, int], int],
                     z: float = C.Z99) -> dict[str, Any]:
    tid, level = task_id.split(":", 1)
    win_info = task_window_rate_info(ds, task_id)
    windows = []
    total_k = 0
    estimate = 0.0
    variance = 0.0
    all_full = True
    for w in win_info:
        seq = w["window_seq"]
        k = int(counts.get((task_id, seq), 0))
        r = w["rate_effective"]
        if r < 1.0:
            all_full = False
        expansion = k / r if r > 0 else float(k)
        var_w = k * (1.0 - r) / (r * r) if r < 1.0 else 0.0
        weight = 0.0  # 稍后用 K 归一
        total_k += k
        estimate += expansion
        variance += var_w
        windows.append({**w, "observed": k, "expansion": expansion,
                        "variance": var_w, "sample_weight": 0.0})
    for w in windows:
        w["sample_weight"] = (w["observed"] / total_k) if total_k > 0 else 0.0
    se = math.sqrt(variance)
    if all_full:
        ci_low = ci_high = float(total_k)
        se = 0.0
    else:
        ci_low = max(0.0, estimate - z * se)
        ci_high = estimate + z * se
    ci_half = (ci_high - ci_low) / 2.0
    ci_rel = (ci_half / estimate) if estimate > 0 else float("inf")
    ssw_rate = sum(w["sample_weight"] * w["rate_effective"] for w in windows)
    return {
        "task_id": task_id, "terminal_id": tid, "level": level,
        "load_units": int(win_info[0]["load_units"]) if win_info else C.LEVEL_LOAD.get(level, 1),
        "window_seqs": [w["window_seq"] for w in windows],
        "active_window_seqs": [w["window_seq"] for w in windows if w["observed"] > 0],
        "window_synthesis": windows,
        "observed_total": total_k,
        "estimate": round(estimate, 3),
        "se": round(se, 3),
        "ci_low": round(ci_low, 3),
        "ci_high": round(ci_high, 3),
        "ci_z": z,
        "ci_rel_halfwidth": round(ci_rel, 4) if math.isfinite(ci_rel) else 9.999,
        "sample_size_weighted_rate": round(ssw_rate, 4),
        "exact_full_sampling": all_full,
        "rate_floor_effective": round(min(w["rate_effective"] for w in windows), 6) if windows else None,
        "rate_floor_config": round(min(w["rate_config"] for w in windows), 4) if windows else None,
    }


def reconstruct_all(ds: Dataset, norm_events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    from .normalize import window_counts
    counts = window_counts(norm_events)
    z = float(ds.seed_config.get("ci_z", C.Z99)) or C.Z99
    results = {}
    for task_id in ds.task_ids:
        results[task_id] = reconstruct_task(ds, task_id, counts, z=z)
    return results
