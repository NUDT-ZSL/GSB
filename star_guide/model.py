"""Auditable model constants shared by the engine and verification tools."""

from __future__ import annotations

GUIDE_VERSION = "1.0.0"
SCHEMA_VERSION = 1

# Attention is a leaky, switch-penalized viewing credit.  The half-lives are
# expressed in logical seconds and every update uses the adjacent time delta.
ATTENTION_HALF_LIFE_S = 120.0
SWITCH_HALF_LIFE_S = 45.0
INTEREST_SCALE = 12.0

ALERT_GAIN_PER_SECOND = 0.018
WATCH_THRESHOLD = 0.30
PROMPT_THRESHOLD = 0.80
MEMORY_GAIN_MULTIPLIER = 0.15
MIN_DWELL_FOR_MEMORY_S = 3.0

PROMPT_BUDGET = 3
PROMPT_COOLDOWN_S = 25.0

ACTION_WEIGHTS = {
    "dwell": 1.00,
    "select": 1.20,
    "zoom": 0.60,
    "drag": 0.25,
}

STATE_UNALERTED = "UNALERTED"
STATE_WATCHING = "WATCHING"
STATE_PROMPTED = "PROMPTED"

STATE_LABELS_ZH = {
    STATE_UNALERTED: "未警觉",
    STATE_WATCHING: "关注",
    STATE_PROMPTED: "提示",
}

PROMPT_LEVELS = ("light", "emphasis", "closing")
PROMPT_LEVEL_LABELS_ZH = {
    "light": "轻提示",
    "emphasis": "重点提示",
    "closing": "收束提示",
}

PROMPT_LEVEL_TEXTS = {
    "light": "旁边还有{name}，可以把视角慢慢移过去看看。",
    "emphasis": "{name}正在当前天区的代表性位置，建议停留观察它的主要星形。",
    "closing": "最后把视线收束到{name}，它适合作为本次{season}观测的代表星座。",
}

SEASONS = ("spring", "summer", "autumn", "winter")
SEASON_LABELS_ZH = {
    "spring": "春季",
    "summer": "夏季",
    "autumn": "秋季",
    "winter": "冬季",
}

MODEL_SPEC = {
    "attention": {
        "half_life_s": ATTENTION_HALF_LIFE_S,
        "switch_half_life_s": SWITCH_HALF_LIFE_S,
        "interest_scale": INTEREST_SCALE,
        "interest_formula": "100 * (1 - exp(-(focus_credit / (1 + switch_pressure)) / scale))",
        "cross_step_decay": "credit *= 0.5 ** (delta_t_s / half_life_s)",
    },
    "alert": {
        "gain_per_second": ALERT_GAIN_PER_SECOND,
        "watch_threshold": WATCH_THRESHOLD,
        "prompt_threshold": PROMPT_THRESHOLD,
        "gap_formula": "max(0, representative_strength - interest_score / 100)",
        "memory_multiplier": MEMORY_GAIN_MULTIPLIER,
    },
    "prompt": {
        "budget": PROMPT_BUDGET,
        "cooldown_s": PROMPT_COOLDOWN_S,
        "levels": list(PROMPT_LEVELS),
        "order": "representative_strength desc, prompt_alert desc, constellation_id asc",
    },
}
