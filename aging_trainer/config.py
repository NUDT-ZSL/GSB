"""训练与复核配置：桶宽、微批次、累积窗口、投递方案与容差。"""

from __future__ import annotations

from dataclasses import dataclass, replace

# 桶宽档位：每个桶只允许页长不超过该上界，桶内补齐到桶内最长页。
# 三档差异体现为细/中/粗桶宽，粗桶会制造更多补齐行。
BUCKETS = {
    # 每个元组是各桶允许的页长上界；页按页长进入第一个容纳它的桶，
    # 桶内补齐到桶内最长页。窄档首桶跨度小、宽档首桶跨度大，
    # 跨度越大，1~5 行的短页补齐后有效占比越容易低于 25%。
    "narrow": (6, 10, 16, 24, 32),
    "medium": (10, 18, 26, 32),
    "wide": (16, 24, 32),
}

# 微批次大小三档、梯度累积窗口（页）三档。
MICROBATCH_SIZES = (4, 8, 16)
ACCUM_WINDOWS = (8, 16, 32)

# 乱序到达与重复投递方案三档（另提供 in_order 供边界对照）。
DELIVERY_SCHEMES = ("in_order", "shuffle", "block_shuffle", "duplicate_heavy")

# 固定的模型与优化器口径，参考与微批次实现必须共用。
N_FEATURES = 8
N_CLASSES = 4
MAX_LINES = 32
LEARNING_RATE = 0.05

# 业务给定/裁决用容差。
TOLERANCES = {
    "page_loss_rel": 1e-4,        # 要求 2：逐页损失最大相对偏差
    "param_abs": 1e-6,            # 要求 3：逐更新步参数绝对偏差
    "batch_loss_rel": 0.002,      # 要求 3：批级平均损失相对偏差
    "drop_page_frac": 0.01,       # 要求 2：允许剔除页数上限
    "valid_ratio_threshold": 0.25,  # 高补齐页判定线
    "high_padding_frac": 0.5,     # 高补齐压力批次占比门槛
    "max_time_ratio": 1.8,        # 要求 4：耗时比
    "max_rss_bytes": 3 * 1024**3, # 要求 4：峰值常驻内存
    "max_rss_growth": 400 * 1024**2,  # 要求 4：相对最小档峰值增幅
}


@dataclass(frozen=True)
class Config:
    """一轮训练复核的完整配置。

    seed 同时决定语料与投递；short_page_fraction 控制短页占比，
    duplicate_fraction 控制补传造成的重复投递比例（按唯一页计）。
    """

    name: str
    seed: int
    n_pages: int
    bucket_scheme: str = "medium"
    microbatch_size: int = 8
    accum_pages: int = 16
    delivery: str = "shuffle"
    duplicate_fraction: float = 0.1
    short_page_fraction: float = 0.5
    high_padding_fraction: float = TOLERANCES["high_padding_frac"]
    n_features: int = N_FEATURES
    n_classes: int = N_CLASSES
    max_lines: int = MAX_LINES
    learning_rate: float = LEARNING_RATE

    def with_changes(self, **changes) -> "Config":
        return replace(self, **changes)

    @property
    def bucket_upper(self) -> tuple[int, ...]:
        return BUCKETS[self.bucket_scheme]

    @property
    def expected_steps(self) -> int:
        """由有效样本量推导的应有更新步数：按页窗口上取整。"""
        if self.n_pages <= 0:
            return 0
        return (self.n_pages + self.accum_pages - 1) // self.accum_pages

    def edge_flags(self) -> dict[str, bool]:
        """识别该轮是否处于边界配置。"""
        return {
            "empty_batch": self.n_pages == 0,
            "single_page": self.n_pages == 1,
            "fewer_than_microbatch": 0 < self.n_pages < self.microbatch_size,
            "all_high_padding": self.high_padding_fraction >= 0.999,
        }
