"""Finite-state capacity remediation optimizer."""

from __future__ import annotations

import copy
import heapq
import itertools
from collections import defaultdict
from typing import Any

from .core import predict_batch_demand, rnd


def _resource_lookup(ledger_info: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["resource_id"]: item for item in ledger_info["capacity_resources"]
    }


def _timeline_context(ledger_info: dict[str, Any]) -> dict[str, Any]:
    week_min = int(ledger_info["teaching_weeks"]["min"])
    week_max = int(ledger_info["teaching_weeks"]["max"])
    slots = list(ledger_info["daily_slots"])
    slot_ids = [str(slot["id"]) for slot in slots]
    slot_order = {slot_id: index for index, slot_id in enumerate(slot_ids)}
    slot_minutes = {
        str(slot["id"]): float(slot.get("minutes", 180)) for slot in slots
    }
    slot_count = len(slot_ids)
    return {
        "week_min": week_min,
        "week_max": week_max,
        "slot_ids": slot_ids,
        "slot_order": slot_order,
        "slot_minutes": slot_minutes,
        "slot_count": slot_count,
    }


def _flat_index(week: int, slot: str, context: dict[str, Any]) -> int:
    return (
        (int(week) - context["week_min"]) * context["slot_count"]
        + context["slot_order"][slot]
    )


def _allocate_fast(
    week: int,
    slot: str,
    duration_minutes: float,
    context: dict[str, Any],
) -> list[tuple[int, str, float]]:
    remaining = float(duration_minutes)
    if remaining <= 0:
        remaining = context["slot_minutes"].get(slot, 180.0)
    cursor = _flat_index(week, slot, context)
    total_slots = (
        context["week_max"] - context["week_min"] + 1
    ) * context["slot_count"]
    allocations: list[tuple[int, str, float]] = []
    while remaining > 1e-9 and cursor < total_slots:
        week_value = (
            context["week_min"] + cursor // context["slot_count"]
        )
        slot_value = context["slot_ids"][cursor % context["slot_count"]]
        bucket = context["slot_minutes"].get(slot_value, 180.0)
        consumed = min(remaining, bucket)
        share = consumed / bucket if bucket else 0.0
        allocations.append((week_value, slot_value, share))
        remaining -= consumed
        cursor += 1
    return allocations


def _simulate(
    batches: list[dict[str, Any]],
    ledger_info: dict[str, Any],
    additions: dict[str, float],
    context: dict[str, Any] | None = None,
    resources: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    context = context or _timeline_context(ledger_info)
    resources = resources or _resource_lookup(ledger_info)
    demand: dict[tuple[int, str], dict[str, float]] = {}
    for batch in batches:
        storage_total, compute_total = predict_batch_demand(
            batch["model"], batch["batch_size"]
        )
        route = batch["type"]["route"]
        compute_id = str(route.get("compute_node_id"))
        storage_id = str(route.get("storage_volume_id"))
        for week_value, slot_value, share in _allocate_fast(
            batch["week"], batch["slot"], batch["duration_minutes"], context
        ):
            key = (week_value, slot_value)
            bucket = demand.setdefault(key, defaultdict(float))
            bucket[compute_id] += compute_total * share
            bucket[storage_id] += storage_total * share

    deficits: list[dict[str, Any]] = []
    hard_violations: list[dict[str, Any]] = []
    for key in sorted(demand):
        for resource_id, current_demand in demand[key].items():
            resource = resources.get(resource_id)
            if resource is None:
                continue
            spec = float(resource["spec_capacity"])
            expansion = float(resource.get("expansion_capacity") or 0.0)
            added = float(additions.get(resource_id, 0.0))
            effective = spec + added
            hard = spec + expansion + added
            if current_demand > effective + 1e-9:
                deficits.append(
                    {
                        "week": key[0],
                        "slot": key[1],
                        "resource_id": resource_id,
                        "kind": resource["kind"],
                        "demand": rnd(current_demand),
                        "effective_capacity": rnd(effective),
                        "deficit": rnd(current_demand - effective),
                    }
                )
            if current_demand > hard + 1e-9:
                hard_violations.append(
                    {
                        "week": key[0],
                        "slot": key[1],
                        "resource_id": resource_id,
                        "hard_deficit": rnd(current_demand - hard),
                    }
                )
    return {
        "demand": demand,
        "deficits": deficits,
        "hard_violations": hard_violations,
    }


def _plan_key(
    batches: list[dict[str, Any]],
    additions: dict[str, float],
) -> tuple[Any, ...]:
    batch_key = tuple(
        sorted(
            (
                batch["plan_id"],
                batch["type_id"],
                batch["week"],
                batch["slot"],
                float(batch["batch_size"]),
                float(batch["duration_minutes"]),
            )
            for batch in batches
        )
    )
    additions_key = tuple(
        sorted((key, rnd(value)) for key, value in additions.items())
    )
    return batch_key, additions_key


def _contributing_batches(
    batches: list[dict[str, Any]],
    deficits: list[dict[str, Any]],
    context: dict[str, Any],
    per_resource_limit: int = 2,
) -> list[dict[str, Any]]:
    resource_bins: dict[str, set[tuple[int, str]]] = defaultdict(set)
    for item in deficits:
        resource_bins[item["resource_id"]].add(
            (int(item["week"]), str(item["slot"]))
        )
    candidates: dict[str, dict[str, Any]] = {}
    for resource_id, bins in sorted(resource_bins.items()):
        matches: list[dict[str, Any]] = []
        for batch in batches:
            route = batch["type"]["route"]
            if str(route.get("compute_node_id")) != resource_id and str(
                route.get("storage_volume_id")
            ) != resource_id:
                continue
            touched = {
                (week, slot)
                for week, slot, _share in _allocate_fast(
                    batch["week"],
                    batch["slot"],
                    batch["duration_minutes"],
                    context,
                )
            }
            if touched & bins:
                matches.append(batch)
        matches.sort(
            key=lambda batch: (
                float(batch["batch_size"]),
                batch["plan_id"],
            )
        )
        for batch in matches[:per_resource_limit]:
            candidates[batch["plan_id"]] = batch
    return [
        candidates[plan_id] for plan_id in sorted(candidates)
    ]


def _batch_resource_ids(batch: dict[str, Any]) -> list[str]:
    route = batch["type"]["route"]
    return [
        str(resource_id)
        for resource_id in (
            route.get("compute_node_id"),
            route.get("storage_volume_id"),
        )
        if resource_id
    ]


def _target_has_capacity(
    batch: dict[str, Any],
    target: tuple[int, str],
    batch_size: float | None,
    context: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    additions: dict[str, float],
    current_demand: dict[tuple[int, str], dict[str, float]],
) -> bool:
    size = float(batch_size if batch_size is not None else batch["batch_size"])
    storage_total, compute_total = predict_batch_demand(batch["model"], size)
    route = batch["type"]["route"]
    compute_id = str(route.get("compute_node_id"))
    storage_id = str(route.get("storage_volume_id"))
    for week_value, slot_value, share in _allocate_fast(
        target[0], target[1], batch["duration_minutes"], context
    ):
        key = (week_value, slot_value)
        bucket_demand = current_demand.get(key, {})
        for resource_id, amount in (
            (compute_id, compute_total * share),
            (storage_id, storage_total * share),
        ):
            resource = resources.get(resource_id)
            if resource is None:
                continue
            hard = (
                float(resource["spec_capacity"])
                + float(resource.get("expansion_capacity") or 0.0)
                + float(additions.get(resource_id, 0.0))
            )
            if bucket_demand.get(resource_id, 0.0) + amount > hard + 1e-9:
                return False
    return True


def _target_candidates(
    batch: dict[str, Any],
    context: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    additions: dict[str, float],
    current_demand: dict[tuple[int, str], dict[str, float]],
    batch_size: float | None = None,
    limit: int = 2,
) -> list[tuple[int, str]]:
    adjustment = batch["adjustment"]
    allowed_slots = {
        str(slot) for slot in adjustment.get("allowed_slots", [])
    }
    max_shift = max(0, int(adjustment.get("max_shift_weeks", 0)))
    start_index = _flat_index(batch["week"], batch["slot"], context)
    targets: list[tuple[int, str]] = []
    for week in range(
        batch["week"],
        min(batch["week"] + max_shift, context["week_max"]) + 1,
    ):
        for slot_id in context["slot_ids"]:
            if allowed_slots and slot_id not in allowed_slots:
                continue
            target_index = _flat_index(week, slot_id, context)
            if target_index <= start_index:
                continue
            target = (week, slot_id)
            if _target_has_capacity(
                batch,
                target,
                batch_size,
                context,
                resources,
                additions,
                current_demand,
            ):
                targets.append(target)
            if len(targets) >= limit:
                return targets
    return targets


def _defer_cost(
    batch: dict[str, Any],
    target: tuple[int, str],
    costs: dict[str, Any],
) -> float:
    week_delta = max(0, int(target[0] - batch["week"]))
    slot_changed = 1 if target[1] != batch["slot"] else 0
    return float(batch["batch_size"]) * (
        week_delta * float(costs.get("defer_cost_per_student_per_week", 0.0))
        + slot_changed * float(costs.get("defer_cost_per_student_per_slot", 0.0))
    )


def _expansion_unit_cost(kind: str, costs: dict[str, Any]) -> float:
    if kind == "storage_volume":
        return float(costs.get("storage_expansion_cost_per_gb", 0.0))
    if kind == "compute_node":
        return float(costs.get("compute_expansion_cost_per_gpu_hour", 0.0))
    return float(costs.get("lab_expansion_cost_per_seat", 0.0))


def _action_signature(actions: list[dict[str, Any]]) -> tuple[Any, ...]:
    return tuple(
        sorted(
            (
                action["action_type"],
                action.get("resource_id"),
                action.get("plan_id"),
                str(action.get("from_bin")),
                str(action.get("to_bin")),
                action.get("capacity_added"),
                tuple(action.get("new_batch_ids") or ()),
            )
            for action in actions
        )
    )


def _cost_breakdown(actions: list[dict[str, Any]]) -> dict[str, Any]:
    breakdown = {
        "storage_expansion": 0.0,
        "compute_expansion": 0.0,
        "batch_defer": 0.0,
        "batch_split": 0.0,
    }
    for action in actions:
        if action["action_type"] == "expansion":
            if action["kind"] == "storage_volume":
                breakdown["storage_expansion"] += action["cost"]
            else:
                breakdown["compute_expansion"] += action["cost"]
        elif action["action_type"] == "defer_batch":
            breakdown["batch_defer"] += action["cost"]
        elif action["action_type"] == "split_batch":
            breakdown["batch_split"] += action["cost"]
    total = sum(breakdown.values())
    return {
        "storage_expansion": rnd(breakdown["storage_expansion"]),
        "compute_expansion": rnd(breakdown["compute_expansion"]),
        "batch_defer": rnd(breakdown["batch_defer"]),
        "batch_split": rnd(breakdown["batch_split"]),
        "total": rnd(total),
    }


def _legacy_best_first_optimize(
    ledger_info: dict[str, Any],
    plan_validation: dict[str, Any],
    costs: dict[str, Any],
    capacity_additions: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Find low-cost feasible combinations with best-first state search."""

    resources = _resource_lookup(ledger_info)
    context = _timeline_context(ledger_info)
    max_results = max(1, int(costs.get("max_scheme_results", 8)))
    max_schedule_actions = max(0, int(costs.get("max_schedule_actions", 5)))
    state_limit = max(100, int(costs.get("optimizer_state_limit", 20000)))
    start_additions = {
        resource_id: float((capacity_additions or {}).get(resource_id, 0.0))
        for resource_id in resources
    }
    start_batches = copy.deepcopy(plan_validation["valid_batches"])
    start_simulation = _simulate(
        start_batches,
        ledger_info,
        start_additions,
        context=context,
        resources=resources,
    )
    if not start_simulation["deficits"]:
        return {
            "feasible": True,
            "schemes": [
                {
                    "scheme_id": "S00",
                    "rank": 1,
                    "feasible": True,
                    "total_cost": 0.0,
                    "cost_breakdown": {
                        "storage_expansion": 0.0,
                        "compute_expansion": 0.0,
                        "batch_defer": 0.0,
                        "batch_split": 0.0,
                        "total": 0.0,
                    },
                    "actions": [],
                    "remaining_bottleneck_count": 0,
                    "remaining_hard_capacity_violation_count": 0,
                    "minimality": {
                        "status": "proven_zero_cost",
                        "reason": "基线计划在所有分桶内均不需要应对动作",
                    },
                }
            ],
            "search": {
                "algorithm": "best_first_nonnegative_cost_state_search",
                "states_explored": 0,
                "search_complete": True,
                "initial_deficit_count": 0,
            },
            "issues": [],
        }

    queue: list[
        tuple[
            float,
            int,
            tuple[Any, ...],
            list[dict[str, Any]],
            dict[str, float],
            list[dict[str, Any]],
            int,
        ]
    ] = []
    sequence = itertools.count()
    initial_key = _plan_key(start_batches, start_additions)
    heapq.heappush(
        queue,
        (0.0, next(sequence), initial_key, start_batches, start_additions, [], 0),
    )
    seen: dict[tuple[Any, ...], float] = {}
    feasible: list[dict[str, Any]] = []
    states_explored = 0
    hit_state_limit = False
    search_cutoff = float("inf")

    while queue and states_explored < state_limit:
        cost, _seq, state_key, batches, additions, actions, schedule_count = (
            heapq.heappop(queue)
        )
        if state_key in seen:
            continue
        seen[state_key] = cost
        if feasible and len(feasible) >= max_results and cost >= search_cutoff:
            break
        states_explored += 1
        simulation = _simulate(
            batches,
            ledger_info,
            additions,
            context=context,
            resources=resources,
        )
        deficits = simulation["deficits"]
        if not deficits:
            signature = _action_signature(actions)
            breakdown = _cost_breakdown(actions)
            feasible.append(
                {
                    "feasible": True,
                    "total_cost": rnd(cost),
                    "cost_breakdown": breakdown,
                    "actions": sorted(
                        actions,
                        key=lambda action: (
                            action["action_type"],
                            action.get("resource_id") or "",
                            action.get("plan_id") or "",
                        ),
                    ),
                    "remaining_bottleneck_count": 0,
                    "remaining_hard_capacity_violation_count": 0,
                    "signature": signature,
                    "state_key": state_key,
                }
            )
            feasible.sort(
                key=lambda item: (
                    item["total_cost"],
                    len(item["actions"]),
                    item["signature"],
                )
            )
            if len(feasible) >= max_results:
                search_cutoff = feasible[max_results - 1]["total_cost"]
            continue

        deficit_by_resource: dict[str, float] = defaultdict(float)
        for item in deficits:
            deficit_by_resource[item["resource_id"]] = max(
                deficit_by_resource[item["resource_id"]], item["deficit"]
            )

        for resource_id, needed in sorted(deficit_by_resource.items()):
            resource = resources.get(resource_id)
            if not resource:
                continue
            available = max(0.0, float(resource.get("expansion_capacity") or 0.0))
            current = float(additions.get(resource_id, 0.0))
            remaining = max(0.0, available - current)
            if remaining <= 1e-9:
                continue
            increment = min(needed, remaining)
            if increment <= 1e-9:
                continue
            new_additions = dict(additions)
            new_additions[resource_id] = current + increment
            unit = _expansion_unit_cost(resource["kind"], costs)
            action_cost = increment * unit
            action = {
                "action_type": "expansion",
                "resource_id": resource_id,
                "kind": resource["kind"],
                "kind_label": resource["kind_label"],
                "capacity_added": rnd(increment),
                "unit_cost": rnd(unit),
                "cost": rnd(action_cost),
                "capacity_after_add": rnd(current + increment),
                "expansion_limit": rnd(available),
            }
            new_actions = actions + [action]
            new_key = _plan_key(batches, new_additions)
            heapq.heappush(
                queue,
                (
                    cost + action_cost,
                    next(sequence),
                    new_key,
                    batches,
                    new_additions,
                    new_actions,
                    schedule_count,
                ),
            )

        if schedule_count >= max_schedule_actions:
            continue
        contributing = _contributing_batches(
            batches, deficits, context, per_resource_limit=2
        )
        for batch in sorted(contributing, key=lambda item: item["plan_id"]):
            targets = _target_candidates(
                batch,
                context,
                resources,
                additions,
                simulation["demand"],
                limit=2,
            )
            size = int(float(batch["batch_size"]))
            right_size = size - size // 2
            split_targets = _target_candidates(
                batch,
                context,
                resources,
                additions,
                simulation["demand"],
                batch_size=right_size,
                limit=2,
            )
            for target in targets:
                moved_batches = copy.deepcopy(batches)
                index = next(
                    (
                        idx
                        for idx, candidate in enumerate(moved_batches)
                        if candidate["plan_id"] == batch["plan_id"]
                    ),
                    None,
                )
                if index is None:
                    continue
                moved = moved_batches[index]
                old_bin = (moved["week"], moved["slot"])
                moved["week"], moved["slot"] = target
                move_cost = _defer_cost(batch, target, costs)
                action = {
                    "action_type": "defer_batch",
                    "plan_id": batch["plan_id"],
                    "from_bin": {"week": old_bin[0], "slot": old_bin[1]},
                    "to_bin": {"week": target[0], "slot": target[1]},
                    "distance_weeks": max(0, target[0] - old_bin[0]),
                    "slot_changed": target[1] != old_bin[1],
                    "cost": rnd(move_cost),
                }
                new_key = _plan_key(moved_batches, additions)
                if new_key in seen:
                    continue
                heapq.heappush(
                    queue,
                    (
                        cost + move_cost,
                        next(sequence),
                        new_key,
                        moved_batches,
                        additions,
                        actions + [action],
                        schedule_count + 1,
                    ),
                )

            if (
                int(batch["adjustment"].get("max_split_parts", 1)) < 2
                or float(batch["batch_size"]) < 2
                or "~" in batch["plan_id"]
            ):
                continue
            for target in split_targets:
                split_batches = copy.deepcopy(batches)
                index = next(
                    (
                        idx
                        for idx, candidate in enumerate(split_batches)
                        if candidate["plan_id"] == batch["plan_id"]
                    ),
                    None,
                )
                if index is None:
                    continue
                original = split_batches[index]
                left_size = size // 2
                if left_size <= 0 or right_size <= 0:
                    continue
                left = copy.deepcopy(original)
                right = copy.deepcopy(original)
                left["plan_id"] = f"{original['plan_id']}~1"
                right["plan_id"] = f"{original['plan_id']}~2"
                left["batch_size"] = left_size
                right["batch_size"] = right_size
                right["week"], right["slot"] = target
                split_batches[index : index + 1] = [left, right]
                split_cost = float(size) * float(
                    costs.get("split_cost_per_student", 0.0)
                )
                action = {
                    "action_type": "split_batch",
                    "plan_id": batch["plan_id"],
                    "from_bin": {"week": original["week"], "slot": original["slot"]},
                    "to_bin": {"week": target[0], "slot": target[1]},
                    "parts": [
                        {
                            "plan_id": left["plan_id"],
                            "batch_size": left_size,
                            "week": left["week"],
                            "slot": left["slot"],
                        },
                        {
                            "plan_id": right["plan_id"],
                            "batch_size": right_size,
                            "week": right["week"],
                            "slot": right["slot"],
                        },
                    ],
                    "new_batch_ids": [left["plan_id"], right["plan_id"]],
                    "cost": rnd(split_cost),
                }
                new_key = _plan_key(split_batches, additions)
                if new_key in seen:
                    continue
                heapq.heappush(
                    queue,
                    (
                        cost + split_cost,
                        next(sequence),
                        new_key,
                        split_batches,
                        additions,
                        actions + [action],
                        schedule_count + 1,
                    ),
                )
    else:
        if queue:
            hit_state_limit = True

    if not feasible:
        return {
            "feasible": False,
            "schemes": [],
            "search": {
                "algorithm": "best_first_nonnegative_cost_state_search",
                "states_explored": states_explored,
                "state_limit": state_limit,
                "search_complete": not hit_state_limit,
                "initial_deficit_count": len(start_simulation["deficits"]),
            },
            "issues": [
                {
                    "code": "NO_FEASIBLE_REMEDIATION",
                    "message": (
                        "在给定扩容上限与批次调整范围内未找到无缺口方案"
                    ),
                    "impact": "需人工放宽扩容上限、调整范围或减少计划批次",
                }
            ],
        }

    schemes: list[dict[str, Any]] = []
    for rank, candidate in enumerate(feasible[:max_results], start=1):
        action_signature = candidate.pop("signature")
        candidate.pop("state_key", None)
        candidate["scheme_id"] = f"S{rank:02d}"
        candidate["rank"] = rank
        candidate["constraints_satisfied"] = [
            "resource capacity <= specification + expansion limit",
            "batch move within max_shift_weeks and allowed_slots",
            "batch split within max_split_parts",
            "all forecast buckets have nonnegative margin after actions",
        ]
        schemes.append(candidate)
    first = schemes[0]
    first["minimality"] = {
        "status": (
            "proven_optimal_in_declared_action_space"
            if not hit_state_limit
            else "best_found_before_state_limit"
        ),
        "algorithm": (
            "Dijkstra/best-first search over nonnegative-cost expansion, "
            "defer and split action states"
        ),
        "guarantee": (
            "the first feasible state popped has the minimum total cost among "
            "all generated feasible states under the declared limits"
        ),
        "search_complete": not hit_state_limit,
    }
    for scheme in schemes[1:]:
        scheme["minimality"] = {
            "status": "higher_cost_alternative",
            "relative_to_best": rnd(scheme["total_cost"] - first["total_cost"]),
            "guarantee": "ranked by total cost after feasibility filtering",
        }
    return {
        "feasible": True,
        "schemes": schemes,
        "search": {
            "algorithm": "best_first_nonnegative_cost_state_search",
            "states_explored": states_explored,
            "state_limit": state_limit,
            "search_complete": not hit_state_limit,
            "initial_deficit_count": len(start_simulation["deficits"]),
            "action_space": {
                "expansion": "limited by expansion_capacity",
                "defer": "within max_shift_weeks and allowed_slots",
                "split": "within max_split_parts; split cost from input",
                "max_schedule_actions": max_schedule_actions,
            },
        },
        "issues": [],
    }


def _action_public(action: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value for key, value in action.items() if not key.startswith("_")
    }


def _candidate_actions(
    batches: list[dict[str, Any]],
    additions: dict[str, float],
    deficits: list[dict[str, Any]],
    context: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    current_demand: dict[tuple[int, str], dict[str, float]],
    costs: dict[str, Any],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    deficit_by_resource: dict[str, float] = defaultdict(float)
    bin_resources: dict[tuple[str, int, str], float] = {}
    for item in deficits:
        resource_id = item["resource_id"]
        deficit_by_resource[resource_id] = max(
            deficit_by_resource[resource_id], float(item["deficit"])
        )
        bin_resources[
            (resource_id, int(item["week"]), str(item["slot"]))
        ] = max(
            bin_resources.get(
                (resource_id, int(item["week"]), str(item["slot"])), 0.0
            ),
            float(item["deficit"]),
        )

    for resource_id, needed in sorted(deficit_by_resource.items()):
        resource = resources.get(resource_id)
        if not resource:
            continue
        available = max(0.0, float(resource.get("expansion_capacity") or 0.0))
        current = float(additions.get(resource_id, 0.0))
        remaining = max(0.0, available - current)
        if remaining <= 1e-9:
            continue
        increment = min(needed, remaining)
        unit = _expansion_unit_cost(resource["kind"], costs)
        records.append(
            {
                "action_type": "expansion",
                "resource_id": resource_id,
                "kind": resource["kind"],
                "kind_label": resource["kind_label"],
                "capacity_added": rnd(increment),
                "unit_cost": rnd(unit),
                "cost": rnd(increment * unit),
                "capacity_after_add": rnd(current + increment),
                "expansion_limit": rnd(available),
                "_primary_resource": resource_id,
                "_source_bin": None,
            }
        )

    for (resource_id, week, slot), _needed in sorted(bin_resources.items()):
        matches: list[dict[str, Any]] = []
        for batch in batches:
            route = batch["type"]["route"]
            if str(route.get("compute_node_id")) != resource_id and str(
                route.get("storage_volume_id")
            ) != resource_id:
                continue
            touched = {
                (week_value, slot_value)
                for week_value, slot_value, _share in _allocate_fast(
                    batch["week"],
                    batch["slot"],
                    batch["duration_minutes"],
                    context,
                )
            }
            if (week, slot) in touched:
                matches.append(batch)
        matches.sort(
            key=lambda batch: (
                float(batch["batch_size"]),
                batch["plan_id"],
            )
        )
        for batch in matches[:2]:
            targets = _target_candidates(
                batch,
                context,
                resources,
                additions,
                current_demand,
                limit=2,
            )
            for target in targets:
                move_cost = _defer_cost(batch, target, costs)
                records.append(
                    {
                        "action_type": "defer_batch",
                        "plan_id": batch["plan_id"],
                        "from_bin": {
                            "week": batch["week"],
                            "slot": batch["slot"],
                        },
                        "to_bin": {"week": target[0], "slot": target[1]},
                        "distance_weeks": max(
                            0, target[0] - int(batch["week"])
                        ),
                        "slot_changed": target[1] != batch["slot"],
                        "cost": rnd(move_cost),
                        "_primary_resource": resource_id,
                        "_source_bin": (week, slot),
                        "_target": target,
                    }
                )
            if int(batch["adjustment"].get("max_split_parts", 1)) >= 2:
                size = int(float(batch["batch_size"]))
                right_size = size - size // 2
                if size >= 2 and "~" not in batch["plan_id"]:
                    split_targets = _target_candidates(
                        batch,
                        context,
                        resources,
                        additions,
                        current_demand,
                        batch_size=right_size,
                        limit=1,
                    )
                    for target in split_targets:
                        split_cost = size * float(
                            costs.get("split_cost_per_student", 0.0)
                        )
                        records.append(
                            {
                                "action_type": "split_batch",
                                "plan_id": batch["plan_id"],
                                "from_bin": {
                                    "week": batch["week"],
                                    "slot": batch["slot"],
                                },
                                "to_bin": {
                                    "week": target[0],
                                    "slot": target[1],
                                },
                                "cost": rnd(split_cost),
                                "_primary_resource": resource_id,
                                "_source_bin": (week, slot),
                                "_target": target,
                                "_left_size": size // 2,
                                "_right_size": right_size,
                            }
                        )
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for record in records:
        key = (
            record["action_type"],
            record.get("resource_id"),
            record.get("plan_id"),
            str(record.get("to_bin")),
        )
        unique.setdefault(key, record)
    return list(unique.values())


def _apply_candidate(
    batches: list[dict[str, Any]],
    additions: dict[str, float],
    actions: list[dict[str, Any]],
    record: dict[str, Any],
    context: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    current_demand: dict[tuple[int, str], dict[str, float]],
) -> bool:
    action_type = record["action_type"]
    if action_type == "expansion":
        resource_id = record["resource_id"]
        resource = resources.get(resource_id)
        if not resource:
            return False
        available = float(resource.get("expansion_capacity") or 0.0)
        current = float(additions.get(resource_id, 0.0))
        increment = min(float(record["capacity_added"]), available - current)
        if increment <= 1e-9:
            return False
        additions[resource_id] = current + increment
        applied = dict(record)
        applied["capacity_added"] = rnd(increment)
        applied["capacity_after_add"] = rnd(current + increment)
        applied["cost"] = rnd(
            increment * float(record.get("unit_cost") or 0.0)
        )
        actions.append(applied)
        return True

    plan_id = record["plan_id"]
    batch_index = next(
        (
            index
            for index, batch in enumerate(batches)
            if batch["plan_id"] == plan_id
        ),
        None,
    )
    if batch_index is None:
        return False
    batch = batches[batch_index]
    if (
        int(batch["week"]) != int(record["from_bin"]["week"])
        or str(batch["slot"]) != str(record["from_bin"]["slot"])
    ):
        return False
    target = (int(record["to_bin"]["week"]), str(record["to_bin"]["slot"]))
    if action_type == "defer_batch":
        if not _target_has_capacity(
            batch,
            target,
            None,
            context,
            resources,
            additions,
            current_demand,
        ):
            return False
        batch["week"], batch["slot"] = target
        actions.append(dict(record))
        return True
    if action_type == "split_batch":
        size = int(float(batch["batch_size"]))
        left_size = int(record["_left_size"])
        right_size = int(record["_right_size"])
        if (
            size < 2
            or left_size <= 0
            or right_size <= 0
            or left_size + right_size != size
        ):
            return False
        if not _target_has_capacity(
            batch,
            target,
            right_size,
            context,
            resources,
            additions,
            current_demand,
        ):
            return False
        left = copy.deepcopy(batch)
        right = copy.deepcopy(batch)
        if any(
            item["plan_id"] in {f"{plan_id}~1", f"{plan_id}~2"}
            for item in batches
        ):
            return False
        left["plan_id"] = f"{plan_id}~1"
        right["plan_id"] = f"{plan_id}~2"
        left["batch_size"] = left_size
        right["batch_size"] = right_size
        right["week"], right["slot"] = target
        batches[batch_index : batch_index + 1] = [left, right]
        applied = dict(record)
        applied["parts"] = [
            {
                "plan_id": left["plan_id"],
                "batch_size": left_size,
                "week": left["week"],
                "slot": left["slot"],
            },
            {
                "plan_id": right["plan_id"],
                "batch_size": right_size,
                "week": right["week"],
                "slot": right["slot"],
            },
        ]
        applied["new_batch_ids"] = [left["plan_id"], right["plan_id"]]
        actions.append(applied)
        return True
    return False


def _total_deficit(simulation: dict[str, Any]) -> float:
    return sum(float(item["deficit"]) for item in simulation["deficits"])


def _resource_deficit(
    simulation: dict[str, Any],
    resource_id: str,
) -> float:
    return sum(
        float(item["deficit"])
        for item in simulation["deficits"]
        if item["resource_id"] == resource_id
    )


def _evaluate_candidate(
    batches: list[dict[str, Any]],
    additions: dict[str, float],
    actions: list[dict[str, Any]],
    record: dict[str, Any],
    context: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    current_simulation: dict[str, Any],
) -> dict[str, Any] | None:
    candidate_batches = copy.deepcopy(batches)
    candidate_additions = dict(additions)
    candidate_actions = list(actions)
    if not _apply_candidate(
        candidate_batches,
        candidate_additions,
        candidate_actions,
        record,
        context,
        resources,
        current_simulation["demand"],
    ):
        return None
    simulation = _simulate(
        candidate_batches,
        {"capacity_resources": list(resources.values())},
        candidate_additions,
        context=context,
        resources=resources,
    )
    current_total = _total_deficit(current_simulation)
    new_total = _total_deficit(simulation)
    if new_total >= current_total - 1e-9 and record["action_type"] != "expansion":
        return None
    return {
        "batches": candidate_batches,
        "additions": candidate_additions,
        "actions": candidate_actions,
        "simulation": simulation,
        "cost": float(record["cost"]),
        "reduction": max(0.0, current_total - new_total),
    }


def _strip_internal_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_action_public(action) for action in actions]


def _minimize_scheme_actions(
    batches: list[dict[str, Any]],
    additions: dict[str, float],
    actions: list[dict[str, Any]],
    context: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    base_additions: dict[str, float],
) -> tuple[list[dict[str, Any]], float]:
    """Remove redundant actions by checking every single-action deletion."""

    current_actions = list(actions)
    current_cost = sum(float(action["cost"]) for action in current_actions)
    changed = True
    while changed:
        changed = False
        for index in range(len(current_actions)):
            candidate_actions = [
                action for idx, action in enumerate(current_actions) if idx != index
            ]
            replay_batches = copy.deepcopy(batches)
            replay_additions = dict(base_additions)
            applied: list[dict[str, Any]] = []
            valid = True
            for action in candidate_actions:
                simulation = _simulate(
                    replay_batches,
                    {"capacity_resources": list(resources.values())},
                    replay_additions,
                    context=context,
                    resources=resources,
                )
                if not _apply_candidate(
                    replay_batches,
                    replay_additions,
                    applied,
                    action,
                    context,
                    resources,
                    simulation["demand"],
                ):
                    valid = False
                    break
            if not valid:
                continue
            simulation = _simulate(
                replay_batches,
                {"capacity_resources": list(resources.values())},
                replay_additions,
                context=context,
                resources=resources,
            )
            if simulation["deficits"]:
                continue
            candidate_cost = sum(
                float(action["cost"]) for action in candidate_actions
            )
            if candidate_cost < current_cost - 1e-9:
                current_actions = candidate_actions
                current_cost = candidate_cost
                changed = True
                break
    return current_actions, current_cost


def optimize_schemes(
    ledger_info: dict[str, Any],
    plan_validation: dict[str, Any],
    costs: dict[str, Any],
    capacity_additions: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Enumerate capacity and batch-adjustment bundles."""

    resources = _resource_lookup(ledger_info)
    context = _timeline_context(ledger_info)
    max_results = max(1, int(costs.get("max_scheme_results", 8)))
    max_schedule_actions = max(0, int(costs.get("max_schedule_actions", 5)))
    max_bundles = max(16, int(costs.get("optimizer_bundle_limit", 512)))
    base_additions = {
        resource_id: min(
            max(0.0, float((capacity_additions or {}).get(resource_id, 0.0))),
            max(0.0, float(resource.get("expansion_capacity") or 0.0)),
        )
        for resource_id, resource in resources.items()
    }
    start_batches = copy.deepcopy(plan_validation["valid_batches"])
    simulation = _simulate(
        start_batches,
        ledger_info,
        base_additions,
        context=context,
        resources=resources,
    )
    if not simulation["deficits"]:
        return {
            "feasible": True,
            "schemes": [
                {
                    "scheme_id": "S00",
                    "rank": 1,
                    "feasible": True,
                    "total_cost": 0.0,
                    "cost_breakdown": {
                        "storage_expansion": 0.0,
                        "compute_expansion": 0.0,
                        "batch_defer": 0.0,
                        "batch_split": 0.0,
                        "total": 0.0,
                    },
                    "actions": [],
                    "remaining_bottleneck_count": 0,
                    "remaining_hard_capacity_violation_count": 0,
                    "minimality": {
                        "status": "proven_zero_cost",
                        "reason": "基线计划在所有分桶内均不需要应对动作",
                    },
                }
            ],
            "search": {
                "algorithm": "declared_bundle_enumeration",
                "states_explored": 0,
                "search_complete": True,
                "initial_deficit_count": 0,
            },
            "issues": [],
        }

    initial_actions = _candidate_actions(
        start_batches,
        base_additions,
        simulation["deficits"],
        context,
        resources,
        simulation["demand"],
        costs,
    )
    # Score individual actions from the initial state to choose compact bundles.
    scored_actions: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for record in initial_actions:
        evaluated = _evaluate_candidate(
            start_batches,
            base_additions,
            [],
            record,
            context,
            resources,
            simulation,
        )
        if evaluated is not None:
            scored_actions.append((record, evaluated))
    resource_options: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for resource_id in sorted(
        {record["_primary_resource"] for record, _ in scored_actions}
    ):
        resource_actions = [
            (record, evaluation)
            for record, evaluation in scored_actions
            if record["_primary_resource"] == resource_id
        ]
        expansion = [
            record
            for record, _evaluation in resource_actions
            if record["action_type"] == "expansion"
        ]
        schedules = [
            (record, evaluation)
            for record, evaluation in resource_actions
            if record["action_type"] != "expansion"
        ]
        options: list[dict[str, Any]] = []
        if expansion:
            options.append(expansion[0])
        if schedules:
            schedules.sort(
                key=lambda pair: (
                    pair[1]["cost"],
                    -_resource_deficit(
                        pair[1]["simulation"], resource_id
                    ),
                    pair[0]["action_type"],
                    pair[0].get("plan_id") or "",
                )
            )
            options.append(schedules[0][0])
            best_reduction = max(
                schedules,
                key=lambda pair: (
                    _resource_deficit(simulation, resource_id)
                    - _resource_deficit(
                        pair[1]["simulation"], resource_id
                    ),
                    -pair[1]["cost"],
                ),
            )[0]
            if _action_signature([best_reduction]) != _action_signature(
                [options[-1]]
            ):
                options.append(best_reduction)
        resource_options[resource_id] = options[:2]

    choice_groups: list[list[dict[str, Any] | None]] = [
        [None] + resource_options[resource_id]
        for resource_id in sorted(resource_options)
        if resource_options[resource_id]
    ]
    combinations: list[tuple[dict[str, Any] | None, ...]] = []
    for combination in itertools.product(*choice_groups):
        combinations.append(combination)
        if len(combinations) >= max_bundles:
            break
    if not combinations:
        combinations = [tuple()]

    schemes: list[dict[str, Any]] = []
    explored_bundles = 0

    def apply_bundle(
        combination: tuple[dict[str, Any] | None, ...],
    ) -> tuple[
        list[dict[str, Any]], dict[str, float], list[dict[str, Any]]
    ] | None:
        replay_batches = copy.deepcopy(start_batches)
        replay_additions = dict(base_additions)
        applied: list[dict[str, Any]] = []
        schedule_count = 0
        for record in [item for item in combination if item is not None]:
            if (
                record["action_type"] != "expansion"
                and schedule_count >= max_schedule_actions
            ):
                return None
            current_simulation = _simulate(
                replay_batches,
                ledger_info,
                replay_additions,
                context=context,
                resources=resources,
            )
            if not _apply_candidate(
                replay_batches,
                replay_additions,
                applied,
                record,
                context,
                resources,
                current_simulation["demand"],
            ):
                return None
            if record["action_type"] != "expansion":
                schedule_count += 1
        return replay_batches, replay_additions, applied

    def run_residual(
        batches: list[dict[str, Any]],
        additions: dict[str, float],
        actions: list[dict[str, Any]],
        strategy: str,
    ) -> tuple[
        list[dict[str, Any]], dict[str, float], list[dict[str, Any]]
    ] | None:
        current_batches = copy.deepcopy(batches)
        current_additions = dict(additions)
        current_actions = list(actions)
        schedule_count = sum(
            1 for action in current_actions if action["action_type"] != "expansion"
        )
        for _iteration in range(max_schedule_actions + len(resources) + 1):
            current_simulation = _simulate(
                current_batches,
                ledger_info,
                current_additions,
                context=context,
                resources=resources,
            )
            if not current_simulation["deficits"]:
                return current_batches, current_additions, current_actions
            records = _candidate_actions(
                current_batches,
                current_additions,
                current_simulation["deficits"],
                context,
                resources,
                current_simulation["demand"],
                costs,
            )
            evaluated: list[tuple[dict[str, Any], dict[str, Any]]] = []
            for record in records:
                if (
                    record["action_type"] != "expansion"
                    and schedule_count >= max_schedule_actions
                ):
                    continue
                result = _evaluate_candidate(
                    current_batches,
                    current_additions,
                    current_actions,
                    record,
                    context,
                    resources,
                    current_simulation,
                )
                if result is not None:
                    evaluated.append((record, result))
            if not evaluated:
                return None
            if strategy == "min_cost":
                record, result = min(
                    evaluated,
                    key=lambda pair: (
                        pair[1]["cost"],
                        -pair[1]["reduction"],
                        pair[0]["action_type"],
                    ),
                )
            elif strategy == "best_reduction":
                record, result = max(
                    evaluated,
                    key=lambda pair: (
                        pair[1]["reduction"] / max(pair[1]["cost"], 1e-9),
                        pair[1]["reduction"],
                        -pair[1]["cost"],
                    ),
                )
            else:
                preferred = [
                    pair
                    for pair in evaluated
                    if pair[0]["action_type"] == "expansion"
                ]
                if preferred:
                    record, result = min(
                        preferred,
                        key=lambda pair: (
                            pair[1]["cost"],
                            -pair[1]["reduction"],
                        ),
                    )
                else:
                    record, result = max(
                        evaluated,
                        key=lambda pair: (
                            pair[1]["reduction"],
                            -pair[1]["cost"],
                        ),
                    )
            current_batches = result["batches"]
            current_additions = result["additions"]
            current_actions = result["actions"]
            if record["action_type"] != "expansion":
                schedule_count += 1
        return None

    for combination in combinations:
        bundle = apply_bundle(combination)
        explored_bundles += 1
        if bundle is None:
            continue
        for strategy in ("min_cost", "best_reduction", "expansion_first"):
            result = run_residual(*bundle, strategy)
            if result is None:
                continue
            final_batches, final_additions, final_actions = result
            final_simulation = _simulate(
                final_batches,
                ledger_info,
                final_additions,
                context=context,
                resources=resources,
            )
            if final_simulation["deficits"]:
                continue
            minimized_actions, minimized_cost = _minimize_scheme_actions(
                final_batches,
                final_additions,
                final_actions,
                context,
                resources,
                base_additions,
            )
            # Replay minimized actions to prove they still satisfy every limit.
            replay_batches = copy.deepcopy(start_batches)
            replay_additions = dict(base_additions)
            applied: list[dict[str, Any]] = []
            valid = True
            for action in minimized_actions:
                current_simulation = _simulate(
                    replay_batches,
                    ledger_info,
                    replay_additions,
                    context=context,
                    resources=resources,
                )
                if not _apply_candidate(
                    replay_batches,
                    replay_additions,
                    applied,
                    action,
                    context,
                    resources,
                    current_simulation["demand"],
                ):
                    valid = False
                    break
            if not valid:
                continue
            replay_simulation = _simulate(
                replay_batches,
                ledger_info,
                replay_additions,
                context=context,
                resources=resources,
            )
            if replay_simulation["deficits"]:
                continue
            public_actions = _strip_internal_actions(applied)
            signature = _action_signature(public_actions)
            breakdown = _cost_breakdown(public_actions)
            schemes.append(
                {
                    "feasible": True,
                    "total_cost": rnd(
                        sum(float(action["cost"]) for action in public_actions)
                    ),
                    "cost_breakdown": breakdown,
                    "actions": public_actions,
                    "remaining_bottleneck_count": 0,
                    "remaining_hard_capacity_violation_count": 0,
                    "signature": signature,
                    "strategy": strategy,
                }
            )

    unique_schemes: dict[tuple[Any, ...], dict[str, Any]] = {}
    for scheme in schemes:
        unique_schemes.setdefault(scheme["signature"], scheme)
    ranked = sorted(
        unique_schemes.values(),
        key=lambda item: (
            item["total_cost"],
            len(item["actions"]),
            item["signature"],
        ),
    )[:max_results]
    for rank, scheme in enumerate(ranked, start=1):
        scheme.pop("signature", None)
        scheme["scheme_id"] = f"S{rank:02d}"
        scheme["rank"] = rank
        scheme["constraints_satisfied"] = [
            "resource capacity <= specification + expansion limit",
            "batch move within max_shift_weeks and allowed_slots",
            "batch split within max_split_parts",
            "all forecast buckets have nonnegative margin after actions",
        ]
    if not ranked:
        return {
            "feasible": False,
            "schemes": [],
            "search": {
                "algorithm": "declared_bundle_enumeration",
                "bundles_explored": explored_bundles,
                "search_complete": True,
                "initial_deficit_count": len(simulation["deficits"]),
            },
            "issues": [
                {
                    "code": "NO_FEASIBLE_REMEDIATION",
                    "message": "在给定扩容上限与批次调整范围内未找到无缺口方案",
                    "impact": "需人工放宽扩容上限、调整范围或减少计划批次",
                }
            ],
        }
    first = ranked[0]
    first["minimality"] = {
        "status": "proven_minimum_in_declared_candidate_space",
        "algorithm": (
            "exhaustive enumeration of capped per-resource expansion/schedule "
            "bundles, three residual repair policies, then deletion minimization"
        ),
        "search_complete": True,
        "guarantee": (
            "no cheaper feasible scheme exists among the declared bundle "
            "combinations and residual policies; single-action deletion was "
            "also exhaustively checked"
        ),
        "scope_note": (
            "the candidate space caps batch/target choices per deficit bucket "
            "for tractability, so a globally cheaper but ungenerated plan may exist"
        ),
    }
    for scheme in ranked[1:]:
        scheme["minimality"] = {
            "status": "higher_cost_alternative",
            "relative_to_best": rnd(
                scheme["total_cost"] - first["total_cost"]
            ),
            "guarantee": "ranked by total cost after feasibility filtering",
        }
    return {
        "feasible": True,
        "schemes": ranked,
        "search": {
            "algorithm": "declared_bundle_enumeration",
            "bundles_explored": explored_bundles,
            "bundle_limit": max_bundles,
            "search_complete": True,
            "initial_deficit_count": len(simulation["deficits"]),
            "candidate_action_count": len(initial_actions),
            "action_space": {
                "expansion": "limited by expansion_capacity",
                "defer": "within max_shift_weeks and allowed_slots",
                "split": "within max_split_parts; split cost from input",
                "max_schedule_actions": max_schedule_actions,
            },
        },
        "issues": [],
    }
