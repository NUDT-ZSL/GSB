"""特征标准化与零方差列处理。

标准化参数（均值、尺度、常数列掩码）仅由训练批次计算并随档案保存，
可从样本完整重算；当某列在全部晶圆上为常数时使用配置的稳定替代尺度，
保证结果始终为有限值。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config


@dataclass
class Standardizer:
    mean: np.ndarray
    scale: np.ndarray
    constant_mask: np.ndarray
    constant_scale: float

    @classmethod
    def fit(cls, cfg: Config, x: np.ndarray) -> "Standardizer":
        mean = x.mean(axis=0)
        std = x.std(axis=0, ddof=0)
        eps = float(cfg.get("scaling", "zero_std_eps", default=1e-12))
        constant_scale = float(cfg.get("scaling", "constant_scale", default=1.0))
        constant_mask = std <= eps
        scale = np.where(constant_mask, constant_scale, std)
        # 防御性兜底：任何非有限尺度都回退到稳定替代值。
        bad = ~np.isfinite(scale)
        if np.any(bad):
            scale = np.where(bad, constant_scale, scale)
        return cls(mean=mean, scale=scale, constant_mask=constant_mask,
                   constant_scale=constant_scale)

    def transform(self, x: np.ndarray) -> np.ndarray:
        z = (x - self.mean) / self.scale
        if not np.all(np.isfinite(z)):
            raise ValueError("标准化结果出现非有限数值，请检查常数列处理")
        return z

    def fit_transform(self, x: np.ndarray) -> np.ndarray:
        return self.transform(x)

    def to_dict(self) -> dict:
        return {
            "mean": self.mean.tolist(),
            "scale": self.scale.tolist(),
            "constant_mask": np.asarray(self.constant_mask, dtype=bool).tolist(),
            "constant_scale": self.constant_scale,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Standardizer":
        return cls(
            mean=np.asarray(data["mean"], dtype=float),
            scale=np.asarray(data["scale"], dtype=float),
            constant_mask=np.asarray(data["constant_mask"], dtype=bool),
            constant_scale=float(data["constant_scale"]),
        )
