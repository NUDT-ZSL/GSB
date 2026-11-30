"""流水线配置。

支持 JSON 文件覆盖默认值, 所有比例类参数在此集中管理。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .errors import ErrorCode, PipelineError


@dataclass
class Config:
    # 时间序列切分比例 (按唯一时间戳边界切, 同时间戳整体进入同一段)
    train_ratio: float = 0.6
    calib_ratio: float = 0.2
    # eval 占剩余部分

    # 各类目未点击样本负采样率; 可在 JSON 中按类目覆盖
    default_neg_sample_rate: float = 0.25
    category_neg_rates: dict[str, float] = field(default_factory=dict)
    sampling_seed: int = 20261201

    # 逻辑回归
    l2_lambda: float = 1e-3
    irls_max_iter: int = 60
    irls_tol: float = 1e-8

    # 负采样后的先验处理:
    #   "none"      保留 case-control 采样先验 (原始模型有意失校, 交给 PAV 校正,
    #               这是推荐系统两段式 "建模 -> 校准" 的标准做法)
    #   "intercept" 用样本权重补偿截距, 使原始模型先验近似全量先验
    prior_correction: str = "none"

    # CVR 训练 (点击样本) 与校准最少样本数
    cvr_min_samples: int = 30
    cvr_min_positives: int = 3
    calib_min_samples: int = 20

    # ECE 分桶
    ece_bins: int = 10

    # 漂移: 评估段与训练段先验差异 (绝对值) 阈值
    drift_prior_threshold: float = 0.05
    # 增量: 特征均值 PSI 漂移阈值
    drift_psi_threshold: float = 0.25

    # 排序指标
    ndcg_k: int = 5

    # 三档曝光预算占比区间 (高/中/低)
    tier_share_ranges: dict[str, list[float]] = field(
        default_factory=lambda: {
            "high": [0.15, 0.35],
            "mid": [0.30, 0.50],
            "low": [0.25, 0.45],
        }
    )

    feature_columns: list[str] = field(
        default_factory=lambda: [
            "feat_quality",
            "feat_match",
            "feat_recency",
            "feat_price",
        ]
    )

    # 判定未来时间戳的参考时刻 (epoch 秒); None 表示取数据最大时间戳
    now_ts: int | None = None

    def __post_init__(self) -> None:
        total = self.train_ratio + self.calib_ratio
        if not (0.0 < self.train_ratio < 1.0 and 0.0 < self.calib_ratio < 1.0 and total < 1.0):
            raise PipelineError(
                ErrorCode.E_CONFIG,
                "train_ratio/calib_ratio 必须为正且之和小于 1",
                {"train_ratio": self.train_ratio, "calib_ratio": self.calib_ratio},
            )
        if not (0.0 < self.default_neg_sample_rate <= 1.0):
            raise PipelineError(ErrorCode.E_CONFIG, "default_neg_sample_rate 需在 (0,1]")
        for cat, rate in self.category_neg_rates.items():
            if not (0.0 < rate <= 1.0):
                raise PipelineError(
                    ErrorCode.E_CONFIG,
                    f"类目 {cat} 负采样率非法: {rate}",
                )

    @classmethod
    def load(cls, path: str | Path | None) -> "Config":
        if path is None:
            return cls()
        p = Path(path)
        if not p.exists():
            raise PipelineError(ErrorCode.E_CONFIG, f"配置文件不存在: {path}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise PipelineError(ErrorCode.E_CONFIG, f"配置 JSON 解析失败: {exc}") from exc
        if not isinstance(data, dict):
            raise PipelineError(ErrorCode.E_CONFIG, "配置文件根节点必须是 JSON 对象")
        valid = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = set(data) - valid
        if unknown:
            raise PipelineError(ErrorCode.E_CONFIG, f"未知配置项: {sorted(unknown)}")
        return cls(**data)

    def neg_rate_for(self, category: str) -> float:
        return float(self.category_neg_rates.get(category, self.default_neg_sample_rate))

    def to_dict(self) -> dict:
        return asdict(self)
