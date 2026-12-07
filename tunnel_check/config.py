"""评估配置：固定保存、可回读重算，哈希用于变更识别。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_BANDS = [[100.0, 500.0], [500.0, 1000.0], [1000.0, 2000.0], [2000.0, 4000.0]]


@dataclass
class Config:
    sample_rate: int = 16000
    sweep_f0: float = 100.0
    sweep_f1: float = 4000.0
    sweep_duration_s: float = 4.0
    sweep_amplitude: float = 0.5
    frame_length: int = 2048
    frame_hop: int = 1024
    bands: list = field(default_factory=lambda: [list(b) for b in DEFAULT_BANDS])
    # 逆滤波正则：最大逆增益上限（dB），防止深凹陷频带过度提升噪声底；
    # 取值依据：低于典型凹陷深度（约26dB）一半，使补偿后仍保留可检出的残余凹陷
    max_inverse_gain_db: float = 12.0
    # 归因与越限阈值
    notch_depth_db: float = 6.0          # 补偿前凹陷深度阈值
    residual_notch_db: float = 4.0       # 补偿后残余凹陷阈值
    snr_min_db: float = 12.0             # 分频带信噪比下限
    thd_max: float = 0.08                # 总谐波失真上限
    clip_ratio_max: float = 0.005        # 削波触顶样本占比上限
    clip_touch_rel_tol: float = 1e-6     # 触顶判定相对容差
    aero_energy_ratio: float = 1.8       # 气动噪声帧能量相对中位数倍数
    aero_wideband_fraction: float = 0.75 # 宽频判定：同时越限频带占比
    aero_min_frames: int = 5             # 气动噪声最少连续帧数
    impulse_crest_min: float = 8.0       # 脉冲干扰残差峰因数下限
    common_mode_min_terminals: int = 2   # 同频带凹陷共模判定最少终端数
    xcorr_conf_min: float = 0.05         # 互相关峰值置信度下限
    seed: int = 20261208
    sound_speed_mps: float = 343.0

    @property
    def max_lag_deviation_samples(self) -> int:
        return self.frame_length // 2

    def to_dict(self) -> dict:
        return asdict(self)

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:16]

    def save(self, path) -> None:
        Path(path).write_text(self.canonical_json(), encoding="utf-8")

    @classmethod
    def from_dict(cls, data: dict) -> "Config":
        cfg = cls()
        for key, value in data.items():
            if hasattr(cfg, key):
                setattr(cfg, key, value)
        cfg.bands = [list(b) for b in cfg.bands]
        return cfg

    @classmethod
    def load(cls, path) -> "Config":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
