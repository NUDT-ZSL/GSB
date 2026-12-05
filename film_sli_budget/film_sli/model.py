"""Domain constants and configuration objects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


BUSINESS_CODES: dict[str, str] = {
    "BATCH_ID_MISSING": "批次缺少批次号，无法建立幂等键",
    "BATCH_FRAME_COUNT_INVALID": "批次帧数必须是非负整数且不能是布尔值",
    "BATCH_FRAME_SUM_MISMATCH": "成功帧数与失败帧数之和必须等于总帧数",
    "BATCH_TIME_INVALID": "批次逻辑起止时刻必须是非负整数且区间长度等于总帧数",
    "PHASE_EVENT_ID_MISSING": "发布阶段事件缺少事件号",
    "PHASE_ACTION_INVALID": "发布阶段动作只允许 advance/推进 或 rollback/回滚",
    "PHASE_TIME_INVALID": "发布阶段事件逻辑时刻必须是非负整数",
    "WINDOW_EMPTY": "滚动窗口内没有可观测帧",
    "BUDGET_QUOTA_EXCEEDED": "累计预算消耗超过错误预算额度",
    "BUDGET_EXACTLY_EXHAUSTED": "错误预算在当前边界恰好耗尽",
    "ZERO_FAILURE_RATE_NO_EXHAUSTION": "最近观测窗口失败帧比为零，不外推耗尽时刻",
    "RECONCILE_MATERIAL_DIFF": "增量与全量重算差异超过一个失败帧",
    "ALLOCATION_CONSERVATION_FAILED": "再分配账目不满足守恒约束",
}


ACTION_ALIASES = {
    "advance": "advance",
    "advancing": "advance",
    "proceed": "advance",
    "推进": "advance",
    "前进": "advance",
    "rollback": "rollback",
    "roll_back": "rollback",
    "回滚": "rollback",
    "退回": "rollback",
}


FRAME_TYPE_LABELS = {
    "clean_archive": "干净拷贝",
    "aged_35mm": "老化35mm",
    "grain_heavy": "重颗粒",
    "flicker_severe": "强闪烁",
    "unknown": "未知帧型",
}


@dataclass(frozen=True)
class WindowConfig:
    seed: int
    window_size_frames: int
    slide_frames: int
    start_time: int
    horizon_time: int
    quota_failed_frames: int
    rollback_fail_rate: float
    pause_fail_rate: float
    budget_pause_remaining_ratio: float
    sli_target: float = 0.95
    time_unit: str = "frame_tick"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "WindowConfig":
        config = cls(
            seed=int(raw["seed"]),
            window_size_frames=int(raw["window_size_frames"]),
            slide_frames=int(raw["slide_frames"]),
            start_time=int(raw["start_time"]),
            horizon_time=int(raw["horizon_time"]),
            quota_failed_frames=int(raw["quota_failed_frames"]),
            rollback_fail_rate=float(raw["rollback_fail_rate"]),
            pause_fail_rate=float(raw["pause_fail_rate"]),
            budget_pause_remaining_ratio=float(
                raw["budget_pause_remaining_ratio"]
            ),
            sli_target=float(raw.get("sli_target", 0.95)),
            time_unit=str(raw.get("time_unit", "frame_tick")),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if self.window_size_frames <= 0 or self.slide_frames <= 0:
            raise ValueError("SLI window size and slide must be positive")
        if self.horizon_time <= self.start_time:
            raise ValueError("SLI horizon must be after start_time")
        if self.quota_failed_frames < 0:
            raise ValueError("budget quota must be non-negative")
        for name, value in (
            ("rollback_fail_rate", self.rollback_fail_rate),
            ("pause_fail_rate", self.pause_fail_rate),
            ("budget_pause_remaining_ratio", self.budget_pause_remaining_ratio),
            ("sli_target", self.sli_target),
        ):
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.pause_fail_rate >= self.rollback_fail_rate:
            raise ValueError("pause threshold must be below rollback threshold")

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "time_unit": self.time_unit,
            "window_size_frames": self.window_size_frames,
            "slide_frames": self.slide_frames,
            "start_time": self.start_time,
            "horizon_time": self.horizon_time,
            "quota_failed_frames": self.quota_failed_frames,
            "rollback_fail_rate": self.rollback_fail_rate,
            "pause_fail_rate": self.pause_fail_rate,
            "budget_pause_remaining_ratio": self.budget_pause_remaining_ratio,
            "sli_target": self.sli_target,
        }


def is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0
