"""Pure domain rules: setting, valuation, reputation tiers, and negotiation."""

from .errors import bad_request, conflict, not_found
from .util import (
    canonical_json,
    clamp,
    deep_copy,
    finite_number,
    money,
    nearly_equal,
    round_half_up,
)

CLARITY_POINTS = {
    "IF": 10,
    "VVS1": 9,
    "VVS2": 8,
    "VS1": 7,
    "VS2": 6,
    "SI1": 5,
    "SI2": 4,
}
COLOR_POINTS = {
    "D": 10,
    "E": 9,
    "F": 8,
    "G": 7,
    "H": 6,
    "I": 5,
    "J": 4,
}

FACTOR_META = {
    "facet_light": ("切面光效", "facet_light"),
    "clarity": ("净度", "clarity"),
    "color": ("颜色", "color"),
    "carat": ("克拉重", "carat"),
    "craft": ("工艺加成", "craft"),
}


def _factor(key, cents, formula, inputs=None):
    label, _ = FACTOR_META[key]
    return {
        "key": key,
        "label": label,
        "cents": int(cents),
        "amount": money(int(cents)),
        "formula": formula,
        "inputs": inputs or {},
    }


def _defect(
    code,
    source,
    constraint_id,
    observed,
    limit,
    excess,
    severity,
    correctable,
    detail,
    gem_field=None,
    setting_field=None,
):
    return {
        "code": code,
        "source": source,
        "constraint_id": constraint_id,
        "attribution": {
            "source": source,
            "gem_field": gem_field,
            "setting_field": setting_field,
        },
        "observed": observed,
        "limit": limit,
        "excess": excess,
        "severity": round(float(severity), 9),
        "blocking": True,
        "correctable": bool(correctable),
        "detail": detail,
    }


def adjudicate_setting(gem, setting, repair_requested=False):
    """Adjudicate one gem/base pair with transparent, hand-checkable rules."""
    gap = abs(float(gem["facet_angle_deg"]) - float(setting["target_facet_angle_deg"]))
    tolerance = float(setting["angle_tolerance_deg"])
    capacity = float(setting["correction_capacity_deg"])
    raw_defects = []

    if gap > tolerance + 1e-12:
        over = gap - tolerance
        raw_defects.append(
            _defect(
                "ANGLE_TOLERANCE_EXCEEDED",
                "gem+setting",
                "angle_tolerance",
                round(gap, 9),
                tolerance,
                round(over, 9),
                clamp(over / max(tolerance, 1e-9), 0.0, 1.0),
                over <= capacity + 1e-12,
                "宝石切面角度与底座目标角之差超过配合容差。",
                gem_field="facet_angle_deg",
                setting_field="angle_tolerance_deg",
            )
        )

    faces = int(gem["cut_faces"])
    max_faces = int(setting["max_faces"])
    if faces > max_faces:
        over = faces - max_faces
        raw_defects.append(
            _defect(
                "FACET_CAPACITY_EXCEEDED",
                "gem+setting",
                "facet_capacity",
                faces,
                max_faces,
                over,
                clamp(over / max(max_faces, 1), 0.0, 1.0),
                False,
                "切面数超过底座可稳定夹持的切面容量。",
                gem_field="cut_faces",
                setting_field="max_faces",
            )
        )

    carat = float(gem["carat"])
    carat_min = float(setting["carat_min"])
    carat_max = float(setting["carat_max"])
    if carat < carat_min - 1e-12 or carat > carat_max + 1e-12:
        if carat < carat_min:
            over = carat_min - carat
            limit = carat_min
        else:
            over = carat - carat_max
            limit = carat_max
        span = max(carat_max - carat_min, 1e-9)
        raw_defects.append(
            _defect(
                "CARAT_RANGE_VIOLATION",
                "gem+setting",
                "carat_range",
                round(carat, 9),
                {"min": carat_min, "max": carat_max},
                round(over, 9),
                clamp(over / span, 0.0, 1.0),
                False,
                "宝石克拉重落在底座金属承重区间之外。",
                gem_field="carat",
                setting_field="carat_min/carat_max",
            )
        )

    angle_defects = [d for d in raw_defects if d["code"] == "ANGLE_TOLERANCE_EXCEEDED"]
    correction = {
        "requested": bool(repair_requested),
        "attempted": False,
        "success": False,
        "rule_id": "angle_repair_capacity",
        "applied_reduction_deg": 0.0,
        "resolved_defect_codes": [],
        "reason": "NOT_REQUESTED",
    }
    effective_gap = gap
    post_defects = list(raw_defects)

    if repair_requested:
        if not angle_defects:
            correction["reason"] = "NO_ANGLE_DEFECT_TO_CORRECT"
        else:
            defect = angle_defects[0]
            correction["attempted"] = True
            if defect["excess"] <= capacity + 1e-12:
                correction["success"] = True
                correction["reason"] = "REPAIRED_WITHIN_CAPACITY"
                correction["applied_reduction_deg"] = round(gap, 9)
                correction["resolved_defect_codes"] = ["ANGLE_TOLERANCE_EXCEEDED"]
                effective_gap = 0.0
                post_defects = [
                    d for d in post_defects if d["code"] != "ANGLE_TOLERANCE_EXCEEDED"
                ]
            else:
                correction["reason"] = "OVER_CORRECTION_CAPACITY"

    quality_score = 100.0
    if post_defects:
        quality_score -= 35.0
    for defect in post_defects:
        quality_score -= 5.0 + 20.0 * float(defect["severity"])
    if correction["success"]:
        quality_score -= 2.0
    quality_score = clamp(quality_score, 0.0, 100.0)

    resolved = [
        deep_copy(d)
        for d in raw_defects
        if d["code"] in correction["resolved_defect_codes"]
    ]
    return {
        "success": len(post_defects) == 0,
        "fit": {
            "raw_deviation_deg": round(gap, 9),
            "effective_deviation_deg": round(effective_gap, 9),
            "tolerance_deg": tolerance,
            "correction_capacity_deg": capacity,
        },
        "correction": correction,
        "defects_before_repair": raw_defects,
        "defects": post_defects,
        "resolved_defects": resolved,
        "raw_success": len(raw_defects) == 0,
        "quality_score": round(quality_score, 6),
    }


def compute_valuation(
    gem,
    setting,
    effective_gap_deg,
    defects,
    success,
    correction_cost_cents=0,
):
    """Compute integer-cent factors whose sum is the appraisal total."""
    tolerance = float(setting["angle_tolerance_deg"])
    facet_bonus = max(0.0, tolerance - float(effective_gap_deg))
    facet_cents = (
        2500
        + int(gem["cut_faces"]) * 120
        + round_half_up(facet_bonus * 600)
    )
    clarity_points = CLARITY_POINTS[gem["clarity"]]
    color_points = COLOR_POINTS[gem["color"]]
    clarity_cents = clarity_points * 900
    color_cents = color_points * 750
    carat_cents = round_half_up(float(gem["carat"]) * 38000)

    defect_penalty = sum(
        round_half_up(float(d["severity"]) * int(setting["defect_penalty_cents"]))
        for d in defects
    )
    craft_cents = (
        int(setting["base_craft_cents"])
        + (4500 if success else -6000)
        - defect_penalty
        - int(correction_cost_cents)
    )

    factors = [
        _factor(
            "facet_light",
            facet_cents,
            "2500 + cut_faces*120 + round(max(0, tolerance-effective_gap)*600)",
            {
                "cut_faces": gem["cut_faces"],
                "tolerance_deg": tolerance,
                "effective_gap_deg": round(float(effective_gap_deg), 9),
            },
        ),
        _factor(
            "clarity",
            clarity_cents,
            "clarity_points*900",
            {"clarity": gem["clarity"], "points": clarity_points},
        ),
        _factor(
            "color",
            color_cents,
            "color_points*750",
            {"color": gem["color"], "points": color_points},
        ),
        _factor(
            "carat",
            carat_cents,
            "round_half_up(carat*38000)",
            {"carat": float(gem["carat"])},
        ),
        _factor(
            "craft",
            craft_cents,
            "base_craft + success_bonus - defect_penalty - correction_cost",
            {
                "base_craft_cents": int(setting["base_craft_cents"]),
                "success_bonus_cents": 4500 if success else -6000,
                "defect_penalty_cents": defect_penalty,
                "correction_cost_cents": int(correction_cost_cents),
            },
        ),
    ]
    total = sum(item["cents"] for item in factors)
    return {
        "currency": "USD",
        "total_cents": total,
        "total": money(total),
        "factors": factors,
        "factor_sum_cents": total,
        "sum_matches_total": True,
        "defect_codes": [d["code"] for d in defects],
    }


def tier_for_reputation(reputation, tiers):
    """Return the tier containing reputation. Boundaries are lower-inclusive."""
    value = clamp(float(reputation), 0.0, 100.0)
    ordered = sorted(tiers, key=lambda item: float(item["min_reputation"]))
    for index, tier in enumerate(ordered):
        low = float(tier["min_reputation"])
        high = float(tier["max_reputation"])
        is_last = index == len(ordered) - 1
        if value >= low and (value < high or (is_last and value <= high)):
            result = deep_copy(tier)
            result["boundary_rule"] = "min_inclusive_max_exclusive_except_100"
            return result
    raise bad_request("E_NO_REPUTATION_TIER", "reputation has no matching tier")


def interpret_valuation(valuation, circle, reputation):
    """Scale all five factors to a circle-specific interpretation, exactly."""
    multiplier_ppm = (
        1_000_000
        + int(circle.get("valuation_bias_ppm", 0))
        + round_half_up((float(reputation) - 50.0) * 3000)
    )
    multiplier_ppm = int(clamp(multiplier_ppm, 500_000, 1_500_000))
    base_total = int(valuation["total_cents"])
    target_total = round_half_up(base_total * multiplier_ppm / 1_000_000)
    numerators = [
        int(item["cents"]) * multiplier_ppm for item in valuation["factors"]
    ]
    floors = [value // 1_000_000 for value in numerators]
    remainders = [value % 1_000_000 for value in numerators]
    distribute = target_total - sum(floors)
    order = sorted(range(len(floors)), key=lambda i: (-remainders[i], i))
    for index in order[:distribute]:
        floors[index] += 1

    factors = []
    for item, cents in zip(valuation["factors"], floors):
        factors.append(
            {
                "key": item["key"],
                "label": item["label"],
                "cents": int(cents),
                "amount": money(int(cents)),
                "formula": "largest_remainder_scale(source_factor, multiplier_ppm)",
                "source_cents": int(item["cents"]),
            }
        )
    interpreted_sum = sum(item["cents"] for item in factors)
    return {
        "circle_id": circle["circle_id"],
        "circle_name": circle.get("name", circle["circle_id"]),
        "reputation_used": round(float(reputation), 9),
        "valuation_bias_ppm": int(circle.get("valuation_bias_ppm", 0)),
        "reputation_adjustment_ppm": round_half_up((float(reputation) - 50.0) * 3000),
        "multiplier_ppm": multiplier_ppm,
        "total_cents": interpreted_sum,
        "total": money(interpreted_sum),
        "factors": factors,
        "factor_sum_cents": interpreted_sum,
        "sum_matches_total": interpreted_sum == target_total,
    }


def _command_basis(
    tier,
    reputation,
    command,
    cap_cents,
    floor_cents,
    previous_offer,
    counter_rounds,
    standing_counter,
):
    return {
        "tier_id": tier["tier_id"],
        "tier_label": tier.get("label", tier["tier_id"]),
        "reputation": round(float(reputation), 9),
        "tier_bounds": {
            "min_reputation": tier["min_reputation"],
            "max_reputation": tier["max_reputation"],
            "boundary_rule": tier.get(
                "boundary_rule", "min_inclusive_max_exclusive_except_100"
            ),
        },
        "action": command["action"],
        "amount_cents": command.get("amount_cents"),
        "previous_offer_cents": previous_offer,
        "customer_counter_cents": standing_counter,
        "cap_cents": cap_cents,
        "floor_cents": floor_cents,
        "counter_rounds_used": counter_rounds,
        "max_counter_rounds": tier["max_counter_rounds"],
        "boundary_checks": {
            "cap_inclusive": True,
            "floor_inclusive": True,
            "amount_equals_cap_is_deal": (
                command.get("amount_cents") is not None
                and command.get("amount_cents") == cap_cents
            ),
            "amount_equals_floor_is_deal": (
                command.get("amount_cents") is not None
                and command.get("amount_cents") == floor_cents
            ),
        },
    }


def negotiate(value_cents, reputation, tier, commands):
    """Run a seller-command sequence against a reputation-tier price band."""
    value_cents = int(value_cents)
    cap_cents = round_half_up(
        value_cents * int(tier["quote_cap_ratio_ppm"]) / 1_000_000
    )
    floor_cents = round_half_up(
        value_cents * int(tier["seller_floor_ratio_ppm"]) / 1_000_000
    )
    if floor_cents > cap_cents:
        raise bad_request(
            "E_INVALID_TIER_BAND",
            "seller floor exceeds customer cap",
            {"floor_cents": floor_cents, "cap_cents": cap_cents},
        )

    ordered = sorted(enumerate(commands), key=lambda pair: (pair[1].get("seq", pair[0]), pair[0]))
    decisions = []
    final_outcome = "pending"
    deal_price = None
    previous_offer = None
    counter_rounds = 0
    standing_counter = None
    closed = False

    for command_index, command in ordered:
        action = command["action"]
        line = {
            "command_index": command_index,
            "seq": command.get("seq", command_index + 1),
            "action": action,
            "amount_cents": command.get("amount_cents"),
        }
        if closed:
            line.update(
                {
                    "outcome": "not_evaluated",
                    "reason": "NEGOTIATION_ALREADY_CLOSED",
                    "basis": _command_basis(
                        tier,
                        reputation,
                        command,
                        cap_cents,
                        floor_cents,
                        previous_offer,
                        counter_rounds,
                        standing_counter,
                    ),
                }
            )
            decisions.append(line)
            continue

        basis = _command_basis(
            tier,
            reputation,
            command,
            cap_cents,
            floor_cents,
            previous_offer,
            counter_rounds,
            standing_counter,
        )

        if action in ("offer", "concede"):
            amount = int(command["amount_cents"])
            if action == "concede" and previous_offer is not None and amount > previous_offer:
                outcome = "break"
                reason = "CONCESSION_NOT_LOWER"
            elif amount < floor_cents:
                outcome = "break"
                reason = "BELOW_SELLER_FLOOR"
            elif amount <= cap_cents:
                outcome = "deal"
                reason = "AT_OR_BELOW_CAP"
                final_outcome = "deal"
                deal_price = amount
                closed = True
            else:
                counter_rounds += 1
                standing_counter = cap_cents
                if counter_rounds <= int(tier["max_counter_rounds"]):
                    outcome = "concession"
                    reason = "ABOVE_CAP_CUSTOMER_COUNTER"
                else:
                    outcome = "break"
                    reason = "ABOVE_CAP_COUNTER_LIMIT"
                    closed = True
            previous_offer = amount
        elif action == "accept":
            if standing_counter is not None and standing_counter >= floor_cents:
                amount = standing_counter
                reason = "ACCEPTED_STANDING_COUNTER"
            else:
                amount = cap_cents
                reason = "NO_COUNTER_ACCEPTED_TIER_CAP"
            outcome = "deal"
            final_outcome = "deal"
            deal_price = amount
            closed = True
        elif action == "reject":
            amount = None
            outcome = "break"
            reason = "EXPLICIT_REJECT"
            closed = True
        elif action == "hold":
            amount = None
            if standing_counter is not None:
                outcome = "concession"
                reason = "HOLD_WAITING_ON_CUSTOMER_COUNTER"
            else:
                outcome = "break"
                reason = "HOLD_WITHOUT_CUSTOMER_COUNTER"
                closed = True
        else:
            raise bad_request(
                "E_INVALID_NEGOTIATION_ACTION",
                "unsupported negotiation action",
                {"action": action},
            )

        if outcome == "break" and final_outcome != "deal":
            final_outcome = "break"
        elif outcome == "concession" and final_outcome not in ("deal", "break"):
            final_outcome = "concession"
        line.update({"outcome": outcome, "reason": reason, "basis": basis})
        if outcome == "deal":
            line["deal_price_cents"] = deal_price
        decisions.append(line)

    if final_outcome == "pending":
        final_outcome = "break" if not decisions else decisions[-1]["outcome"]
        if final_outcome == "not_evaluated":
            final_outcome = "break"
    return {
        "tier": deep_copy(tier),
        "value_cents": value_cents,
        "cap_cents": cap_cents,
        "cap": money(cap_cents),
        "floor_cents": floor_cents,
        "floor": money(floor_cents),
        "band_formula": "round(value * tier_ratio_ppm / 1_000_000)",
        "commands": decisions,
        "final_outcome": final_outcome,
        "deal_price_cents": deal_price,
        "deal_price": money(deal_price) if deal_price is not None else None,
        "closed": closed,
        "reason": decisions[-1]["reason"] if decisions else "NO_NEGOTIATION_INSTRUCTIONS",
    }


def compare_results(incremental, full, tolerance=1e-12):
    """Recursively locate the first meaningful difference between two results."""

    def walk(left, right, path):
        if isinstance(left, dict) and isinstance(right, dict):
            left_keys = set(left)
            right_keys = set(right)
            for key in sorted(left_keys | right_keys):
                child_path = f"{path}.{key}" if path else key
                if key not in left:
                    return {
                        "path": child_path,
                        "kind": "missing_in_incremental",
                        "incremental": None,
                        "full": right[key],
                    }
                if key not in right:
                    return {
                        "path": child_path,
                        "kind": "missing_in_full",
                        "incremental": left[key],
                        "full": None,
                    }
                difference = walk(left[key], right[key], child_path)
                if difference:
                    return difference
            return None
        if isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                return {
                    "path": f"{path}.length" if path else "length",
                    "kind": "length_mismatch",
                    "incremental": len(left),
                    "full": len(right),
                }
            for index, (left_item, right_item) in enumerate(zip(left, right)):
                difference = walk(left_item, right_item, f"{path}[{index}]")
                if difference:
                    return difference
            return None
        if not nearly_equal(left, right, tolerance):
            return {
                "path": path or "$",
                "kind": "value_mismatch",
                "incremental": left,
                "full": right,
            }
        return None

    return walk(incremental, full, "")


def _entity_map(items, key):
    return {item[key]: item for item in items}


def _canonical(value):
    return canonical_json(value)


def diff_payloads(parent, current):
    """Describe direct instruction/sample changes and coarse dirty roots."""
    direct_orders = set()
    reasons = {}
    normalization_circles = set()

    parent_orders = _entity_map(parent.get("orders", []), "order_id")
    current_orders = _entity_map(current.get("orders", []), "order_id")
    for order_id in sorted(set(parent_orders) | set(current_orders)):
        if order_id not in parent_orders:
            direct_orders.add(order_id)
            reasons.setdefault(order_id, []).append("ORDER_ADDED")
            normalization_circles.add(
                current_orders[order_id]["customer_circle_id"]
            )
        elif order_id not in current_orders:
            direct_orders.add(order_id)
            reasons.setdefault(order_id, []).append("ORDER_REMOVED")
            normalization_circles.add(
                parent_orders[order_id]["customer_circle_id"]
            )
        elif _canonical(parent_orders[order_id]) != _canonical(current_orders[order_id]):
            direct_orders.add(order_id)
            reasons.setdefault(order_id, []).append("ORDER_CHANGED")
            old_target = parent_orders[order_id].get("customer_circle_id")
            new_target = current_orders[order_id].get("customer_circle_id")
            if old_target != new_target:
                if old_target is not None:
                    normalization_circles.add(old_target)
                if new_target is not None:
                    normalization_circles.add(new_target)

    # Delivery impulses are normalized by the number of orders targeting a
    # circle. Adding/removing/moving an order changes that denominator for every
    # order on the same circle, including orders earlier in the sequence.
    for circle_id in normalization_circles:
        for order in list(parent_orders.values()) + list(current_orders.values()):
            if order.get("customer_circle_id") == circle_id:
                order_id = order["order_id"]
                direct_orders.add(order_id)
                reasons.setdefault(order_id, []).append(
                    f"ORDER_COUNT_NORMALIZATION_CHANGED:{circle_id}"
                )

    parent_gems = _entity_map(parent.get("gems", []), "gem_id")
    current_gems = _entity_map(current.get("gems", []), "gem_id")
    changed_gems = {
        gem_id
        for gem_id in set(parent_gems) | set(current_gems)
        if _canonical(parent_gems.get(gem_id)) != _canonical(current_gems.get(gem_id))
    }
    for gem_id in changed_gems:
        for order in list(parent_orders.values()) + list(current_orders.values()):
            if order.get("gem_id") == gem_id:
                direct_orders.add(order["order_id"])
                reasons.setdefault(order["order_id"], []).append(f"GEM_CHANGED:{gem_id}")

    parent_settings = _entity_map(parent.get("settings", []), "setting_id")
    current_settings = _entity_map(current.get("settings", []), "setting_id")
    changed_settings = {
        setting_id
        for setting_id in set(parent_settings) | set(current_settings)
        if _canonical(parent_settings.get(setting_id))
        != _canonical(current_settings.get(setting_id))
    }
    for setting_id in changed_settings:
        for order in list(parent_orders.values()) + list(current_orders.values()):
            if order.get("setting_id") == setting_id:
                direct_orders.add(order["order_id"])
                reasons.setdefault(order["order_id"], []).append(
                    f"SETTING_CHANGED:{setting_id}"
                )

    parent_circles = _entity_map(parent.get("circles", []), "circle_id")
    current_circles = _entity_map(current.get("circles", []), "circle_id")
    changed_circles = {
        circle_id
        for circle_id in set(parent_circles) | set(current_circles)
        if _canonical(parent_circles.get(circle_id))
        != _canonical(current_circles.get(circle_id))
    }
    edges_changed = _canonical(parent.get("edges", [])) != _canonical(
        current.get("edges", [])
    )
    tiers_changed = _canonical(parent.get("reputation_tiers", [])) != _canonical(
        current.get("reputation_tiers", [])
    )
    config_changed = _canonical(parent.get("simulation", {})) != _canonical(
        current.get("simulation", {})
    )
    global_changed = edges_changed or tiers_changed or config_changed or bool(changed_circles)
    if global_changed:
        for order_id in current_orders:
            direct_orders.add(order_id)
            reasons.setdefault(order_id, []).append("GLOBAL_GRAPH_OR_CIRCLE_CHANGE")

    return {
        "direct_order_ids": sorted(direct_orders),
        "changed_gem_ids": sorted(changed_gems),
        "changed_setting_ids": sorted(changed_settings),
        "changed_circle_ids": sorted(changed_circles),
        "edges_changed": edges_changed,
        "tiers_changed": tiers_changed,
        "config_changed": config_changed,
        "global_changed": global_changed,
        "reasons": reasons,
        "parent_order_ids": sorted(parent_orders),
        "current_order_ids": sorted(current_orders),
    }


def dependency_closure(parent, current, diff):
    """Compute order/piece/circle closure used by incremental recomputation."""
    current_orders = sorted(
        current.get("orders", []),
        key=lambda order: (int(order.get("sequence", 0)), order["order_id"]),
    )
    parent_orders = _entity_map(parent.get("orders", []), "order_id")
    current_order_map = _entity_map(current.get("orders", []), "order_id")
    direct = set(diff["direct_order_ids"])

    roots = set()
    for order_id in direct:
        order = current_order_map.get(order_id) or parent_orders.get(order_id)
        if order:
            roots.add(order["customer_circle_id"])
    if diff["global_changed"]:
        roots.update(circle["circle_id"] for circle in current.get("circles", []))

    graph = {}
    for edge in current.get("edges", []):
        if float(edge.get("weight", 0)) <= 0:
            continue
        graph.setdefault(edge["from_circle_id"], set()).add(edge["to_circle_id"])

    def reachable(starts, adjacency):
        seen = set(starts)
        stack = list(starts)
        while stack:
            node = stack.pop()
            for other in adjacency.get(node, set()):
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return seen

    forward = reachable(roots, graph)
    reverse_graph = {}
    for source, targets in graph.items():
        for target in targets:
            reverse_graph.setdefault(target, set()).add(source)
    backward = reachable(forward, reverse_graph)
    affected_circles = roots | forward | backward

    earliest_sequence = None
    for order_id in direct:
        order = current_order_map.get(order_id) or parent_orders.get(order_id)
        if order:
            sequence = int(order.get("sequence", 0))
            earliest_sequence = (
                sequence if earliest_sequence is None else min(earliest_sequence, sequence)
            )

    affected_orders = set(direct)
    for order in current_orders:
        if diff["global_changed"]:
            affected_orders.add(order["order_id"])
            continue
        if earliest_sequence is not None and int(order.get("sequence", 0)) < earliest_sequence:
            continue
        target = order["customer_circle_id"]
        target_forward = reachable({target}, graph)
        if target in affected_circles or target_forward & affected_circles:
            affected_orders.add(order["order_id"])

    affected_works = sorted(
        {
            (
                current_order_map.get(order_id) or parent_orders.get(order_id, {})
            ).get("work_id", order_id)
            for order_id in affected_orders
        }
    )
    affected_gems = sorted(
        {
            (
                current_order_map.get(order_id) or parent_orders.get(order_id, {})
            ).get("gem_id", order_id)
            for order_id in affected_orders
        }
    )
    return {
        "changed_order_ids": sorted(direct),
        "root_circle_ids": sorted(roots),
        "affected_circle_ids": sorted(affected_circles),
        "affected_order_ids": sorted(affected_orders),
        "affected_work_ids": affected_works,
        "affected_work_gem_ids": affected_gems,
        "closure_basis": (
            "changed order -> work/gem + setting -> target circle -> forward graph "
            "reachability -> backward propagation entrants -> order sequence interval"
        ),
        "reasons": diff["reasons"],
    }


def validate_payload(payload):
    """Validate a complete snapshot and return it unchanged."""
    if not isinstance(payload, dict):
        raise bad_request("E_INVALID_PAYLOAD", "snapshot payload must be an object")
    for key in ("gems", "settings", "circles", "edges", "orders", "reputation_tiers"):
        if not isinstance(payload.get(key), list):
            raise bad_request("E_INVALID_PAYLOAD", f"{key} must be a list", {"field": key})

    gem_ids = set()
    for gem in payload["gems"]:
        if not isinstance(gem, dict) or not gem.get("gem_id"):
            raise bad_request("E_INVALID_GEM", "gem requires gem_id")
        gem_id = gem["gem_id"]
        if gem_id in gem_ids:
            raise conflict("E_DUPLICATE_GEM", "duplicate gem_id", {"gem_id": gem_id})
        gem_ids.add(gem_id)
        if not isinstance(gem.get("cut_faces"), int) or gem["cut_faces"] <= 0:
            raise bad_request("E_INVALID_GEM", "cut_faces must be a positive integer", {"gem_id": gem_id})
        if not finite_number(gem.get("facet_angle_deg")):
            raise bad_request("E_INVALID_GEM", "facet_angle_deg must be finite", {"gem_id": gem_id})
        if not finite_number(gem.get("carat")):
            raise bad_request("E_INVALID_GEM", "carat must be finite", {"gem_id": gem_id})
        if float(gem["carat"]) < 0:
            raise bad_request("E_NEGATIVE_CARAT", "carat must not be negative", {"gem_id": gem_id})
        if gem.get("clarity") not in CLARITY_POINTS:
            raise bad_request("E_INVALID_GEM", "unknown clarity", {"gem_id": gem_id, "clarity": gem.get("clarity")})
        if gem.get("color") not in COLOR_POINTS:
            raise bad_request("E_INVALID_GEM", "unknown color", {"gem_id": gem_id, "color": gem.get("color")})

    setting_ids = set()
    for setting in payload["settings"]:
        setting_id = setting.get("setting_id") if isinstance(setting, dict) else None
        if not setting_id:
            raise bad_request("E_INVALID_SETTING", "setting requires setting_id")
        if setting_id in setting_ids:
            raise conflict("E_DUPLICATE_SETTING", "duplicate setting_id", {"setting_id": setting_id})
        setting_ids.add(setting_id)
        numeric_fields = (
            "target_facet_angle_deg",
            "angle_tolerance_deg",
            "correction_capacity_deg",
            "carat_min",
            "carat_max",
            "base_craft_cents",
            "defect_penalty_cents",
            "correction_penalty_cents",
        )
        for field in numeric_fields:
            if not finite_number(setting.get(field)):
                raise bad_request("E_INVALID_SETTING", f"{field} must be finite", {"setting_id": setting_id, "field": field})
        if not isinstance(setting.get("max_faces"), int) or setting["max_faces"] <= 0:
            raise bad_request("E_INVALID_SETTING", "max_faces must be positive", {"setting_id": setting_id})
        if setting["angle_tolerance_deg"] < 0 or setting["correction_capacity_deg"] < 0:
            raise bad_request("E_INVALID_SETTING", "tolerances must be non-negative", {"setting_id": setting_id})
        if setting["carat_min"] < 0 or setting["carat_max"] < setting["carat_min"]:
            raise bad_request("E_INVALID_SETTING", "invalid carat range", {"setting_id": setting_id})

    circle_ids = set()
    for circle in payload["circles"]:
        circle_id = circle.get("circle_id") if isinstance(circle, dict) else None
        if not circle_id:
            raise bad_request("E_INVALID_CIRCLE", "circle requires circle_id")
        if circle_id in circle_ids:
            raise conflict("E_DUPLICATE_CIRCLE", "duplicate circle_id", {"circle_id": circle_id})
        circle_ids.add(circle_id)
        for field in ("initial_reputation", "initial_trust", "valuation_bias_ppm"):
            if not finite_number(circle.get(field)):
                raise bad_request("E_INVALID_CIRCLE", f"{field} must be finite", {"circle_id": circle_id, "field": field})
        if not 0 <= float(circle["initial_reputation"]) <= 100:
            raise bad_request("E_INVALID_CIRCLE", "initial_reputation must be in [0,100]", {"circle_id": circle_id})
        if not 0 <= float(circle["initial_trust"]) <= 1:
            raise bad_request("E_INVALID_CIRCLE", "initial_trust must be in [0,1]", {"circle_id": circle_id})

    edge_keys = set()
    for edge in payload["edges"]:
        source = edge.get("from_circle_id")
        target = edge.get("to_circle_id")
        if source not in circle_ids:
            raise bad_request("E_UNKNOWN_CIRCLE", "edge source circle is unknown", {"circle_id": source})
        if target not in circle_ids:
            raise bad_request("E_UNKNOWN_CIRCLE", "edge target circle is unknown", {"circle_id": target})
        if not finite_number(edge.get("weight")) or not 0 <= float(edge["weight"]) <= 1:
            raise bad_request("E_INVALID_EDGE", "edge weight must be in [0,1]", {"edge": edge})
        key = (source, target)
        if key in edge_keys:
            raise conflict("E_DUPLICATE_EDGE", "duplicate circle edge", {"from": source, "to": target})
        edge_keys.add(key)

    tiers = payload["reputation_tiers"]
    if not tiers:
        raise bad_request("E_INVALID_TIER", "at least one reputation tier is required")
    for tier in tiers:
        required = (
            "tier_id",
            "min_reputation",
            "max_reputation",
            "quote_cap_ratio_ppm",
            "seller_floor_ratio_ppm",
            "max_counter_rounds",
        )
        for field in required:
            if field not in tier:
                raise bad_request("E_INVALID_TIER", f"tier missing {field}", {"tier": tier})
        if not finite_number(tier["min_reputation"]) or not finite_number(tier["max_reputation"]):
            raise bad_request("E_INVALID_TIER", "tier bounds must be finite", {"tier": tier})
        if int(tier["max_counter_rounds"]) < 0:
            raise bad_request("E_INVALID_TIER", "max_counter_rounds must be non-negative", {"tier": tier})
        if int(tier["seller_floor_ratio_ppm"]) > int(tier["quote_cap_ratio_ppm"]):
            raise bad_request("E_INVALID_TIER", "seller floor cannot exceed quote cap", {"tier": tier})

    order_ids = set()
    sequences = set()
    valid_actions = {"offer", "concede", "accept", "reject", "hold"}
    for order in payload["orders"]:
        order_id = order.get("order_id") if isinstance(order, dict) else None
        if not order_id:
            raise bad_request("E_INVALID_ORDER", "order requires order_id")
        if order_id in order_ids:
            raise conflict("E_DUPLICATE_ORDER", "duplicate order_id", {"order_id": order_id})
        order_ids.add(order_id)
        sequence = order.get("sequence")
        if not isinstance(sequence, int):
            raise bad_request("E_INVALID_ORDER", "sequence must be an integer", {"order_id": order_id})
        if sequence in sequences:
            raise conflict("E_DUPLICATE_SEQUENCE", "duplicate order sequence", {"sequence": sequence})
        sequences.add(sequence)
        circle_id = order.get("customer_circle_id")
        if circle_id not in circle_ids:
            raise bad_request("E_UNKNOWN_CIRCLE", "unknown customer circle", {"circle_id": circle_id, "order_id": order_id})
        if order.get("gem_id") not in gem_ids:
            raise not_found("E_UNKNOWN_GEM", "order references an unknown gem", {"gem_id": order.get("gem_id"), "order_id": order_id})
        if order.get("setting_id") not in setting_ids:
            raise not_found("E_UNKNOWN_SETTING", "order references an unknown setting", {"setting_id": order.get("setting_id"), "order_id": order_id})
        if not isinstance(order.get("repair"), bool):
            raise bad_request("E_INVALID_ORDER", "repair must be boolean", {"order_id": order_id})
        commands = order.get("negotiation")
        if not isinstance(commands, list):
            raise bad_request("E_INVALID_ORDER", "negotiation must be a list", {"order_id": order_id})
        seqs = set()
        for index, command in enumerate(commands):
            if not isinstance(command, dict):
                raise bad_request("E_INVALID_NEGOTIATION", "command must be object", {"order_id": order_id, "index": index})
            if command.get("action") not in valid_actions:
                raise bad_request("E_INVALID_NEGOTIATION_ACTION", "unsupported negotiation action", {"order_id": order_id, "action": command.get("action")})
            command_seq = command.get("seq", index + 1)
            if not isinstance(command_seq, int) or command_seq < 0:
                raise bad_request("E_INVALID_NEGOTIATION", "command seq must be a non-negative integer", {"order_id": order_id, "index": index})
            if command_seq in seqs:
                raise conflict("E_DUPLICATE_COMMAND_SEQ", "duplicate negotiation command seq", {"order_id": order_id, "seq": command_seq})
            seqs.add(command_seq)
            if command["action"] in ("offer", "concede"):
                amount = command.get("amount_cents")
                if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
                    raise bad_request("E_INVALID_AMOUNT", "offer/concede requires non-negative integer cents", {"order_id": order_id, "seq": command_seq})

    config = payload.get("simulation", {})
    if config:
        decay = config.get("decay", 0.65)
        if not finite_number(decay) or not 0 <= float(decay) <= 1:
            raise bad_request("E_INVALID_DECAY", "decay must be in [0,1]", {"decay": decay})
        if not isinstance(config.get("max_rounds", 64), int) or int(config.get("max_rounds", 64)) <= 0:
            raise bad_request("E_INVALID_MAX_ROUNDS", "max_rounds must be a positive integer")
        tolerance = config.get("tolerance", 1e-9)
        if not finite_number(tolerance) or tolerance <= 0:
            raise bad_request("E_INVALID_TOLERANCE", "tolerance must be positive")

    return payload


def apply_instruction_operations(payload, operations):
    """Clone a snapshot payload and apply validated player instruction edits."""
    if not isinstance(operations, list) or not operations:
        raise bad_request("E_INVALID_OPERATIONS", "operations must be a non-empty list")
    result = deep_copy(payload)
    orders = _entity_map(result["orders"], "order_id")
    gems = _entity_map(result["gems"], "gem_id")
    circles = _entity_map(result["circles"], "circle_id")

    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise bad_request("E_INVALID_OPERATION", "operation must be an object", {"index": index})
        op = operation.get("op") or operation.get("operation")
        if op == "add_order":
            order = operation.get("order") or {}
            if not isinstance(order, dict):
                raise bad_request(
                    "E_INVALID_ORDER",
                    "add_order.order must be an object",
                    {"index": index},
                )
            order = deep_copy(order)
            order_id = order.get("order_id")
            if not order_id:
                raise bad_request("E_INVALID_ORDER", "add_order requires order_id", {"index": index})
            if order_id in orders:
                raise conflict("E_DUPLICATE_ORDER", "duplicate order_id", {"order_id": order_id})
            if "sequence" not in order:
                order["sequence"] = max((int(o["sequence"]) for o in orders.values()), default=0) + 1
            order.setdefault("repair", False)
            order.setdefault("negotiation", [])
            result["orders"].append(order)
            orders[order_id] = order
        elif op == "update_order":
            order_id = operation.get("order_id")
            if order_id not in orders:
                raise not_found("E_UNKNOWN_ORDER", "unknown order_id", {"order_id": order_id})
            changes = operation.get("changes") or {}
            if not isinstance(changes, dict):
                raise bad_request(
                    "E_INVALID_ORDER",
                    "update_order.changes must be an object",
                    {"order_id": order_id},
                )
            changes = deep_copy(changes)
            allowed = {
                "work_id",
                "customer_circle_id",
                "gem_id",
                "setting_id",
                "repair",
                "negotiation",
                "sequence",
                "note",
            }
            unknown = set(changes) - allowed
            if unknown:
                raise bad_request("E_UNKNOWN_ORDER_FIELD", "unsupported order field", {"fields": sorted(unknown)})
            orders[order_id].update(changes)
        elif op == "update_gem":
            gem_id = operation.get("gem_id")
            if gem_id not in gems:
                raise not_found("E_UNKNOWN_GEM", "unknown gem_id", {"gem_id": gem_id})
            changes = operation.get("changes") or {}
            if not isinstance(changes, dict):
                raise bad_request(
                    "E_INVALID_GEM",
                    "update_gem.changes must be an object",
                    {"gem_id": gem_id},
                )
            changes = deep_copy(changes)
            if "carat" in changes and finite_number(changes["carat"]) and float(changes["carat"]) < 0:
                raise bad_request("E_NEGATIVE_CARAT", "carat must not be negative", {"gem_id": gem_id, "carat": changes["carat"]})
            allowed = {"cut_faces", "facet_angle_deg", "clarity", "color", "carat"}
            unknown = set(changes) - allowed
            if unknown:
                raise bad_request("E_UNKNOWN_GEM_FIELD", "unsupported gem field", {"fields": sorted(unknown)})
            gems[gem_id].update(changes)
        elif op == "update_circle":
            circle_id = operation.get("circle_id")
            if circle_id not in circles:
                raise bad_request("E_UNKNOWN_CIRCLE", "unknown circle_id", {"circle_id": circle_id})
            changes = operation.get("changes") or {}
            if not isinstance(changes, dict):
                raise bad_request(
                    "E_INVALID_CIRCLE",
                    "update_circle.changes must be an object",
                    {"circle_id": circle_id},
                )
            changes = deep_copy(changes)
            allowed = {
                "name",
                "initial_reputation",
                "initial_trust",
                "valuation_bias_ppm",
                "note",
            }
            unknown = set(changes) - allowed
            if unknown:
                raise bad_request("E_UNKNOWN_CIRCLE_FIELD", "unsupported circle field", {"fields": sorted(unknown)})
            circles[circle_id].update(changes)
        elif op == "update_simulation":
            changes = operation.get("changes") or {}
            if not isinstance(changes, dict):
                raise bad_request(
                    "E_INVALID_SIMULATION_CONFIG",
                    "update_simulation.changes must be an object",
                )
            changes = deep_copy(changes)
            result.setdefault("simulation", {}).update(changes)
        else:
            raise bad_request("E_UNKNOWN_OPERATION", "unsupported instruction operation", {"op": op, "index": index})

    validate_payload(result)
    return result
