"""全局配置：数据生成、模型、选样与停止条件的可调参数。

同一份配置重复运行必须得到完全一致的结果，因此这里不包含任何
随时间或环境变化的默认值，随机过程全部由 ``seed`` 驱动。
"""

from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Config:
    # —— 数据生成 ——
    seed: int = 20240607
    n_batches: int = 120
    n_resample_points: int = 24          # 等间隔重采样点数（不含端点补点）
    temp_min: float = 10.0               # 合法温度下限（摄氏度）
    temp_max: float = 55.0               # 合法温度上限
    n_heldout: int = 24                  # 固定预留留出批次
    n_labeled: int = 30                  # 初始已评定批次
    n_hard_candidate: int = 18           # 候选池中的真实高不确定批次
    n_heldout_hard: int = 3              # 放入留出集的边界批次（每等级1个）
    n_duplicate_clusters: int = 6        # 高重复同群簇数量
    duplicates_per_cluster: int = 3      # 每簇相似批次数
    n_invalid: int = 6                   # 含缺失/越界、不可查询的批次数

    # —— 模型 ——
    n_folds: int = 5
    gd_iterations: int = 500
    gd_learning_rate: float = 0.25
    l2_penalty: float = 1e-3

    # —— 查询分数 ——
    entropy_weight: float = 0.6          # 归一化熵权重 w
    disagreement_weight: float = 0.4     # 折间分歧权重 (1-w)

    # —— 相似群与冗余惩罚 ——
    similarity_threshold: float = 0.15   # 最小最大归一化欧氏距离阈值
    redundancy_weight: float = 0.65      # 冗余惩罚强度

    # —— 轮次与停止 ——
    batch_size: int = 4                  # 每轮送检名额
    annotation_budget: int = 24          # 总标注预算
    max_rounds: int = 10
    accuracy_target: float = 0.95        # 留出准确率门槛
    stagnation_epsilon: float = 0.01     # “无实质下降”的判定阈值（相对缩减比例）
    strict_negative_stop: bool = False   # True 时负缩减立即停轮

    @property
    def n_candidates(self) -> int:
        return self.n_batches - self.n_heldout - self.n_labeled

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Config":
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})
