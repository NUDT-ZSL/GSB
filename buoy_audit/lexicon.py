"""Chinese log vocabulary and channel-specific numeric thresholds."""

from __future__ import annotations

import re


CHANNEL_ALIASES: dict[str, tuple[str, ...]] = {
    "风浪": ("wind_speed", "wave_height"),
    "有效波高": ("wave_height",),
    "浪高": ("wave_height",),
    "波高": ("wave_height",),
    "涌浪": ("wave_height",),
    "海浪": ("wave_height",),
    "浪": ("wave_height",),
    "风速": ("wind_speed",),
    "风力": ("wind_speed",),
    "风级": ("wind_speed",),
    "阵风": ("wind_speed",),
    "大风": ("wind_speed",),
    "海风": ("wind_speed",),
    "东北风": ("wind_speed",),
    "东南风": ("wind_speed",),
    "西北风": ("wind_speed",),
    "西南风": ("wind_speed",),
    "北风": ("wind_speed",),
    "南风": ("wind_speed",),
    "东风": ("wind_speed",),
    "西风": ("wind_speed",),
    "风况": ("wind_speed",),
    "风": ("wind_speed",),
    "能见度": ("visibility",),
    "视程": ("visibility",),
    "传感器": ("sensor_status",),
    "探头": ("sensor_status",),
    "状态通道": ("sensor_status",),
    "设备状态": ("sensor_status",),
    "观测设备": ("sensor_status",),
    "仪器状态": ("sensor_status",),
    "仪器": ("sensor_status",),
    "设备": ("sensor_status",),
}

CHANNEL_RE = re.compile("|".join(sorted(CHANNEL_ALIASES, key=len, reverse=True)))

SEGMENT_RE = re.compile(r"[，,；;。！!？?\n]|但是|而且|并且|同时|但|而|且")

UP_TERMS = (
    "明显加大",
    "持续上升",
    "加大",
    "增强",
    "增大",
    "升高",
    "上升",
    "抬升",
    "上扬",
    "走高",
    "增加",
    "改善",
    "好转",
    "恢复",
    "加剧",
    "变大",
)

DOWN_TERMS = (
    "异常波动",
    "显著异常",
    "不稳定",
    "不正常",
    "不平稳",
    "失稳",
    "下降",
    "降低",
    "减小",
    "减弱",
    "减少",
    "走低",
    "下滑",
    "变小",
    "故障",
    "中断",
    "离线",
    "失效",
    "恶化",
    "变差",
    "波动",
    "异常",
)

STEADY_TERMS = (
    "明显变化",
    "显著变化",
    "明显波动",
    "显著波动",
    "变化不大",
    "变化较小",
    "基本不变",
    "保持不变",
    "保持稳定",
    "保持平稳",
    "读数稳定",
    "运行稳定",
    "工作稳定",
    "稳定",
    "持平",
    "平稳",
    "正常",
    "相当",
    "一致",
)

PREDICATE_RE = re.compile(
    "|".join(
        sorted(
            UP_TERMS + DOWN_TERMS + STEADY_TERMS,
            key=len,
            reverse=True,
        )
    )
)

UP_PATTERN = re.compile("|".join(sorted(UP_TERMS, key=len, reverse=True)))
DOWN_PATTERN = re.compile("|".join(sorted(DOWN_TERMS, key=len, reverse=True)))
STEADY_PATTERN = re.compile("|".join(sorted(STEADY_TERMS, key=len, reverse=True)))

MILD_MODIFIER_RE = re.compile("略偏|略有|略微|轻微|小幅|稍|略|有所")
STRONG_MODIFIER_RE = re.compile("明显|显著|大幅|剧烈|急剧|很大|较大")
SUSTAINED_MODIFIER_RE = re.compile("持续|连续|一直|仍然|始终|继续")
SPECULATIVE_RE = re.compile("可能|预计|或将|也许|疑似|大约")
HISTORY_RE = re.compile("历史|同期|往期|历年")
NEGATION_RE = re.compile("没有|并非|未见|未|无|不|没")

CHANNEL_SPECS: dict[str, dict[str, object]] = {
    "wind_speed": {
        "label": "风速",
        "unit": "m/s",
        "direction_threshold": 0.4,
        "mild_threshold": 0.9,
        "strong_threshold": 2.2,
        "noise": 0.035,
    },
    "wave_height": {
        "label": "浪高",
        "unit": "m",
        "direction_threshold": 0.12,
        "mild_threshold": 0.3,
        "strong_threshold": 0.65,
        "noise": 0.012,
    },
    "visibility": {
        "label": "能见度",
        "unit": "km",
        "direction_threshold": 0.3,
        "mild_threshold": 0.6,
        "strong_threshold": 1.5,
        "noise": 0.045,
    },
    "sensor_status": {
        "label": "传感器状态",
        "unit": "分",
        "direction_threshold": 1.2,
        "mild_threshold": 2.5,
        "strong_threshold": 8.0,
        "noise": 0.16,
    },
}
