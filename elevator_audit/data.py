"""电梯维保遥测样例数据。

三条原始遥测通道（业务口径）：
1. cabin_vibration  轿厢振动均值
2. door_current     门机电流
3. door_cycles      开关门次数

缺测用 NaN 表示，无效（填充）位置同样以 NaN 存放在原始张量里，
预处理时统一填 0 并追加逐通道观测指示位，使模型与审计都能区分
"真实 0 值" 与 "缺测/填充"。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch

CHANNEL_NAMES = ("cabin_vibration", "door_current", "door_cycles")


@dataclass
class TelemetryBatch:
    """一个批次的遥测数据。

    Attributes:
        values:  (B, T, 3) 原始通道值，NaN 表示缺测或填充。
        valid:   (B, T) bool，True 为该序列的有效位置。
        missing: (B, T) bool，True 为有效位置内的缺测采样。
        lengths: (B,) 每条序列有效长度（可能为 0）。
        seq_ids: 序列业务编号。
    """

    values: torch.Tensor
    valid: torch.Tensor
    missing: torch.Tensor
    lengths: torch.Tensor
    seq_ids: list

    @property
    def batch_size(self) -> int:
        return self.values.shape[0]

    @property
    def max_steps(self) -> int:
        return self.values.shape[1]

    def valid_step_count(self) -> int:
        return int(self.valid.sum().item())

    def permute(self, order):
        """按给定索引次序重排批次，返回新的 TelemetryBatch。"""
        order = torch.as_tensor(order, dtype=torch.long)
        return TelemetryBatch(
            values=self.values.index_select(0, order),
            valid=self.valid.index_select(0, order),
            missing=self.missing.index_select(0, order),
            lengths=self.lengths.index_select(0, order),
            seq_ids=[self.seq_ids[i] for i in order.tolist()],
        )


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def _simulate_elevator(length: int, rng: np.random.Generator, elev_id: int) -> np.ndarray:
    """生成单台电梯一个保养周期的三条遥测通道（含缓慢上升的劣化趋势）。"""
    t = np.arange(length, dtype=np.float64)
    drift = 0.004 * t + 0.03 * np.sin(t / 11.0 + elev_id)
    vibration = 0.60 + drift + rng.normal(0.0, 0.05, length)
    current = 2.40 + 0.002 * t + 0.10 * np.sin(t / 7.0) + rng.normal(0.0, 0.08, length)
    cycles = 12.0 + 0.01 * t + rng.normal(0.0, 1.0, length)
    return np.stack([vibration, current, cycles], axis=1)


def build_sample_dataset(seed: int = 20261210, scale: int = 1) -> TelemetryBatch:
    """构造覆盖各类长度形态与缺测形态的样例集合。

    长度形态：空序列、仅一步、数十步、数百步；
    缺测形态：无缺测、中等缺测、高比例缺测。
    scale>1 时序列条数与长度同步放大（约 scale 倍），用于规模复核。
    """
    rng = _rng(seed)
    spec = [
        # (长度, 缺测比例, 业务标签)
        (0, 0.0, "empty"),
        (1, 0.0, "single_step"),
        (1, 0.6, "single_step_sparse"),
        (24, 0.0, "short_full"),
        (37, 0.15, "short_missing"),
        (63, 0.35, "medium_sparse"),
        (128, 0.1, "long_dense"),
        (200, 0.45, "long_high_missing"),
        (256, 0.05, "long_dense_2"),
        (300, 0.55, "very_long_high_missing"),
    ]
    if scale > 1:
        expanded = []
        for rep in range(scale):
            for length, miss, tag in spec:
                grown = length * scale if length > 1 else length
                expanded.append((grown, miss, f"{tag}_x{scale}_r{rep}"))
        spec = expanded

    arrays, miss_masks, seq_ids = [], [], []
    for elev_id, (length, miss_ratio, tag) in enumerate(spec):
        raw = _simulate_elevator(length, rng, elev_id)
        miss = rng.random(length) < miss_ratio if length else np.zeros(0, bool)
        raw = raw.copy()
        raw[miss] = np.nan
        arrays.append(raw)
        miss_masks.append(miss)
        seq_ids.append(f"E{elev_id:03d}_{tag}")

    max_len = max((a.shape[0] for a in arrays), default=0)
    channels = 3
    values = np.full((len(arrays), max_len, channels), np.nan, dtype=np.float64)
    valid = np.zeros((len(arrays), max_len), dtype=bool)
    missing = np.zeros((len(arrays), max_len), dtype=bool)
    lengths = np.zeros(len(arrays), dtype=np.int64)
    for i, (raw, miss) in enumerate(zip(arrays, miss_masks)):
        length = raw.shape[0]
        if length:
            values[i, :length] = raw
            valid[i, :length] = True
            missing[i, :length] = miss
        lengths[i] = length

    return TelemetryBatch(
        values=torch.from_numpy(values),
        valid=torch.from_numpy(valid),
        missing=torch.from_numpy(missing),
        lengths=torch.from_numpy(lengths),
        seq_ids=seq_ids,
    )


def preprocess(batch: TelemetryBatch) -> torch.Tensor:
    """(B,T,3) 原始值 -> (B,T,6) 模型输入。

    有效缺测位置：原始值填 0，但观测指示位为 0，模型可区分缺测；
    无效（填充）位置：整条特征（含指示位）置零，GRU 在该位置保持
    carry 不变，等价于序列尚未开始/已经结束。
    """
    observed = (~torch.isnan(batch.values)).to(batch.values.dtype)
    filled = torch.nan_to_num(batch.values, nan=0.0)
    features = torch.cat([filled, observed], dim=-1)
    valid_mask = batch.valid.unsqueeze(-1).to(features.dtype)
    return features * valid_mask


def cached_preprocess(batch: TelemetryBatch) -> torch.Tensor:
    """同一批次在审计矩阵中被反复使用，缓存预处理结果避免重复 NaN/拼接运算。"""
    cache_key = "_preprocessed"
    cached = getattr(batch, cache_key, None)
    if cached is None:
        cached = preprocess(batch)
        setattr(batch, cache_key, cached)
    return cached


def deterministic_targets(batch: TelemetryBatch) -> torch.Tensor:
    """由原始遥测确定性派生的逐位置目标（缺测按 0 参与，指示位另行建模）。"""
    filled = torch.nan_to_num(batch.values, nan=0.0)
    vib, cur, cyc = filled.unbind(dim=-1)
    target = 0.5 * vib + 0.2 * (cur - 2.0) + 0.03 * cyc
    return target
