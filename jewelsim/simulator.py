"""Order-by-order setting, valuation, reputation, and negotiation simulation."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from .domain import (
    adjudicate_setting,
    compare_results,
    compute_valuation,
    dependency_closure,
    diff_payloads,
    interpret_valuation,
    negotiate,
    tier_for_reputation,
    validate_payload,
)
from .errors import bad_request
from .util import clamp, deep_copy, finite_number, round_half_up


@dataclass(frozen=True)
class SimulationConfig:
    decay: float = 0.65
    max_rounds: int = 64
    tolerance: float = 1e-9
    trust_learning_rate: float = 0.03
    trust_min: float = 0.05
    trust_max: float = 0.95
    impulse_clamp: float = 12.0
    schema_version: int = 1

    @classmethod
    def from_payload(cls, payload):
        raw = payload.get("simulation", {}) or {}
        config = cls(
            decay=float(raw.get("decay", cls.decay)),
            max_rounds=int(raw.get("max_rounds", cls.max_rounds)),
            tolerance=float(raw.get("tolerance", cls.tolerance)),
            trust_learning_rate=float(
                raw.get("trust_learning_rate", cls.trust_learning_rate)
            ),
            trust_min=float(raw.get("trust_min", cls.trust_min)),
            trust_max=float(raw.get("trust_max", cls.trust_max)),
            impulse_clamp=float(raw.get("impulse_clamp", cls.impulse_clamp)),
            schema_version=int(raw.get("schema_version", cls.schema_version)),
        )
        config.validate()
        return config

    def validate(self):
        if not finite_number(self.decay) or not 0 <= self.decay <= 1:
            raise bad_request("E_INVALID_DECAY", "decay must be in [0,1]", {"decay": self.decay})
        if not isinstance(self.max_rounds, int) or self.max_rounds <= 0:
            raise bad_request("E_INVALID_MAX_ROUNDS", "max_rounds must be a positive integer")
        if not finite_number(self.tolerance) or self.tolerance <= 0:
            raise bad_request("E_INVALID_TOLERANCE", "tolerance must be positive")
        if not finite_number(self.trust_learning_rate) or self.trust_learning_rate < 0:
            raise bad_request("E_INVALID_TRUST_RATE", "trust_learning_rate must be non-negative")
        if not 0 <= self.trust_min <= self.trust_max <= 1:
            raise bad_request("E_INVALID_TRUST_BOUNDS", "trust bounds must satisfy 0 <= min <= max <= 1")
        if not finite_number(self.impulse_clamp) or self.impulse_clamp <= 0:
            raise bad_request("E_INVALID_IMPULSE_CLAMP", "impulse_clamp must be positive")

    def to_dict(self):
        return {
            "decay": self.decay,
            "max_rounds": self.max_rounds,
            "tolerance": self.tolerance,
            "trust_learning_rate": self.trust_learning_rate,
            "trust_min": self.trust_min,
            "trust_max": self.trust_max,
            "impulse_clamp": self.impulse_clamp,
            "schema_version": self.schema_version,
        }


def _initial_state(payload):
    return {
        circle["circle_id"]: {
            "reputation": float(circle["initial_reputation"]),
            "trust": float(circle["initial_trust"]),
        }
        for circle in payload["circles"]
    }


def _state_public(state):
    return {
        circle_id: {
            "reputation": values["reputation"],
            "trust": values["trust"],
        }
        for circle_id, values in sorted(state.items())
    }


def _state_equal(left, right, tolerance=1e-12):
    if set(left) != set(right):
        return False
    for circle_id in left:
        if abs(left[circle_id]["reputation"] - right[circle_id]["reputation"]) > tolerance:
            return False
        if abs(left[circle_id]["trust"] - right[circle_id]["trust"]) > tolerance:
            return False
    return True


def _tier_map(payload):
    return payload["reputation_tiers"]


def _propagate_delivery(state, payload, impulse, target_circle_id, order_id, config, target_count):
    circles = [item["circle_id"] for item in payload["circles"]]
    outgoing = defaultdict(list)
    for edge in payload["edges"]:
        if float(edge["weight"]) > 0:
            outgoing[edge["from_circle_id"]].append(
                {
                    "to": edge["to_circle_id"],
                    "weight": float(edge["weight"]),
                    "basis": edge.get("basis", "customer-circle influence edge"),
                }
            )
    for source in outgoing:
        outgoing[source].sort(key=lambda item: item["to"])

    normalization = max(1, int(target_count))
    normalized_impulse = float(impulse) / normalization
    pending = {target_circle_id: normalized_impulse}
    rounds = []
    path_contributions = [
        {
            "order_id": order_id,
            "round": 1,
            "kind": "direct_delivery",
            "path": [target_circle_id],
            "to_circle_id": target_circle_id,
            "input_signal": normalized_impulse,
            "contribution": normalized_impulse,
            "basis": {
                "formula": "order_impulse / orders_targeting_circle",
                "order_impulse": round(float(impulse), 12),
                "orders_targeting_circle": normalization,
            },
        }
    ]
    converged = False
    error = None

    for round_number in range(1, config.max_rounds + 1):
        delta = {circle_id: 0.0 for circle_id in circles}
        for circle_id, amount in pending.items():
            delta[circle_id] = delta.get(circle_id, 0.0) + float(amount)

        reputation_after = {}
        trust_after = {}
        clamped_circles = []
        for circle_id in circles:
            before_rep = state[circle_id]["reputation"]
            before_trust = state[circle_id]["trust"]
            unclamped_rep = before_rep + delta[circle_id]
            after_rep = clamp(unclamped_rep, 0.0, 100.0)
            if abs(after_rep - unclamped_rep) > 1e-12:
                clamped_circles.append(circle_id)
            signal = delta[circle_id]
            trust_delta = config.trust_learning_rate * signal / (1.0 + abs(signal))
            after_trust = clamp(
                before_trust + trust_delta, config.trust_min, config.trust_max
            )
            state[circle_id]["reputation"] = after_rep
            state[circle_id]["trust"] = after_trust
            reputation_after[circle_id] = after_rep
            trust_after[circle_id] = after_trust

        next_pending = defaultdict(float)
        for source, amount in pending.items():
            if abs(float(amount)) <= 0.0:
                continue
            for edge in outgoing.get(source, []):
                contribution = (
                    float(amount) * edge["weight"] * config.decay * trust_after[source]
                )
                if abs(contribution) <= 0.0:
                    continue
                next_pending[edge["to"]] += contribution
                path_contributions.append(
                    {
                        "order_id": order_id,
                        "round": round_number + 1,
                        "kind": "edge_transmission",
                        "path": [source, edge["to"]],
                        "from_circle_id": source,
                        "to_circle_id": edge["to"],
                        "input_signal": float(amount),
                        "edge_weight": edge["weight"],
                        "decay": config.decay,
                        "trust": round(trust_after[source], 12),
                        "contribution": contribution,
                        "basis": {
                            "formula": "input_signal * edge_weight * decay * trust",
                            "edge_basis": edge["basis"],
                            "edge_weight": edge["weight"],
                            "decay": config.decay,
                            "trust_after_round": round(trust_after[source], 12),
                        },
                    }
                )

        next_residual = max((abs(value) for value in next_pending.values()), default=0.0)
        rounds.append(
            {
                "round": round_number,
                "delta": {
                    circle_id: round(delta[circle_id], 12) for circle_id in circles
                },
                "reputation": {
                    circle_id: round(reputation_after[circle_id], 12)
                    for circle_id in circles
                },
                "trust": {
                    circle_id: round(trust_after[circle_id], 12)
                    for circle_id in circles
                },
                "applied_residual": round(
                    max((abs(value) for value in delta.values()), default=0.0), 12
                ),
                "next_residual": round(next_residual, 12),
                "clamped_circles": clamped_circles,
            }
        )
        if next_residual <= config.tolerance:
            converged = True
            break
        pending = dict(next_pending)

    if not converged:
        last_residual = rounds[-1]["next_residual"] if rounds else 0.0
        error = {
            "code": "E_PROPAGATION_NOT_CONVERGED",
            "message": "reputation propagation exceeded max_rounds",
            "details": {
                "order_id": order_id,
                "max_rounds": config.max_rounds,
                "last_residual": last_residual,
                "tolerance": config.tolerance,
                "decay": config.decay,
            },
        }

    return {
        "target_circle_id": target_circle_id,
        "impulse_points": round(float(impulse), 12),
        "normalization": {
            "orders_targeting_circle": normalization,
            "normalized_impulse": round(normalized_impulse, 12),
        },
        "converged": converged,
        "error": error,
        "round_count": len(rounds),
        "rounds": rounds,
        "path_contributions": path_contributions,
        "final_reputation": {
            circle_id: round(state[circle_id]["reputation"], 12)
            for circle_id in circles
        },
        "final_trust": {
            circle_id: round(state[circle_id]["trust"], 12)
            for circle_id in circles
        },
    }


def _repair_effect(pre_valuation, post_valuation, adjudication):
    pre_by_key = {item["key"]: item["cents"] for item in pre_valuation["factors"]}
    post_by_key = {item["key"]: item["cents"] for item in post_valuation["factors"]}
    factors = []
    for key in ("facet_light", "clarity", "color", "carat", "craft"):
        factors.append(
            {
                "key": key,
                "pre_cents": pre_by_key[key],
                "post_cents": post_by_key[key],
                "delta_cents": post_by_key[key] - pre_by_key[key],
            }
        )
    return {
        "requested": adjudication["correction"]["requested"],
        "successful": adjudication["correction"]["success"],
        "pre_repair_total_cents": pre_valuation["total_cents"],
        "post_repair_total_cents": post_valuation["total_cents"],
        "delta_total_cents": (
            post_valuation["total_cents"] - pre_valuation["total_cents"]
        ),
        "factors": factors,
        "resolved_defect_codes": adjudication["correction"][
            "resolved_defect_codes"
        ],
    }


def _delivery_impulse(adjudication, negotiation, config):
    quality_component = (float(adjudication["quality_score"]) - 65.0) / 12.0
    margin_ratio = 0.0
    if negotiation["final_outcome"] == "deal":
        band = max(1, negotiation["cap_cents"] - negotiation["floor_cents"])
        margin_ratio = clamp(
            (negotiation["deal_price_cents"] - negotiation["floor_cents"]) / band,
            0.0,
            1.0,
        )
        negotiation_component = 2.0 + 2.0 * margin_ratio
        negotiation_reason = "DEAL_MARGIN"
    elif negotiation["final_outcome"] == "break":
        negotiation_component = -6.0
        negotiation_reason = "NEGOTIATION_BREAK"
    else:
        negotiation_component = 0.0
        negotiation_reason = "CONCESSION_WITHOUT_DEAL"
    unclamped = quality_component + negotiation_component
    impulse = clamp(unclamped, -config.impulse_clamp, config.impulse_clamp)
    return {
        "impulse_points": round(impulse, 12),
        "quality_component": round(quality_component, 12),
        "negotiation_component": round(negotiation_component, 12),
        "deal_margin_ratio": round(margin_ratio, 12),
        "basis": {
            "formula": "clamp((quality_score-65)/12 + negotiation_effect, +/-impulse_clamp)",
            "quality_score": adjudication["quality_score"],
            "negotiation_effect": round(negotiation_component, 12),
            "negotiation_reason": negotiation_reason,
            "impulse_clamp": config.impulse_clamp,
        },
    }


def _evaluate_order(
    payload,
    order,
    state,
    config,
    target_count,
    gems,
    settings,
):
    gem = gems[order["gem_id"]]
    setting = settings[order["setting_id"]]
    adjudication = adjudicate_setting(gem, setting, bool(order["repair"]))
    raw_gap = adjudication["fit"]["raw_deviation_deg"]
    effective_gap = adjudication["fit"]["effective_deviation_deg"]

    pre_valuation = compute_valuation(
        gem,
        setting,
        raw_gap,
        adjudication["defects_before_repair"],
        adjudication["raw_success"],
        correction_cost_cents=0,
    )
    correction_cost = (
        int(setting.get("correction_penalty_cents", 0))
        if adjudication["correction"]["success"]
        else 0
    )
    post_valuation = compute_valuation(
        gem,
        setting,
        effective_gap,
        adjudication["defects"],
        adjudication["success"],
        correction_cost_cents=correction_cost,
    )

    interpretations = []
    for circle in payload["circles"]:
        reputation = state[circle["circle_id"]]["reputation"]
        interpreted = interpret_valuation(post_valuation, circle, reputation)
        interpreted["tier"] = tier_for_reputation(
            reputation, payload["reputation_tiers"]
        )
        interpretations.append(interpreted)
    interpretation_by_circle = {
        item["circle_id"]: item for item in interpretations
    }
    target_interpretation = interpretation_by_circle[order["customer_circle_id"]]
    target_reputation = state[order["customer_circle_id"]]["reputation"]
    tier = tier_for_reputation(target_reputation, payload["reputation_tiers"])
    negotiation = negotiate(
        target_interpretation["total_cents"],
        target_reputation,
        tier,
        order["negotiation"],
    )
    negotiation["entry_reputation"] = round(target_reputation, 12)
    negotiation["entry_trust"] = round(
        state[order["customer_circle_id"]]["trust"], 12
    )

    delivery_impulse = _delivery_impulse(adjudication, negotiation, config)
    entry_state = _state_public(state)
    propagation = _propagate_delivery(
        state,
        payload,
        delivery_impulse["impulse_points"],
        order["customer_circle_id"],
        order["order_id"],
        config,
        target_count,
    )

    return {
        "order_id": order["order_id"],
        "work_id": order.get("work_id", order["order_id"]),
        "sequence": int(order["sequence"]),
        "customer_circle_id": order["customer_circle_id"],
        "instruction": {
            "gem_id": order["gem_id"],
            "setting_id": order["setting_id"],
            "repair": bool(order["repair"]),
            "negotiation": deep_copy(order["negotiation"]),
            "note": order.get("note"),
        },
        "gem": deep_copy(gem),
        "setting_table": deep_copy(setting),
        "setting": adjudication,
        "valuation": post_valuation,
        "valuation_pre_repair": pre_valuation,
        "repair_effect": _repair_effect(
            pre_valuation, post_valuation, adjudication
        ),
        "interpretations": interpretations,
        "target_interpretation": target_interpretation,
        "negotiation": negotiation,
        "delivery": {
            "impulse": delivery_impulse,
            "reputation_propagation": propagation,
        },
        "entry_circle_state": entry_state,
        "circle_state_after": _state_public(state),
    }


def _simulate(payload, config=None, cached_result=None, dirty_order_ids=None):
    validate_payload(payload)
    config = config or SimulationConfig.from_payload(payload)
    config.validate()
    gems = {gem["gem_id"]: gem for gem in payload["gems"]}
    settings = {setting["setting_id"]: setting for setting in payload["settings"]}
    order_counts = Counter(order["customer_circle_id"] for order in payload["orders"])
    orders = sorted(
        payload["orders"],
        key=lambda order: (int(order["sequence"]), order["order_id"]),
    )
    cached_orders = {}
    if cached_result:
        cached_orders = {
            order["order_id"]: order for order in cached_result.get("orders", [])
        }
    dirty = set(dirty_order_ids or [])
    state = _initial_state(payload)
    results = []
    recomputed = []
    reused = []
    errors = []

    for order in orders:
        cached = cached_orders.get(order["order_id"])
        can_reuse = (
            cached is not None
            and order["order_id"] not in dirty
            and _state_equal(state, cached.get("entry_circle_state", {}))
        )
        if can_reuse:
            order_result = deep_copy(cached)
            state = {
                circle_id: {
                    "reputation": float(values["reputation"]),
                    "trust": float(values["trust"]),
                }
                for circle_id, values in order_result["circle_state_after"].items()
            }
            reused.append(order["order_id"])
        else:
            order_result = _evaluate_order(
                payload,
                order,
                state,
                config,
                order_counts[order["customer_circle_id"]],
                gems,
                settings,
            )
            recomputed.append(order["order_id"])
        propagation = order_result["delivery"]["reputation_propagation"]
        if propagation.get("error"):
            errors.append(deep_copy(propagation["error"]))
        results.append(order_result)

    circle_history = defaultdict(list)
    for order_result in results:
        for round_item in order_result["delivery"]["reputation_propagation"]["rounds"]:
            for circle_id in state:
                circle_history[circle_id].append(
                    {
                        "order_id": order_result["order_id"],
                        "round": round_item["round"],
                        "delta": round_item["delta"][circle_id],
                        "reputation": round_item["reputation"][circle_id],
                        "trust": round_item["trust"][circle_id],
                        "residual": round_item["next_residual"],
                    }
                )

    circle_meta = {circle["circle_id"]: circle for circle in payload["circles"]}
    final_circle_state = {}
    for circle_id in sorted(state):
        final_circle_state[circle_id] = {
            "circle_id": circle_id,
            "name": circle_meta[circle_id].get("name", circle_id),
            "final_reputation": round(state[circle_id]["reputation"], 12),
            "final_trust": round(state[circle_id]["trust"], 12),
            "final_tier": tier_for_reputation(
                state[circle_id]["reputation"], payload["reputation_tiers"]
            ),
            "history": circle_history[circle_id],
        }

    deals = [
        result
        for result in results
        if result["negotiation"]["final_outcome"] == "deal"
    ]
    breaks = [
        result
        for result in results
        if result["negotiation"]["final_outcome"] == "break"
    ]
    result = {
        "schema_version": 1,
        "seed": payload.get("seed"),
        "config": config.to_dict(),
        "status": "ok" if not errors else "error",
        "errors": errors,
        "summary": {
            "order_count": len(results),
            "circle_count": len(payload["circles"]),
            "setting_success_count": sum(
                1 for item in results if item["setting"]["success"]
            ),
            "repair_success_count": sum(
                1 for item in results if item["setting"]["correction"]["success"]
            ),
            "deal_count": len(deals),
            "break_count": len(breaks),
            "concession_count": sum(
                1
                for item in results
                if item["negotiation"]["final_outcome"] == "concession"
            ),
            "total_appraised_cents": sum(
                item["valuation"]["total_cents"] for item in results
            ),
            "total_deal_cents": sum(
                item["negotiation"]["deal_price_cents"] or 0 for item in deals
            ),
            "propagation_error_count": len(errors),
        },
        "orders": results,
        "final_circle_state": final_circle_state,
    }
    metadata = {
        "recomputed_order_ids": recomputed,
        "reused_order_ids": reused,
        "computed_order_count": len(recomputed),
        "reused_order_count": len(reused),
    }
    return result, metadata


def simulate(payload, config=None, snapshot_id=None):
    """Run a complete deterministic simulation from the initial circle state."""
    result, metadata = _simulate(payload, config=config)
    result["snapshot_id"] = snapshot_id
    result["run_mode"] = "full"
    result["recompute"] = metadata
    return result


def _count_leaves(value):
    if isinstance(value, dict):
        return sum(_count_leaves(item) for item in value.values())
    if isinstance(value, list):
        return sum(_count_leaves(item) for item in value)
    return 1


def compare_incremental_and_full(
    payload,
    parent_payload,
    parent_result,
    config=None,
    snapshot_id=None,
):
    """Re-run only the dependency closure, then compare every domain field."""
    config = config or SimulationConfig.from_payload(payload)
    diff = diff_payloads(parent_payload, payload)
    closure = dependency_closure(parent_payload, payload, diff)
    incremental, incremental_meta = _simulate(
        payload,
        config=config,
        cached_result=parent_result,
        dirty_order_ids=closure["affected_order_ids"],
    )
    full, full_meta = _simulate(payload, config=config)

    incremental["snapshot_id"] = snapshot_id
    incremental["run_mode"] = "incremental"
    incremental["recompute"] = incremental_meta
    full["snapshot_id"] = snapshot_id
    full["run_mode"] = "full"
    full["recompute"] = full_meta

    incremental_domain = deep_copy(incremental)
    full_domain = deep_copy(full)
    for item in (incremental_domain, full_domain):
        item.pop("run_mode", None)
        item.pop("recompute", None)
    first_difference = compare_results(incremental_domain, full_domain)

    consistency = {
        "identical": first_difference is None,
        "compared_items": _count_leaves(full_domain),
        "first_difference": first_difference,
        "mismatch_count": 0 if first_difference is None else 1,
        "comparison_scope": (
            "snapshot/orders/setting valuation/repair deltas/interpretations/"
            "negotiation decisions/propagation rounds/path contributions/final state"
        ),
    }
    return {
        "snapshot_id": snapshot_id,
        "incremental": incremental,
        "full": full,
        "consistency": consistency,
        "dependency_closure": closure,
        "diff": diff,
        "incremental_recompute": incremental_meta,
        "full_recompute": full_meta,
    }


def synthetic_scale_sample(seed, circle_count, orders_per_circle):
    """Build a repeatable scale-family sample whose C-00 root stays comparable."""
    from .samplegen import generate_scale_family_sample

    return generate_scale_family_sample(
        seed, circle_count=circle_count, orders_per_circle=orders_per_circle
    )
