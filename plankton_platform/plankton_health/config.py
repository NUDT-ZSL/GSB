"""全局配置：固定种子、探测时刻范围、不对称滞回阈值与节点能力档。

阈值采用“进入边界高于恢复边界”的不对称设计：
- 降级进入：连续失败 >=3 或 超时占比 >=0.40；降级恢复：连续失败 <=1 且 超时占比 <=0.25
- 摘除进入：连续失败 >=5 或 超时占比 >=0.70；摘除恢复：连续失败 <=1 且 超时占比 <=0.30
"""

from __future__ import annotations

SEED = 20261204
T_TOTAL = 42  # 逻辑时刻 1..T_TOTAL
WINDOW_PERIOD_MULTIPLE = 6  # 窗口长度 = 探测周期 * 6（可容纳连续 5 次失败）

# 不对称滞回阈值（进入边界 > 恢复边界）
DEGRADE_ENTER_STREAK = 3
DEGRADE_ENTER_RATIO = 0.40
DEGRADE_RECOVER_STREAK = 1
DEGRADE_RECOVER_RATIO = 0.25

REMOVE_ENTER_STREAK = 5
REMOVE_ENTER_RATIO = 0.70
REMOVE_RECOVER_RATIO = 0.30
REMOVE_RECOVER_STREAK = 1

# 能力档：仅当 node.tier >= task.required_tier 时满足
MIN_TIER = 1
MAX_TIER = 3

HEALTHY = "HEALTHY"
DEGRADED = "DEGRADED"
REMOVED = "REMOVED"
STATES = (HEALTHY, DEGRADED, REMOVED)

# 阈值触发 / 预算强制摘除两类裁决原因
CAUSE_THRESHOLD = "THRESHOLD"
CAUSE_BUDGET = "BUDGET_EXHAUSTED"

SNAPSHOT_VERSION_KEY = "snapshot_version"


def hysteresis_bands() -> dict:
    """返回两档滞回区间的上下界，供判定明细与报告显式输出。"""
    return {
        "degrade": {
            "enter_lower_bound": {"streak": DEGRADE_ENTER_STREAK,
                                  "timeout_ratio": DEGRADE_ENTER_RATIO},
            "recover_upper_bound": {"streak": DEGRADE_RECOVER_STREAK,
                                    "timeout_ratio": DEGRADE_RECOVER_RATIO},
            "streak_band": (DEGRADE_RECOVER_STREAK, DEGRADE_ENTER_STREAK),
            "ratio_band": (DEGRADE_RECOVER_RATIO, DEGRADE_ENTER_RATIO),
        },
        "remove": {
            "enter_lower_bound": {"streak": REMOVE_ENTER_STREAK,
                                  "timeout_ratio": REMOVE_ENTER_RATIO},
            "recover_upper_bound": {"streak": REMOVE_RECOVER_STREAK,
                                    "timeout_ratio": REMOVE_RECOVER_RATIO},
            "streak_band": (REMOVE_RECOVER_STREAK, REMOVE_ENTER_STREAK),
            "ratio_band": (REMOVE_RECOVER_RATIO, REMOVE_ENTER_RATIO),
        },
    }
