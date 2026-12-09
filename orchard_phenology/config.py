"""固定配置：数据集、窗口、检查点、分片方案与权重偏斜档位。

所有会影响数值结果与计权口径的量都集中在这里固化，供多轮复跑使用，
不读取任何外部数据服务。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DatasetConfig:
    # 固定随机种子（数据生成、分片、模型初始化各用独立派生流）
    master_seed: int = 20261209
    # 地块 / 树体 / 逐周观测规模
    num_plots: int = 18
    trees_per_plot: int = 6
    num_weeks: int = 24
    # 每个物候样本回看的周次数（含当前周），不足部分补齐
    lookback: int = 12
    # 每个观测点随机判为缺测的概率（补齐段，不产生样本）
    invalid_prob: float = 0.10
    # 物候期类别数（休眠/萌芽/开花/坐果等 4 期）
    num_classes: int = 4
    # 输入特征：周次(0)、归一化长势(1)、补齐标记(2)、物候 one-hot(3..6)
    input_dim: int = 7
    # 累积窗口容量（按“有效样本出现次数”计，含重发权重）
    window_capacity: int = 128
    # 小型 Elman RNN 隐层宽度
    hidden_dim: int = 8
    # 优化器（确定性 SGD）
    learning_rate: float = 0.05
    # 本任务固定单轮训练（一个 epoch）
    epochs: int = 1
    # 计权/参数/统计量判定阈值
    accounting_min_ratio: float = 0.999
    param_min_ratio: float = 0.995
    param_rel_tol: float = 1e-5
    weighted_stat_tol: float = 1e-4
    # 性能阈值
    time_ratio_limit: float = 1.3
    mem_ratio_limit: float = 1.6
    perf_repeats: int = 10
    # 复跑一致性重复次数
    determinism_repeats: int = 3
    # 偏斜档位稀有样本权重占比下限
    skew_min_rare_share: float = 0.60
    # 高权重判定阈值（达到该整数权重即视为高权重稀有样本）
    high_weight_threshold: int = 5


@dataclass(frozen=True)
class CheckpointSpec:
    name: str
    # 已消费的有效样本出现次数（stream offset）
    offset: int
    # 该位置窗口是否尚未写满
    partial_window: bool


@dataclass(frozen=True)
class ShardSpec:
    name: str
    seed: int
    # block：分块后乱序块序；interleave：固定步长交织乱序
    kind: str
    block_size: int = 64


@dataclass(frozen=True)
class TierSpec:
    name: str
    seed: int
    # 普通样本权重取值，稀有（关键物候）样本权重取值
    common_weights: tuple[int, ...] = (1, 1, 1, 1)
    rare_weights: tuple[int, ...] = (2, 3)


@dataclass(frozen=True)
class ExperimentConfig:
    dataset: DatasetConfig = field(default_factory=DatasetConfig)
    # 四个恢复位置：其中两个落在尚未写满的累积窗口上
    checkpoints: tuple[CheckpointSpec, ...] = (
        CheckpointSpec("cp_full_early", 128, False),
        CheckpointSpec("cp_partial_mid", 300, True),
        CheckpointSpec("cp_full_late", 512, False),
        CheckpointSpec("cp_partial_late", 700, True),
    )
    shards: tuple[ShardSpec, ...] = (
        ShardSpec("block_shuffle", 2026120901, "block", block_size=64),
        ShardSpec("interleave", 2026120902, "interleave", block_size=96),
    )
    tiers: tuple[TierSpec, ...] = (
        TierSpec("balanced", 2026120911),
        TierSpec(
            "skewed", 2026120912,
            common_weights=(1, 1, 1, 2),
            rare_weights=(8, 9, 10),
        ),
    )


CONFIG = ExperimentConfig()
