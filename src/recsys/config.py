"""规范主题词、内置同义词表与覆盖约束默认配置。

所有词表均为离线内置，不依赖外部网络或第三方知识库。需求文本中出现的
口语化表述先通过 :data:`THEME_ALIASES` 归一到规范主题，再按
:data:`SYNONYM_GROUPS` 支持同义主题扩展召回。
"""

from __future__ import annotations

from copy import deepcopy

# 资源目录使用的 10 个规范主题标签
CANONICAL_THEMES = (
    "heating",          # 取暖/过冬物资
    "child_companion",  # 儿童陪伴
    "chronic_care",     # 慢性病照护
    "elderly_care",     # 老人照护
    "food_supply",      # 食品/粮油物资
    "mental_support",   # 心理疏导
    "disability_aid",   # 助残服务
    "medical_general",  # 通用医疗
    "legal_aid",        # 法律援助（目录中刻意不生成资源，用于资源不足分支）
    "emergency_relief", # 应急/通用热门物资包
)

# 近义主题分组：同组内不同规范主题视为可互相扩展的同义主题。
# 分组 id -> 组内规范主题
SYNONYM_GROUPS: dict[str, tuple[str, ...]] = {
    # 照护类仅保留慢病-老人互扩，通用医疗不并入，避免单资源跨三主题
    "care_group": ("chronic_care", "elderly_care"),
    "relief_group": ("heating", "emergency_relief"),
    "food_group": ("food_supply", "emergency_relief"),
}

# 需求文本表面词 -> 规范主题（含口语化、简称、同义说法）
THEME_ALIASES: dict[str, str] = {
    # heating
    "取暖": "heating",
    "取暖物资": "heating",
    "过冬": "heating",
    "御寒": "heating",
    "保暖": "heating",
    "棉衣": "heating",
    "棉被": "heating",
    "暖冬": "heating",
    # child_companion
    "儿童陪伴": "child_companion",
    "儿童": "child_companion",
    "孩子": "child_companion",
    "陪伴": "child_companion",
    "留守儿童": "child_companion",
    "课业辅导": "child_companion",
    "托管": "child_companion",
    # chronic_care
    "慢性病": "chronic_care",
    "慢病": "chronic_care",
    "慢性病照护": "chronic_care",
    "高血压": "chronic_care",
    "糖尿病": "chronic_care",
    "长期照护": "chronic_care",
    # elderly_care
    "老人": "elderly_care",
    "老年": "elderly_care",
    "养老": "elderly_care",
    "敬老": "elderly_care",
    "独居老人": "elderly_care",
    # food_supply
    "食品": "food_supply",
    "粮油": "food_supply",
    "口粮": "food_supply",
    "食物": "food_supply",
    "餐食": "food_supply",
    # mental_support
    "心理": "mental_support",
    "心理疏导": "mental_support",
    "心理咨询": "mental_support",
    "情绪": "mental_support",
    "精神慰藉": "mental_support",
    # disability_aid
    "助残": "disability_aid",
    "残疾": "disability_aid",
    "残障": "disability_aid",
    "康复辅具": "disability_aid",
    # medical_general
    "医疗": "medical_general",
    "义诊": "medical_general",
    "常用药": "medical_general",
    "健康检查": "medical_general",
    "体检": "medical_general",
    # legal_aid
    "法律援助": "legal_aid",
    "法律咨询": "legal_aid",
    "维权": "legal_aid",
    # emergency_relief
    "应急": "emergency_relief",
    "应急包": "emergency_relief",
    "物资包": "emergency_relief",
    "救灾": "emergency_relief",
    "通用物资": "emergency_relief",
}

# 服务对象类别：表面词 -> 规范类别
BENEFICIARY_CATEGORIES: dict[str, str] = {
    "儿童": "children",
    "孩子": "children",
    "留守儿童": "children",
    "老人": "elderly",
    "老年": "elderly",
    "独居老人": "elderly",
    "慢性病": "chronic_patient",
    "慢病": "chronic_patient",
    "残疾人": "disabled",
    "残障": "disabled",
    "困难家庭": "low_income_family",
    "低保": "low_income_family",
    "社区居民": "general",
    "居民": "general",
}

# 资源侧服务对象取值；"general" 表示通用，可服务任何类别
RESOURCE_GENERAL_CATEGORY = "general"

DEFAULT_CONFIG: dict = {
    # 推荐列表长度
    "top_k": 6,
    # 行政层级距离硬约束上限：0 同县 / 1 同市 / 2 同省 / 3 跨省，>2 不召回
    "max_region_distance": 2,
    # 联合重排权重：final = (1-w)*base_normalized + w*边际覆盖增益
    "coverage_weight": 0.45,
    # 冷启动曝光加分上限（加在 0~1 的基础分之上）
    "coldstart_bonus_cap": 0.15,
    # 冷启动加分内部三因子权重（活跃主题数 / 标签完整度 / 地区匹配）
    "coldstart_factor_weights": {
        "active_themes": 0.4,
        "label_completeness": 0.3,
        "region_match": 0.3,
    },
    # 标签完整度满分所需的标签字段数（主题标签数 + 服务对象 + 适用地区齐备）
    "full_label_fields": 3,
    # 精确路 / 扩展路在召回证据中的权重（仅用于证据留痕，重排以覆盖矩阵为准）
    "route_weights": {"exact": 1.0, "synonym": 0.6},
    # 归一化基础分时的固定下限/上限，保证两次运行口径一致
    "score_floor": 0.0,
    "score_ceiling": 1.0,
}


def get_config(overrides: dict | None = None) -> dict:
    """返回一份深拷贝的生效配置，可选覆盖默认值。"""
    cfg = deepcopy(DEFAULT_CONFIG)
    if overrides:
        for key, value in overrides.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
    return cfg
