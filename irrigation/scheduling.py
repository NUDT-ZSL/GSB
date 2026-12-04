"""Priority-sorted irrigation scheduling recommendations."""

from __future__ import annotations

from typing import Any

from .config import CROP_PROFILES, IRRIGATION_PROFILES
from .constants import DEMAND_LABELS_ZH


_LEVEL_RANK = {
    "HIGH": 3.0,
    "REVIEW": 2.5,
    "MEDIUM": 2.0,
    "LOW": 1.0,
}


def _recommendation(
    zone: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    crop = CROP_PROFILES[zone["crop_type"]]
    regime = IRRIGATION_PROFILES[zone["irrigation_regime"]]
    irrigation = zone["irrigation"]
    root_depth = float(zone["root_zone_depth_mm"])
    target = float(irrigation["target_moisture"])
    efficiency = max(1e-6, float(irrigation["efficiency"]))
    max_application = float(irrigation["max_application_mm"])
    expected = float(decision["expected_moisture_physical"])
    level = decision["level"]

    deficit_to_target = max(0.0, target - expected)
    crop_demand_mm = (
        deficit_to_target
        * root_depth
        * float(crop["water_demand"])
        / efficiency
    )
    if level == "HIGH":
        mm = min(max_application, crop_demand_mm)
        action = "立即安排灌溉"
        timing = "当日或下一灌溉班次"
        rationale = (
            "后验期望根区含水低于分区下限阈值，且置信度达到判决下限"
        )
    elif level == "MEDIUM":
        maintenance_cap = max_application * float(
            regime["maintenance_fraction"]
        )
        mm = min(maintenance_cap, crop_demand_mm)
        action = "按灌溉制度补水"
        timing = (
            f"按 {int(irrigation['interval_days'])} 天制度窗口执行"
        )
        rationale = (
            "根区处于适宜区间；结合作物需水与制度维持量安排补水"
        )
    elif level == "LOW":
        mm = 0.0
        action = "暂缓灌溉"
        timing = "无需安排"
        rationale = "期望根区含水高于分区上限阈值，灌溉会加剧过湿"
    else:
        mm = 0.0
        action = "先人工复核再决定灌溉"
        timing = "完成人工复核后"
        rationale = (
            "最高后验概率低于置信度下限，不直接给出确定等级或灌水量"
        )
    volume_m3 = mm * float(zone["area_ha"]) * 10.0
    return {
        "recommended_net_mm": float(mm),
        "recommended_volume_m3": float(volume_m3),
        "action": action,
        "timing": timing,
        "rationale": rationale,
        "crop_type": zone["crop_type"],
        "crop_name_zh": crop["name_zh"],
        "irrigation_regime": zone["irrigation_regime"],
        "target_moisture": target,
        "expected_moisture_physical": expected,
    }


def build_schedule(
    config: dict[str, Any],
    decisions_by_zone: dict[str, dict[str, Any]],
    transitions_by_zone: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for zone in config["zones"]:
        zone_id = zone["zone_id"]
        decisions = decisions_by_zone[zone_id]["daily"]
        current = decisions[-1]
        transitions = transitions_by_zone.get(zone_id, [])
        recent_transitions = transitions[-3:]
        level = current["level"]
        base_rank = _LEVEL_RANK.get(level, 1.0)
        transition_component = min(3, len(recent_transitions)) * 2.0
        priority_score = (
            base_rank * 100.0
            + float(current["confidence"]) * 10.0
            + transition_component
        )
        recommendation = _recommendation(zone, current)
        items.append(
            {
                "zone_id": zone_id,
                "zone_name": zone["name"],
                "crop_type": zone["crop_type"],
                "irrigation_regime": zone["irrigation_regime"],
                "current_date": config["dates"][-1],
                "current_level": level,
                "current_level_zh": DEMAND_LABELS_ZH[level],
                "confidence": float(current["confidence"]),
                "review_required": bool(current["review_required"]),
                "priority_score": float(priority_score),
                "priority_rank": base_rank,
                "priority_reason": (
                    f"等级={level}，置信度={current['confidence']:.4f}，"
                    f"近期跃迁={len(recent_transitions)} 次"
                ),
                "recent_transitions": [
                    {
                        "date": item["transition_date"],
                        "previous_level": item["previous_level"],
                        "new_level": item["new_level"],
                        "primary_trigger_factor": item[
                            "primary_trigger_factor"
                        ],
                        "max_abs_posterior_change": item[
                            "max_abs_posterior_change"
                        ],
                        "near_missing": item["credibility_warning"][
                            "near_missing"
                        ],
                    }
                    for item in recent_transitions
                ],
                **recommendation,
            }
        )
    items.sort(key=lambda item: (-item["priority_score"], item["zone_id"]))
    for rank, item in enumerate(items, start=1):
        item["priority"] = rank

    total_mm_area = sum(
        item["recommended_net_mm"] * (
            next(
                zone["area_ha"]
                for zone in config["zones"]
                if zone["zone_id"] == item["zone_id"]
            )
        )
        for item in items
    )
    total_volume = sum(item["recommended_volume_m3"] for item in items)
    return {
        "as_of_date": config["dates"][-1],
        "ordering_rule": (
            "按需求等级严重度降序，再按当前置信度与近期跃迁次数排序；"
            "REVIEW 项列于 HIGH 之后、MEDIUM 之前并强制人工复核"
        ),
        "items": items,
        "totals": {
            "recommended_net_mm_equivalent_ha": float(total_mm_area),
            "recommended_volume_m3": float(total_volume),
            "zones_requiring_immediate_irrigation": sum(
                1 for item in items if item["current_level"] == "HIGH"
            ),
            "zones_requiring_manual_review": sum(
                1 for item in items if item["review_required"]
            ),
        },
    }
