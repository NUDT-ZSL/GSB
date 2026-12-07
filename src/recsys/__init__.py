"""面向公益服务点的离线主题覆盖推荐流水线。

模块划分：

* :mod:`recsys.config`       规范主题、同义词表、默认覆盖约束配置
* :mod:`recsys.data_gen`     固定种子生成资源目录 / 需求样本 / 基础分
* :mod:`recsys.region`       行政层级解析与层级距离
* :mod:`recsys.demand_parser` 需求文本解析（主题归一、服务对象、硬约束）
* :mod:`recsys.recall`       精确路 + 同义扩展路多路召回与合并
* :mod:`recsys.coldstart`    冷启动曝光加分
* :mod:`recsys.rerank`       基础分 + 覆盖缺口边际增益联合重排
* :mod:`recsys.coverage`     覆盖矩阵统计与缺口归因
* :mod:`recsys.storage`      SQLite 持久化与按主题回看
* :mod:`recsys.pipeline`     端到端编排
"""

from .config import (
    CANONICAL_THEMES,
    DEFAULT_CONFIG,
    SYNONYM_GROUPS,
    THEME_ALIASES,
    BENEFICIARY_CATEGORIES,
)

__all__ = [
    "CANONICAL_THEMES",
    "DEFAULT_CONFIG",
    "SYNONYM_GROUPS",
    "THEME_ALIASES",
    "BENEFICIARY_CATEGORIES",
]
