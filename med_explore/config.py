"""Configuration and the small, explicit topic lexicon."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import ConfigError


DEFAULT_BODY_PARTS: dict[str, tuple[str, ...]] = {
    "肝脏": ("肝脏", "肝部", "liver"),
    "肺": ("肺部", "肺脏", "lung", "lungs"),
    "肾脏": ("肾脏", "肾部", "左肾", "右肾", "kidney", "kidneys"),
    "脑": ("脑部", "颅内", "大脑", "brain"),
    "心脏": ("心脏", "心影", "cardiac", "heart"),
    "胰腺": ("胰腺", "胰部", "pancreas"),
    "胸部": ("胸部", "胸腔", "胸膜", "chest"),
    "骨骼": ("骨骼", "骨质", "bone"),
}

DEFAULT_SIGNS: dict[str, tuple[str, ...]] = {
    "低密度灶": ("低密度灶", "低密度影", "低密度病灶", "hypodense lesion"),
    "高密度影": ("高密度影", "高密度灶", "high density shadow"),
    "磨玻璃影": ("磨玻璃影", "磨玻璃结节", "ggo", "ground glass opacity"),
    "结节": ("结节", "结节影", "nodule"),
    "钙化": ("钙化", "钙化灶", "calcification"),
    "囊肿": ("囊肿", "囊性病灶", "cyst"),
    "胸腔积液": ("胸腔积液", "胸水", "pleural effusion"),
    "脑出血": ("脑出血", "颅内出血", "intracerebral hemorrhage"),
    "环形强化": ("环形强化", "环状强化", "rim enhancement"),
    "强化灶": ("强化灶", "异常强化", "enhancement"),
    "边缘模糊": ("边缘模糊", "边界模糊", "ill-defined margin"),
    "脾大": ("脾大", "脾脏增大", "splenomegaly"),
}


def _number(
    value: Any,
    name: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    integer: bool = False,
) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError("E_CONFIG_INVALID", f"{name} 必须是数值", field=name)
    if not math.isfinite(float(value)):
        raise ConfigError("E_CONFIG_INVALID", f"{name} 必须是有限数值", field=name)
    if integer and int(value) != value:
        raise ConfigError("E_CONFIG_INVALID", f"{name} 必须是整数", field=name)
    if minimum is not None and float(value) < minimum:
        raise ConfigError(
            "E_CONFIG_INVALID",
            f"{name} 必须大于等于 {minimum}",
            field=name,
            value=value,
        )
    if maximum is not None and float(value) > maximum:
        raise ConfigError(
            "E_CONFIG_INVALID",
            f"{name} 必须小于等于 {maximum}",
            field=name,
            value=value,
        )
    return int(value) if integer else float(value)


def _lexicon(
    supplied: Any,
    default: Mapping[str, tuple[str, ...]],
    field_name: str,
) -> dict[str, tuple[str, ...]]:
    if supplied is None:
        return dict(default)
    if not isinstance(supplied, Mapping):
        raise ConfigError(
            "E_CONFIG_INVALID",
            f"{field_name} 必须是 主题->别名列表 的对象",
            field=field_name,
        )

    merged = dict(default)
    for canonical, aliases in supplied.items():
        if not isinstance(canonical, str) or not canonical.strip():
            raise ConfigError(
                "E_CONFIG_INVALID",
                f"{field_name} 存在空主题名",
                field=field_name,
            )
        if isinstance(aliases, str):
            aliases = [aliases]
        if not isinstance(aliases, (list, tuple)) or not aliases:
            raise ConfigError(
                "E_CONFIG_INVALID",
                f"{field_name}.{canonical} 的别名必须是非空列表",
                field=field_name,
                topic=canonical,
            )
        cleaned: list[str] = []
        for alias in aliases:
            if not isinstance(alias, str) or not alias.strip():
                raise ConfigError(
                    "E_CONFIG_INVALID",
                    f"{field_name}.{canonical} 含空别名",
                    field=field_name,
                    topic=canonical,
                )
            # A one-character CJK alias creates accidental substring hits
            # (for example 肝 inside 肝门). Require a complete topic phrase.
            if len("".join(alias.split())) == 1 and _is_cjk(alias):
                raise ConfigError(
                    "E_CONFIG_INVALID",
                    f"{field_name}.{canonical} 不允许单字中文别名: {alias}",
                    field=field_name,
                    alias=alias,
                )
            cleaned.append(alias)
        merged[canonical] = tuple(cleaned)
    return merged


def _is_cjk(value: str) -> bool:
    return any("\u3400" <= char <= "\u9fff" for char in value)


@dataclass
class ExplorationConfig:
    daily_exploration_budget: int = 3
    display_slots: int = 4
    body_weight: float = 0.35
    sign_weight: float = 0.65
    relevance_floor: float = 0.55
    prior_mix: float = 0.25
    quality_weight: float = 0.65
    freshness_weight: float = 0.35
    freshness_half_life_days: float = 365.0
    sufficient_exposure_count: int = 2
    ucb_weight: float = 0.25
    coverage_gap_weight: float = 0.20
    min_coverage_ratio: float = 0.60
    neglect_exposure_threshold: int = 1
    low_position_threshold: int = 2
    body_lexicon: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_BODY_PARTS)
    )
    sign_lexicon: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_SIGNS)
    )

    def __post_init__(self) -> None:
        if self.body_weight < 0 or self.sign_weight < 0:
            raise ConfigError("E_CONFIG_INVALID", "匹配权重不能为负数")
        if self.body_weight + self.sign_weight <= 0:
            raise ConfigError("E_CONFIG_INVALID", "部位与征象权重之和必须大于 0")
        if self.quality_weight < 0 or self.freshness_weight < 0:
            raise ConfigError("E_CONFIG_INVALID", "先验权重不能为负数")
        if self.quality_weight + self.freshness_weight <= 0:
            raise ConfigError("E_CONFIG_INVALID", "质量与时间先验权重之和必须大于 0")

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "ExplorationConfig":
        if raw is None:
            raw = {}
        if not isinstance(raw, Mapping):
            raise ConfigError("E_CONFIG_INVALID", "配置必须是 JSON 对象")

        try:
            budget_value = raw.get(
                "daily_exploration_budget",
                raw.get("daily_budget", raw.get("exploration_budget", 3)),
            )
            if isinstance(budget_value, bool) or not isinstance(budget_value, int):
                raise ConfigError(
                    "E_BUDGET_INVALID",
                    "daily_exploration_budget 必须是非负整数",
                    field="daily_exploration_budget",
                    value=budget_value,
                )
            if budget_value < 0:
                raise ConfigError(
                    "E_BUDGET_INVALID",
                    "daily_exploration_budget 必须是非负整数",
                    field="daily_exploration_budget",
                    value=budget_value,
                )

            display_value = raw.get("display_slots", raw.get("top_k", 4))
            display_slots = int(
                _number(
                    display_value,
                    "display_slots",
                    minimum=1,
                    integer=True,
                )
            )
            body_weight = float(
                _number(raw.get("body_weight", 0.35), "body_weight", minimum=0)
            )
            sign_weight = float(
                _number(raw.get("sign_weight", 0.65), "sign_weight", minimum=0)
            )
            relevance_floor = float(
                _number(
                    raw.get("relevance_floor", 0.55),
                    "relevance_floor",
                    minimum=0,
                    maximum=1,
                )
            )
            prior_mix = float(
                _number(
                    raw.get("prior_mix", 0.25),
                    "prior_mix",
                    minimum=0,
                    maximum=1,
                )
            )
            quality_weight = float(
                _number(
                    raw.get("quality_weight", 0.65), "quality_weight", minimum=0
                )
            )
            freshness_weight = float(
                _number(
                    raw.get("freshness_weight", 0.35),
                    "freshness_weight",
                    minimum=0,
                )
            )
            half_life = float(
                _number(
                    raw.get("freshness_half_life_days", 365.0),
                    "freshness_half_life_days",
                    minimum=0.1,
                )
            )
            sufficient_exposures = int(
                _number(
                    raw.get("sufficient_exposure_count", 2),
                    "sufficient_exposure_count",
                    minimum=1,
                    integer=True,
                )
            )
            ucb_weight = float(
                _number(raw.get("ucb_weight", 0.25), "ucb_weight", minimum=0)
            )
            gap_weight = float(
                _number(
                    raw.get("coverage_gap_weight", 0.20),
                    "coverage_gap_weight",
                    minimum=0,
                )
            )
            min_coverage = float(
                _number(
                    raw.get("min_coverage_ratio", 0.60),
                    "min_coverage_ratio",
                    minimum=0,
                    maximum=1,
                )
            )
            neglect_threshold = int(
                _number(
                    raw.get("neglect_exposure_threshold", 1),
                    "neglect_exposure_threshold",
                    minimum=0,
                    integer=True,
                )
            )
            low_position = int(
                _number(
                    raw.get("low_position_threshold", 2),
                    "low_position_threshold",
                    minimum=1,
                    integer=True,
                )
            )

            lexicon_raw = raw.get("lexicon", {})
            if lexicon_raw is None:
                lexicon_raw = {}
            if not isinstance(lexicon_raw, Mapping):
                raise ConfigError("E_CONFIG_INVALID", "lexicon 必须是 JSON 对象")
            body_lexicon = _lexicon(
                lexicon_raw.get("body_parts"),
                DEFAULT_BODY_PARTS,
                "lexicon.body_parts",
            )
            sign_lexicon = _lexicon(
                lexicon_raw.get("signs"),
                DEFAULT_SIGNS,
                "lexicon.signs",
            )

            config = cls(
                daily_exploration_budget=budget_value,
                display_slots=display_slots,
                body_weight=body_weight,
                sign_weight=sign_weight,
                relevance_floor=relevance_floor,
                prior_mix=prior_mix,
                quality_weight=quality_weight,
                freshness_weight=freshness_weight,
                freshness_half_life_days=half_life,
                sufficient_exposure_count=sufficient_exposures,
                ucb_weight=ucb_weight,
                coverage_gap_weight=gap_weight,
                min_coverage_ratio=min_coverage,
                neglect_exposure_threshold=neglect_threshold,
                low_position_threshold=low_position,
                body_lexicon=body_lexicon,
                sign_lexicon=sign_lexicon,
            )
            return config
        except ConfigError:
            raise
        except (TypeError, ValueError) as exc:
            raise ConfigError("E_CONFIG_INVALID", f"配置值无效: {exc}") from exc

    def as_public_dict(self) -> dict[str, Any]:
        return {
            "daily_exploration_budget": self.daily_exploration_budget,
            "display_slots": self.display_slots,
            "body_weight": self.body_weight,
            "sign_weight": self.sign_weight,
            "relevance_floor": self.relevance_floor,
            "prior_mix": self.prior_mix,
            "quality_weight": self.quality_weight,
            "freshness_weight": self.freshness_weight,
            "freshness_half_life_days": self.freshness_half_life_days,
            "sufficient_exposure_count": self.sufficient_exposure_count,
            "ucb_weight": self.ucb_weight,
            "coverage_gap_weight": self.coverage_gap_weight,
            "min_coverage_ratio": self.min_coverage_ratio,
            "neglect_exposure_threshold": self.neglect_exposure_threshold,
            "low_position_threshold": self.low_position_threshold,
        }
