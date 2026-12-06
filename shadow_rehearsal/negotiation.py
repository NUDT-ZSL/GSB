"""声誉分值 + 信任度 -> 交涉档位裁决。

决策分值：
``score = round(w_rep * mean(rep_refs) + w_trust * trust_scale * mean(trust_refs),
                score_round_digits)``
其中 ``w_rep + w_trust = 1``，信任度按 ``trust_scale=100`` 放大到百分制。

边界规则（预定且可复现）：``boundary_rule = lower_inclusive_take_upper``，
即档位区间为 ``[b_k, b_{k+1})``；当分值恰等于边界 ``b`` 时归入以 ``b``
为下界的更高一档，并在结果中记录 ``boundary_hit = b`` 与命中规则。
"""

from __future__ import annotations
from typing import Any

from .config import BOUNDARY_SCORE_DIGITS


def compute_decision_score(
    rep_basis: float, trust_basis: float, tier_cfg: dict[str, Any]
) -> tuple[float, float]:
    weights = tier_cfg["score_weights"]
    trust_scale = float(tier_cfg.get("trust_scale", 100.0))
    digits = int(tier_cfg.get("score_round_digits", BOUNDARY_SCORE_DIGITS))
    raw = (
        float(weights["reputation"]) * float(rep_basis)
        + float(weights["trust"]) * trust_scale * float(trust_basis)
    )
    return raw, round(raw, digits)


def map_score_to_tier(
    score: float, tier_cfg: dict[str, Any]
) -> dict[str, Any]:
    """把量化后的决策分值映射到唯一档位，并报告命中的边界。"""
    boundaries = [float(b) for b in tier_cfg["boundaries"]]
    tiers = tier_cfg["tiers"]
    rule = tier_cfg.get("boundary_rule", "lower_inclusive_take_upper")
    digits = int(tier_cfg.get("score_round_digits", BOUNDARY_SCORE_DIGITS))
    quantized = round(float(score), digits)

    boundary_hit = None
    for boundary in boundaries:
        if round(boundary, digits) == quantized:
            boundary_hit = boundary
            break

    if rule == "lower_inclusive_take_upper":
        tier_index = sum(1 for boundary in boundaries if quantized >= boundary)
    elif rule == "upper_inclusive_take_lower":
        tier_index = sum(1 for boundary in boundaries if quantized > boundary)
    else:
        raise ValueError(f"未知边界规则：{rule}")
    tier_index = min(tier_index, len(tiers) - 1)
    tier = tiers[tier_index]
    return {
        "verdict_code": tier["code"],
        "verdict_label": tier["label"],
        "tier_index": tier_index,
        "boundary_hit": boundary_hit,
        "boundary_rule": rule,
        "boundary_rule_desc": tier_cfg.get("boundary_rule_desc", ""),
        "tier_interval": [tier.get("min"), tier.get("max")],
    }


def adjudicate_instruction(
    instruction: dict[str, Any],
    final_states: dict[str, dict[str, float]],
    tier_cfg: dict[str, Any],
) -> dict[str, Any]:
    refs = list(instruction["circle_refs"])
    rep_values = [float(final_states[cid]["reputation"]) for cid in refs]
    trust_values = [float(final_states[cid]["trust"]) for cid in refs]
    rep_basis = sum(rep_values) / len(rep_values)
    trust_basis = sum(trust_values) / len(trust_values)
    score_raw, score = compute_decision_score(rep_basis, trust_basis, tier_cfg)
    mapping = map_score_to_tier(score, tier_cfg)
    return {
        "instruction_id": instruction["id"],
        "instruction_title": instruction.get("title", ""),
        "circle_refs": refs,
        "basis_reputation": round(rep_basis, 9),
        "basis_trust": round(trust_basis, 9),
        "decision_score_raw": score_raw,
        "decision_score": score,
        "verdict_code": mapping["verdict_code"],
        "verdict_label": mapping["verdict_label"],
        "tier_index": mapping["tier_index"],
        "tier_interval": mapping["tier_interval"],
        "boundary_hit": mapping["boundary_hit"],
        "boundary_rule": mapping["boundary_rule"],
        "boundary_rule_desc": mapping["boundary_rule_desc"],
        "impact": float(instruction.get("impact", 0.0)),
    }


def adjudicate_all(
    sample: dict[str, Any], final_states: dict[str, dict[str, float]]
) -> list[dict[str, Any]]:
    tier_cfg = sample["negotiation_tiers"]
    return [
        adjudicate_instruction(instruction, final_states, tier_cfg)
        for instruction in sample["instructions"]
    ]
