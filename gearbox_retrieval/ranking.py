"""Layer-preserving fusion re-rank with deterministic tie-breaking."""

from __future__ import annotations

from typing import Any

from .constants import FUSION_WEIGHTS


def _round(value: float) -> float:
    return round(float(value), 6)


def _appearance_score(candidate: dict[str, Any]) -> float:
    value = candidate.get("recall", {}).get("appearance_score")
    return 0.0 if value is None else float(value)


def _fuse(candidate: dict[str, Any]) -> None:
    appearance_score = _appearance_score(candidate)
    adaptation_confidence = float(candidate["validation"]["adaptation_confidence"])
    fusion_score = (
        FUSION_WEIGHTS["appearance"] * appearance_score
        + FUSION_WEIGHTS["adaptation"] * adaptation_confidence
    )
    candidate["adaptation_confidence"] = _round(adaptation_confidence)
    candidate["fusion"] = {
        "score": _round(fusion_score),
        "appearance_score": _round(appearance_score),
        "appearance_weight": FUSION_WEIGHTS["appearance"],
        "adaptation_confidence": _round(adaptation_confidence),
        "adaptation_weight": FUSION_WEIGHTS["adaptation"],
        "formula": (
            f"{FUSION_WEIGHTS['appearance']} * appearance_score + "
            f"{FUSION_WEIGHTS['adaptation']} * adaptation_confidence"
        ),
    }
    candidate["layer"] = (
        "complete" if candidate["validation"]["is_complete"] else "broken"
    )


def _demotion_record(
    candidate: dict[str, Any],
    *,
    appearance_only_rank: int,
    layer_size: int,
    max_appearance: float,
    max_adaptation: float,
) -> dict[str, Any] | None:
    final_rank = int(candidate["layer_rank"])
    if final_rank <= appearance_only_rank:
        return None
    appearance_gap = max(0.0, max_appearance - _appearance_score(candidate))
    adaptation_gap = max(
        0.0,
        max_adaptation - float(candidate["validation"]["adaptation_confidence"]),
    )
    dominant_route = "adaptation" if adaptation_gap >= appearance_gap else "appearance"
    dominant_label = "适配路" if dominant_route == "adaptation" else "外观路"
    reason = (
        f"融合分下调至同层第 {final_rank} 名，由{dominant_label}主导："
        f"外观差 {appearance_gap:.6f}，适配差 {adaptation_gap:.6f}。"
    )
    return {
        "appearance_only_rank": appearance_only_rank,
        "final_layer_rank": final_rank,
        "moved_down": final_rank - appearance_only_rank,
        "dropped_to_layer_end": final_rank == layer_size,
        "dominant_route": dominant_route,
        "dominant_route_label": dominant_label,
        "appearance_deficit": _round(appearance_gap),
        "adaptation_deficit": _round(adaptation_gap),
        "reason": reason,
    }


def rank_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank complete chains before broken chains, then by fused score/id."""

    for candidate in candidates:
        _fuse(candidate)

    layers: dict[str, list[dict[str, Any]]] = {
        "complete": [
            candidate for candidate in candidates if candidate["layer"] == "complete"
        ],
        "broken": [
            candidate for candidate in candidates if candidate["layer"] == "broken"
        ],
    }

    ranked: list[dict[str, Any]] = []
    for layer_name in ("complete", "broken"):
        layer = layers[layer_name]
        appearance_order = sorted(
            layer,
            key=lambda item: (-_appearance_score(item), item["accessory_id"]),
        )
        appearance_rank = {
            item["accessory_id"]: index
            for index, item in enumerate(appearance_order, start=1)
        }
        layer.sort(
            key=lambda item: (-float(item["fusion"]["score"]), item["accessory_id"])
        )
        max_appearance = max((_appearance_score(item) for item in layer), default=0.0)
        max_adaptation = max(
            (float(item["validation"]["adaptation_confidence"]) for item in layer),
            default=0.0,
        )
        for index, candidate in enumerate(layer, start=1):
            candidate["layer_rank"] = index
            candidate["demotion"] = _demotion_record(
                candidate,
                appearance_only_rank=appearance_rank[candidate["accessory_id"]],
                layer_size=len(layer),
                max_appearance=max_appearance,
                max_adaptation=max_adaptation,
            )
        ranked.extend(layer)

    for index, candidate in enumerate(ranked, start=1):
        candidate["rank"] = index
    return ranked
