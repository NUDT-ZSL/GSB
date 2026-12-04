"""领域规则常量与纯函数公式。

阈值同时写入 change.json 的 policy 块，内核以输入策略为准；
此处的 DEFAULT_POLICY 仅用于生成器产出样本与手工测试。
"""

from __future__ import annotations

from typing import Any

# 终端最终状态
ST_CONFIRMED = "confirmed"
ST_UNCONFIRMED = "unconfirmed"
ST_STALE = "stale"
ST_FAILED = "propagation_failed"

STATE_LABELS = {
    ST_CONFIRMED: "已确认",
    ST_UNCONFIRMED: "未确认",
    ST_STALE: "状态过期",
    ST_FAILED: "传播失败",
}

# 传播失败三层原因 + 非失败原因码
RS_CHANNEL_MISSING = "FAIL_CHANNEL_MISSING"
RS_UPSTREAM_UNCONFIRMED = "FAIL_UPSTREAM_UNCONFIRMED"
RS_CONFIRM_TIMEOUT = "FAIL_CONFIRM_TIMEOUT"
RC_CONFIRMED = "CONFIRMED_APPLIED"
RC_PENDING = "PENDING_CONFIRM"
RC_STALE = "STALE_REPORT_EXPIRED"

REASON_LABELS = {
    RS_CHANNEL_MISSING: "通道不存在（下发时刻无有效通道实例）",
    RS_UPSTREAM_UNCONFIRMED: "依赖上游终端未确认",
    RS_CONFIRM_TIMEOUT: "确认超时（超过上报周期推导的确认时限）",
    RC_CONFIRMED: "变更配置已确认生效",
    RC_PENDING: "评估时刻仍在确认窗口内，尚未回报",
    RC_STALE: "最近状态回报超过过期窗，状态快照过期",
}

# 风险等级
LV_HIGH = "high"
LV_MEDIUM = "medium"
LV_LOW = "low"

LEVEL_LABELS = {LV_HIGH: "高风险", LV_MEDIUM: "中风险", LV_LOW: "低风险"}

# 审批结论
AP_APPROVE = "approve"
AP_CONDITIONAL = "conditional_approve"
AP_BLOCK = "block"

APPROVAL_LABELS = {
    AP_APPROVE: "放行",
    AP_CONDITIONAL: "带条件放行",
    AP_BLOCK: "阻断",
}

# 回滚基准比对容忍状态
TOL_OK = "within_tolerance"
TOL_BREACH = "intolerable"

DEFAULT_POLICY: dict[str, Any] = {
    "state_horizon_tick": 8800,
    "confirm_timeout_periods": 3,
    "stale_after_periods": 2,
    "risk": {
        "breach_ratio": 0.08,
        "amplitude_full_scale": 0.30,
        "duration_full_ticks": 3600,
        "high_score": 70.0,
        "medium_score": 40.0,
    },
    "approval": {
        "high_risk_block_count": 3,
        "high_risk_conditional_count": 1,
        "hist_nonconfirm_high": 0.30,
        "hist_dev_high": 0.30,
        "hist_elevated_nonconfirm": 0.15,
        "hist_elevated_dev": 0.20,
        "rollback_intolerable_block": 1,
        "watch_score_min": 30.0,
    },
    "rollback": {
        "confirm_timeout_ticks": 900,
        "horizon_tick": 15600,
        "tolerance_ratio": 0.05,
        "step_alert_ratio": 0.08,
    },
}


def round6(value: float) -> float:
    """统一浮点输出精度，避免 0.1+0.2 类噪声进入报告。"""
    return round(float(value) + 0.0, 6)


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def risk_score(max_abs_rel_dev: float, breach_duration_ticks: float, risk_policy: dict[str, Any]) -> dict[str, float]:
    """风险分 = 幅度分项（满分 50）+ 持续时长分项（满分 50）。

    - 幅度分项：max|相对偏差| / amplitude_full_scale（默认 30% 偏差记满）
    - 时长分项：偏离持续窗 / duration_full_ticks（默认 3600 逻辑刻记满）
    """
    amplitude_points = clamp01(max_abs_rel_dev / float(risk_policy["amplitude_full_scale"])) * 50.0
    duration_points = clamp01(breach_duration_ticks / float(risk_policy["duration_full_ticks"])) * 50.0
    score = round6(amplitude_points + duration_points)
    return {
        "amplitude_points": round6(amplitude_points),
        "duration_points": round6(duration_points),
        "risk_score": score,
    }


def risk_level(score: float, risk_policy: dict[str, Any]) -> str:
    if score >= float(risk_policy["high_score"]):
        return LV_HIGH
    if score >= float(risk_policy["medium_score"]):
        return LV_MEDIUM
    return LV_LOW


def classify_tolerance(diff_ratio: float, tolerance_ratio: float) -> str:
    return TOL_BREACH if abs(diff_ratio) > float(tolerance_ratio) else TOL_OK


def severity_rank(decision: str) -> int:
    return {AP_APPROVE: 0, AP_CONDITIONAL: 1, AP_BLOCK: 2}[decision]
