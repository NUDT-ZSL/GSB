"""对齐配置：样本生成、目标函数、优化器、梯度核对与容差声明。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class AlignConfig:
    # 固定随机种子，保证同配置多次生成逐元素一致
    seed: int = 20261204
    n_segments: int = 6
    n_joints: int = 4
    base_duration_range: tuple[float, float] = (1.6, 2.8)
    segment_gap: float = 0.35
    frames_per_segment_range: tuple[int, int] = (4, 7)
    beat_spacing: float = 0.5
    beat_jitter_std: float = 0.02
    # 默认强拍精确锚定理想帧时间，使真值参数即全局最优、损失可收敛至机器精度；
    # 压力测试可通过自定义配置加大该抖动以制造超差片段。
    strong_beat_jitter_std: float = 0.0
    # 弱拍与任意已有节拍的最小时间间隔；过近则丢弃，避免近重复节拍
    # 导致最近节拍选择器在切换边界抖动
    min_beat_separation: float = 0.12
    strong_intensity_range: tuple[float, float] = (0.8, 1.0)
    weak_intensity_range: tuple[float, float] = (0.2, 0.5)
    zero_intensity_ratio: float = 0.15
    embedded_shift_range: tuple[float, float] = (-0.45, 0.45)
    embedded_scale_range: tuple[float, float] = (0.75, 1.30)

    # 目标函数
    # sum            : 全部关键帧加权平方误差直接求和
    # per_keyframe   : 除以关键帧总数（全局平均）
    # segment_equal  : 各片段先按自身帧数平均，再对片段平均（默认）
    segment_weight_norm: str = "segment_equal"
    # 最近节拍度量：I_j * (t - b_j)^2，强度为 0 的节拍先剔除
    nearest_metric: str = "intensity_weighted_sqdist"
    zero_intensity_excluded: bool = True
    # 等距（加权距离相同）时取节拍表中索引最小者
    tie_break: str = "lowest_index"
    # 最近节拍切换边界处的次梯度选择规则
    subgradient_rule: str = (
        "active_argmin_lowest_index; selector local sensitivity set to zero"
    )

    # 优化器
    init_mode: str = "robust_lstsq"
    # 对稳健粗对齐初值施加固定种子微扰，使梯度下降呈现多轮真实收敛；
    # 微扰保持在最近节拍吸引域内，不改变全局最优与真值核对结论。
    warm_start_perturb_shift: float = 0.005
    warm_start_perturb_scale: float = 0.003
    init_shift: float = 0.0
    init_scale: float = 1.0
    # 学习率作用于居中参数空间（d_centered 与 scale），标准时移仅用于报告
    lr_shift: float = 1.0
    lr_scale: float = 0.04
    max_iter: int = 6000
    tol_objective: float = 1e-12
    tol_step: float = 1e-12
    scale_bounds: tuple[float, float] = (0.5, 1.6)

    # 中心差分梯度核对
    gradcheck_eps: float = 1e-6
    gradcheck_rel_tol: float = 1e-5
    # 收敛点真实梯度接近 0 时使用的绝对容差，避免近零分母误判 E_GRAD
    gradcheck_abs_tol: float = 1e-7
    gradcheck_segments: tuple[int, ...] = (0, 2, -1)

    # 编舞容差（秒）与续跑一致性容差
    choreography_tol: float = 0.06
    resume_tol: float = 1e-8

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AlignConfig":
        known = set(cls.__dataclass_fields__)
        kwargs = {
            k: tuple(v) if isinstance(v, list) else v
            for k, v in data.items()
            if k in known
        }
        return cls(**kwargs)

    def save_json(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load_json(cls, path: str | Path) -> "AlignConfig":
        return cls.from_dict(
            json.loads(Path(path).read_text(encoding="utf-8"))
        )
