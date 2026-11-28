"""Atomic event application and dependency-closure incremental recomputation."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any, Mapping

from .engine import (
    Engine,
    KernelResult,
    _build_discovery,
    _build_stats,
    _finalize_result,
    _missing_attribution,
    _search_demand,
)
from .errors import EventError
from .graph import build_graph
from .parser import parse_project


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _event_type(event: Mapping[str, Any]) -> str:
    value = event.get("type", event.get("event_type"))
    if not isinstance(value, str):
        raise EventError("event must declare type or event_type", "$.event.type")
    aliases = {
        "material_replace": "replace_material",
        "recipe_change": "update_recipe",
    }
    return aliases.get(value, value)


def _replace_material(raw: dict[str, Any], event: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    material_id = event.get("material_id")
    if not isinstance(material_id, str) or not material_id:
        raise EventError(
            "material_id must be a non-empty string",
            "$.event.material_id",
        )
    replacement = event.get("replacement", event.get("material"))
    if not isinstance(replacement, dict):
        raise EventError(
            "replacement must be a material object",
            "$.event.replacement",
        )
    replacement = copy.deepcopy(replacement)
    replacement_id = replacement.setdefault("id", material_id)
    if replacement_id != material_id:
        raise EventError(
            "replacement.id must equal material_id; use the same catalog id when replacing a source",
            "$.event.replacement.id",
        )
    materials = raw.get("materials", [])
    index = next(
        (
            index
            for index, item in enumerate(materials)
            if isinstance(item, dict) and item.get("id") == material_id
        ),
        None,
    )
    if index is None:
        raise EventError(
            f"material {material_id!r} does not exist",
            "$.event.material_id",
        )
    updated = copy.deepcopy(raw)
    updated["materials"][index] = replacement
    return updated, material_id


def _merge_step_update(
    steps: list[Any], update: Mapping[str, Any], *, index: int
) -> None:
    step_id = update.get("step_id", update.get("id"))
    if not isinstance(step_id, str):
        raise EventError(
            "step update must contain step_id",
            f"$.event.step_updates[{index}].step_id",
        )
    step = next(
        (
            item
            for item in steps
            if isinstance(item, dict) and item.get("id") == step_id
        ),
        None,
    )
    if step is None:
        raise EventError(
            f"step {step_id!r} does not exist in recipe",
            f"$.event.step_updates[{index}].step_id",
        )
    for key, value in update.items():
        if key in {"step_id", "id"}:
            continue
        if key == "params" and isinstance(value, dict):
            merged = dict(step.get("params", {}))
            merged.update(copy.deepcopy(value))
            step["params"] = merged
        else:
            step[key] = copy.deepcopy(value)


def _update_recipe(raw: dict[str, Any], event: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    recipe_id = event.get("recipe_id")
    if not isinstance(recipe_id, str) or not recipe_id:
        raise EventError(
            "recipe_id must be a non-empty string",
            "$.event.recipe_id",
        )
    recipes = raw.get("recipes", [])
    index = next(
        (
            index
            for index, item in enumerate(recipes)
            if isinstance(item, dict) and item.get("id") == recipe_id
        ),
        None,
    )
    if index is None:
        raise EventError(
            f"recipe {recipe_id!r} does not exist",
            "$.event.recipe_id",
        )
    updated = copy.deepcopy(raw)
    replacement = event.get("replacement", event.get("recipe"))
    if replacement is not None:
        if not isinstance(replacement, dict):
            raise EventError(
                "replacement must be a recipe object",
                "$.event.replacement",
            )
        recipe = copy.deepcopy(replacement)
        recipe.setdefault("id", recipe_id)
    else:
        recipe = updated["recipes"][index]

    if recipe.get("id") != recipe_id:
        raise EventError(
            "replacement.id must equal recipe_id",
            "$.event.replacement.id",
        )
    changes = event.get("changes", {})
    if not isinstance(changes, dict):
        raise EventError("changes must be an object", "$.event.changes")
    changes = copy.deepcopy(changes)
    changes.pop("id", None)
    step_updates = event.get("step_updates", changes.pop("step_updates", []))
    if not isinstance(step_updates, list):
        raise EventError(
            "step_updates must be an array",
            "$.event.step_updates",
        )
    if event.get("step_id") is not None:
        convenience: dict[str, Any] = {"step_id": event["step_id"]}
        for key in ("params", "effects", "input_constraints", "process", "name"):
            if key in event:
                convenience[key] = event[key]
        step_updates = [convenience, *step_updates]
    if "steps" in changes and step_updates:
        raise EventError(
            "use either changes.steps or step_updates, not both",
            "$.event",
        )
    for key, value in changes.items():
        recipe[key] = copy.deepcopy(value)
    if step_updates:
        steps = recipe.get("steps")
        if not isinstance(steps, list):
            raise EventError(
                "recipe has no mutable steps array",
                "$.event.step_updates",
            )
        for update_index, update in enumerate(step_updates):
            if not isinstance(update, dict):
                raise EventError(
                    "each step update must be an object",
                    f"$.event.step_updates[{update_index}]",
                )
            _merge_step_update(steps, update, index=update_index)
    updated["recipes"][index] = recipe
    return updated, recipe_id


def _apply_raw_event(
    raw: dict[str, Any], event: Mapping[str, Any]
) -> tuple[dict[str, Any], str, str]:
    event_type = _event_type(event)
    if event_type == "replace_material":
        updated, entity_id = _replace_material(raw, event)
    elif event_type == "update_recipe":
        updated, entity_id = _update_recipe(raw, event)
    else:
        raise EventError(
            f"unsupported event type {event_type!r}",
            "$.event.type",
        )
    return updated, event_type, entity_id


def _find_affected(
    old_engine: Engine,
    old_result: KernelResult,
    new_project: Any,
    new_graph: dict[str, Any],
    event_type: str,
    entity_id: str,
) -> tuple[list[str], list[str], dict[str, Any]]:
    project = old_engine.project
    old_graph = old_engine.graph
    direct_recipes: set[str] = set()
    direct_materials: set[str] = set()

    if event_type == "replace_material":
        direct_materials.add(entity_id)
        node_id = f"material:{entity_id}"
        for graph in (old_graph, new_graph):
            for edge in graph["edges"]:
                if edge["type"] == "requires_material" and edge["to"] == node_id:
                    direct_recipes.add(edge["from"].split(":", 1)[1])
    elif event_type == "update_recipe":
        direct_recipes.add(entity_id)

    reverse_prerequisites: dict[str, set[str]] = {}
    for graph in (old_graph, new_graph):
        for edge in graph["edges"]:
            if edge["type"] != "requires_recipe":
                continue
            dependent = edge["from"].split(":", 1)[1]
            prerequisite = edge["to"].split(":", 1)[1]
            reverse_prerequisites.setdefault(prerequisite, set()).add(dependent)

    affected_recipes = set(direct_recipes)
    queue = list(direct_recipes)
    while queue:
        current = queue.pop()
        for dependent in reverse_prerequisites.get(current, set()):
            if dependent not in affected_recipes:
                affected_recipes.add(dependent)
                queue.append(dependent)

    affected_demands: set[str] = set()
    for graph in (old_graph, new_graph):
        for edge in graph["edges"]:
            if edge["type"] != "candidate_recipe":
                continue
            recipe_id = edge["to"].split(":", 1)[1]
            if recipe_id in affected_recipes:
                affected_demands.add(edge["from"].split(":", 1)[1])

    for demand_result in old_result.demand_results:
        demand_id = demand_result["demand"]["id"]
        for combo in demand_result["combinations"]:
            if any(
                plan["recipe_id"] in affected_recipes
                for plan in combo["recipe_plans"]
            ) or any(
                selection["material_id"] in direct_materials
                for selection in combo["material_selections"]
            ):
                affected_demands.add(demand_id)

    recipe_order = {recipe.id: index for index, recipe in enumerate(project.recipes)}
    demand_order = {demand.id: index for index, demand in enumerate(project.demands)}
    affected_recipe_list = sorted(
        affected_recipes,
        key=lambda item: (recipe_order.get(item, 10**9), item),
    )
    affected_demand_list = sorted(
        affected_demands,
        key=lambda item: (demand_order.get(item, 10**9), item),
    )
    details = {
        "event_type": event_type,
        "entity_id": entity_id,
        "direct_recipes": sorted(direct_recipes),
        "direct_materials": sorted(direct_materials),
        "dependency_closure_recipes": affected_recipe_list,
        "candidate_demands": affected_demand_list,
    }
    return affected_recipe_list, affected_demand_list, details


def _compare_demands(
    incremental: KernelResult, full: KernelResult
) -> list[dict[str, Any]]:
    report: list[dict[str, Any]] = []
    for inc_result in incremental.demand_results:
        demand_id = inc_result["demand"]["id"]
        full_result = full.demand_result(demand_id)
        if full_result is None:
            report.append(
                {
                    "demand_id": demand_id,
                    "consistent": False,
                    "differences": ["full result does not contain demand"],
                }
            )
            continue
        differences: list[str] = []
        if inc_result["feasible"] != full_result["feasible"]:
            differences.append("feasible flag differs")
        if _canonical(inc_result["combinations"]) != _canonical(
            full_result["combinations"]
        ):
            differences.append("feasible combinations differ")
        if _canonical(inc_result["missing_attribution"]) != _canonical(
            full_result["missing_attribution"]
        ):
            differences.append("missing attribution differs")
        report.append(
            {
                "demand_id": demand_id,
                "consistent": not differences,
                "incremental_combination_count": inc_result["combination_count"],
                "full_combination_count": full_result["combination_count"],
                "differences": differences,
            }
        )
    return report


@dataclass
class IncrementalResult:
    event: dict[str, Any]
    affected: dict[str, Any]
    incremental_result: KernelResult
    full_result: KernelResult
    consistency: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "affected": self.affected,
            "incremental": self.incremental_result.to_dict(include_project=True),
            "consistency": self.consistency,
        }


def apply_event(engine: Engine, event: Mapping[str, Any]) -> IncrementalResult:
    if not isinstance(event, Mapping):
        raise EventError("event must be an object", "$.event")
    old_result = engine.result()
    old_project = engine.project
    raw = copy.deepcopy(old_project.raw)
    updated_raw, event_type, entity_id = _apply_raw_event(raw, event)
    new_project = parse_project(updated_raw)
    new_graph = build_graph(new_project)
    affected_recipes, affected_demands, affected_details = _find_affected(
        engine,
        old_result,
        new_project,
        new_graph,
        event_type,
        entity_id,
    )

    cached = {
        item["demand"]["id"]: copy.deepcopy(item)
        for item in old_result.demand_results
        if item["demand"]["id"] not in affected_demands
    }
    merged_results: list[dict[str, Any]] = []
    for demand in new_project.demands:
        if demand.id in affected_demands:
            combos, near_plans = _search_demand(new_project, demand, strict=True)
            if not combos:
                _unused_combos, near_plans = _search_demand(
                    new_project, demand, strict=False
                )
            merged_results.append(
                {
                    "demand": {
                        "id": demand.id,
                        "name": demand.name,
                        "quantity": demand.quantity,
                        "asset_type": demand.asset_type,
                        "attributes": demand.attributes,
                        "required_processes": list(demand.required_processes),
                    },
                    "feasible": bool(combos),
                    "combination_count": len(combos),
                    "combinations": combos,
                    "missing_attribution": None
                    if combos
                    else _missing_attribution(new_project, demand, near_plans),
                }
            )
        else:
            merged_results.append(cached[demand.id])
    incremental_result = _finalize_result(
        new_project, new_graph, merged_results
    )
    full_result = Engine(new_project).analyze()
    per_demand = _compare_demands(incremental_result, full_result)
    discovery_equal = _canonical(
        incremental_result.discovery
    ) == _canonical(full_result.discovery)
    stats_equal = _canonical(incremental_result.stats) == _canonical(
        full_result.stats
    )
    graph_equal = _canonical(incremental_result.graph) == _canonical(
        full_result.graph
    )
    consistency = {
        "consistent": all(item["consistent"] for item in per_demand)
        and discovery_equal
        and stats_equal
        and graph_equal,
        "per_demand": per_demand,
        "global": {
            "discovery_equal": discovery_equal,
            "stats_equal": stats_equal,
            "graph_equal": graph_equal,
        },
        "compared_demands": len(per_demand),
    }
    affected_details["reused_demands"] = [
        demand.id
        for demand in new_project.demands
        if demand.id not in affected_demands
    ]
    affected_details["recomputed_demands"] = list(affected_demands)
    affected_details["recomputed_recipes"] = list(affected_recipes)
    engine.project = new_project
    engine.graph = new_graph
    engine._last_result = incremental_result
    return IncrementalResult(
        event=copy.deepcopy(dict(event)),
        affected=affected_details,
        incremental_result=incremental_result,
        full_result=full_result,
        consistency=consistency,
    )
