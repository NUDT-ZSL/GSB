"""Deterministic composition search, discovery, attribution and statistics."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Mapping

from .graph import build_graph, material_matches_slot
from .models import Demand, Material, Project, Recipe
from .semantics import (
    aggregate_sources,
    apply_effects,
    constraint_rows,
    deficit_for_constraint,
    evaluate_constraints,
    round_number,
)


MAX_PLANS_PER_RECIPE = 100_000


class SearchLimitError(RuntimeError):
    pass


@dataclass(frozen=True)
class _RawPlan:
    recipe: Recipe
    runs: int
    selections: tuple[tuple[str, tuple[str, ...]], ...]
    prerequisites: tuple["_RawPlan", ...]


@dataclass
class _EvaluatedPlan:
    recipe_plan: dict[str, Any]
    material_selections: list[dict[str, Any]]
    material_checks: list[dict[str, Any]]
    step_checks: list[dict[str, Any]]
    stock_checks: list[dict[str, Any]]
    output_attributes: dict[str, float]
    step_count: int
    material_use_units: int
    material_uses: dict[str, int]
    prerequisites: list["_EvaluatedPlan"]

    @property
    def all_step_checks_pass(self) -> bool:
        return all(item["passed"] for item in self.step_checks)

    @property
    def all_material_checks_pass(self) -> bool:
        return all(item["passed"] for item in self.material_checks)


def _material_selector_values(material: Material) -> dict[str, Any]:
    return {
        "id": material.id,
        "type": material.type,
        "duration": material.duration,
        "scene": material.scene,
        **material.attributes,
    }


def _candidate_material_ids(
    project: Project, recipe: Recipe, slot_key: str, *, strict: bool
) -> list[str]:
    slot = next(item for item in recipe.required_materials if item.key == slot_key)
    candidates: list[str] = []
    for material in project.materials:
        if slot.material_id is not None:
            if material.id != slot.material_id:
                continue
        elif slot.types and material.type not in slot.types:
            continue
        if strict and not material_matches_slot(material, slot):
            continue
        candidates.append(material.id)
    return sorted(candidates)


def _own_selection_options(
    project: Project, recipe: Recipe, runs: int, *, strict: bool
) -> list[tuple[tuple[str, tuple[str, ...]], ...]]:
    per_slot: list[list[tuple[str, tuple[str, ...]]]] = []
    material_map = project.material_by_id
    for slot in recipe.required_materials:
        candidates = _candidate_material_ids(
            project, recipe, slot.key, strict=strict
        )
        if not candidates:
            return []
        if strict:
            candidates = [
                material_id
                for material_id in candidates
                if material_map[material_id].available >= runs
            ]
        options: list[tuple[str, tuple[str, ...]]] = []
        for selection in itertools.combinations_with_replacement(
            candidates, slot.quantity
        ):
            counts: dict[str, int] = {}
            for material_id in selection:
                counts[material_id] = counts.get(material_id, 0) + 1
            if strict and any(
                count * runs > material_map[material_id].available
                for material_id, count in counts.items()
            ):
                continue
            options.append((slot.key, selection))
        if not options:
            return []
        per_slot.append(options)
    if not per_slot:
        return []
    return [
        tuple(selection)
        for selection in itertools.product(*per_slot)
    ]


def _iter_raw_plans(
    project: Project,
    recipe: Recipe,
    runs: int,
    *,
    strict: bool,
    counter: list[int],
) -> Iterator[_RawPlan]:
    recipes = project.recipe_by_id
    own_options = _own_selection_options(project, recipe, runs, strict=strict)
    if not own_options:
        return
    prerequisite_options: list[list[_RawPlan]] = []
    for prereq_id in recipe.prerequisites:
        prereq_plans = list(
            _iter_raw_plans(
                project,
                recipes[prereq_id],
                runs,
                strict=strict,
                counter=counter,
            )
        )
        if not prereq_plans:
            return
        prerequisite_options.append(prereq_plans)
    for own in own_options:
        combinations: Iterable[tuple[_RawPlan, ...]]
        if prerequisite_options:
            combinations = itertools.product(*prerequisite_options)
        else:
            combinations = [()]
        for prerequisite_combination in combinations:
            counter[0] += 1
            if counter[0] > MAX_PLANS_PER_RECIPE:
                raise SearchLimitError(
                    f"plan enumeration exceeded {MAX_PLANS_PER_RECIPE} for recipe {recipe.id}"
                )
            yield _RawPlan(
                recipe=recipe,
                runs=runs,
                selections=own,
                prerequisites=tuple(prerequisite_combination),
            )


def _evaluate_raw_plan(
    project: Project, raw_plan: _RawPlan, *, strict: bool
) -> _EvaluatedPlan:
    material_map = project.material_by_id
    recipe = raw_plan.recipe
    prerequisite_evaluations = [
        _evaluate_raw_plan(project, prereq, strict=strict)
        for prereq in raw_plan.prerequisites
    ]

    material_selections: list[dict[str, Any]] = []
    material_checks: list[dict[str, Any]] = []
    stock_checks: list[dict[str, Any]] = []
    material_uses: dict[str, int] = {}
    sources: list[dict[str, Any]] = []
    for slot_key, selection in raw_plan.selections:
        slot = next(item for item in recipe.required_materials if item.key == slot_key)
        counts: dict[str, int] = {}
        for material_id in selection:
            counts[material_id] = counts.get(material_id, 0) + 1
        for material_id in sorted(counts):
            material = material_map[material_id]
            count = counts[material_id]
            values = _material_selector_values(material)
            passed, checks = evaluate_constraints(
                values,
                slot.constraints,
                source=f"slot:{recipe.id}.{slot_key}.{material_id}",
                missing_value=None,
            )
            material_checks.extend(checks)
            selector_passed = (
                (slot.material_id is None or material.id == slot.material_id)
                and (not slot.types or material.type in slot.types)
            )
            if not selector_passed:
                material_checks.append(
                    {
                        "source": f"slot:{recipe.id}.{slot_key}.{material_id}",
                        "attribute": "selector",
                        "operator": "matches",
                        "expected": {
                            "material_id": slot.material_id,
                            "types": list(slot.types),
                        },
                        "actual": {"id": material.id, "type": material.type},
                        "passed": False,
                    }
                )
            total_units = count * raw_plan.runs
            material_uses[material_id] = material_uses.get(material_id, 0) + total_units
            material_selections.append(
                {
                    "recipe_id": recipe.id,
                    "slot": slot_key,
                    "material_id": material.id,
                    "material_type": material.type,
                    "scene": material.scene,
                    "units_per_run": count,
                    "recipe_runs": raw_plan.runs,
                    "total_units": total_units,
                    "attributes": material.attributes,
                    "duration": material.duration,
                }
            )
            for _ in range(count):
                sources.append(
                    {
                        "kind": "material",
                        "id": material.id,
                        "quantity": 1,
                        "duration": material.duration,
                        "attributes": material.attributes,
                    }
                )
    for prereq in prerequisite_evaluations:
        material_checks.extend(prereq.material_checks)
        stock_checks.extend(prereq.stock_checks)
        for material_id, count in prereq.material_uses.items():
            material_uses[material_id] = material_uses.get(material_id, 0) + count
        sources.append(
            {
                "kind": "prerequisite",
                "id": prereq.recipe_plan["recipe_id"],
                "quantity": prereq.recipe_plan["output_quantity"],
                "duration": prereq.output_attributes.get("duration", 0.0),
                "attributes": prereq.output_attributes,
            }
        )

    current = aggregate_sources(sources, recipe.aggregation)
    steps: list[dict[str, Any]] = []
    step_checks: list[dict[str, Any]] = []
    for step_order, step in enumerate(recipe.steps, start=1):
        before = dict(current)
        passed, checks = evaluate_constraints(
            before,
            step.input_constraints,
            source=f"step:{recipe.id}.{step.id}",
            missing_value=None,
        )
        step_checks.extend(checks)
        after, effect_ledger = apply_effects(before, step.effects)
        current = after
        steps.append(
            {
                "recipe_id": recipe.id,
                "step_id": step.id,
                "name": step.name,
                "process": step.process,
                "step_order": step_order,
                "execution_count": raw_plan.runs,
                "params": step.params,
                "constraints": checks,
                "effects": effect_ledger,
                "attributes_before": before,
                "attributes_after": after,
            }
        )
    current, output_effect_ledger = apply_effects(
        current, recipe.output.attribute_effects
    )

    for material_id, total in sorted(material_uses.items()):
        available = material_map[material_id].available
        stock_checks.append(
            {
                "material_id": material_id,
                "required_units": total,
                "available_units": available,
                "passed": total <= available,
            }
        )
    step_count = sum(
        len(item.recipe_plan["steps"]) * item.recipe_plan["runs"]
        for item in prerequisite_evaluations
    ) + len(steps) * raw_plan.runs
    recipe_plan = {
        "recipe_id": recipe.id,
        "recipe_name": recipe.name,
        "role": "root",
        "runs": raw_plan.runs,
        "output_asset_type": recipe.output.asset_type,
        "output_quantity": recipe.output.quantity * raw_plan.runs,
        "output_attributes": dict(current),
        "prerequisite_recipe_ids": [item.recipe_plan["recipe_id"] for item in prerequisite_evaluations],
        "material_selections": [
            item
            for item in material_selections
            if item["recipe_id"] == recipe.id
        ],
        "steps": steps,
        "output_effects": output_effect_ledger,
    }
    return _EvaluatedPlan(
        recipe_plan=recipe_plan,
        material_selections=material_selections
        + [
            item
            for prereq in prerequisite_evaluations
            for item in prereq.material_selections
        ],
        material_checks=material_checks,
        step_checks=step_checks,
        stock_checks=stock_checks,
        output_attributes=current,
        step_count=step_count,
        material_use_units=sum(material_uses.values()),
        material_uses=material_uses,
        prerequisites=prerequisite_evaluations,
    )


def _flatten_recipe_plans(
    plan: _EvaluatedPlan, *, role: str = "root"
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for prerequisite in plan.prerequisites:
        result.extend(_flatten_recipe_plans(prerequisite, role="prerequisite"))
    root = dict(plan.recipe_plan)
    root["role"] = role
    result.append(root)
    return result


def _flatten_steps(plan: _EvaluatedPlan) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for prerequisite in plan.prerequisites:
        result.extend(_flatten_steps(prerequisite))
    result.extend(plan.recipe_plan["steps"])
    for sequence, step in enumerate(result, start=1):
        step["sequence"] = sequence
    return result


def _process_order(recipe_plans: list[dict[str, Any]]) -> list[str]:
    result: list[str] = []
    for recipe_plan in recipe_plans:
        for step in recipe_plan["steps"]:
            if step["process"] not in result:
                result.append(step["process"])
    return result


def _material_signature(plan: _EvaluatedPlan) -> tuple[Any, ...]:
    rows = sorted(
        (
            item["recipe_id"],
            item["slot"],
            item["material_id"],
            item["units_per_run"],
        )
        for item in plan.material_selections
    )
    return tuple(rows)


def _recipe_signature(plan: _EvaluatedPlan) -> tuple[Any, ...]:
    parts: list[Any] = []
    for prerequisite in plan.prerequisites:
        parts.append(_recipe_signature(prerequisite))
    parts.append(
        (
            plan.recipe_plan["recipe_id"],
            plan.recipe_plan["runs"],
        )
    )
    return tuple(parts)


def _plan_signature(plan: _EvaluatedPlan) -> tuple[Any, ...]:
    return (
        _recipe_signature(plan),
        _material_signature(plan),
    )


def _plan_processes(recipe_plans: list[dict[str, Any]]) -> list[str]:
    return _process_order(recipe_plans)


def _normalized_deficit(
    actual: Any,
    constraint: Mapping[str, Any],
    bounds: Mapping[str, Mapping[str, float]],
    attr: str,
) -> float:
    raw = deficit_for_constraint(actual, constraint)
    if raw == 0:
        return 0.0
    if attr in bounds:
        width = bounds[attr]["max"] - bounds[attr]["min"]
        if width > 0:
            return raw / width
    return raw


def _attribute_deficits(
    attributes: Mapping[str, Any],
    requirements: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for attr in sorted(requirements):
        spec = requirements[attr]
        actual = attributes.get(attr)
        deficit = deficit_for_constraint(actual, spec)
        if deficit > 0:
            rows.append(
                {
                    "attribute": attr,
                    "requirements": dict(spec),
                    "actual": actual,
                    "deficit": deficit,
                }
            )
    return rows


class Engine:
    """Stateful kernel facade. Events update the project atomically."""

    def __init__(self, project: Project):
        self.project = project
        self.graph = build_graph(project)
        self._last_result: KernelResult | None = None

    def analyze(self) -> "KernelResult":
        result = _analyze_project(self.project, self.graph)
        self._last_result = result
        return result

    def result(self) -> "KernelResult":
        return self._last_result or self.analyze()

    def apply_event(self, event: Mapping[str, Any]) -> Any:
        from .incremental import apply_event

        return apply_event(self, event)


def _search_demand(
    project: Project,
    demand: Demand,
    *,
    strict: bool = True,
) -> tuple[list[dict[str, Any]], list[_EvaluatedPlan]]:
    material_map = project.material_by_id
    recipes = [
        recipe
        for recipe in project.recipes
        if recipe.output.asset_type == demand.asset_type
    ]
    candidates: list[tuple[tuple[Any, ...], _EvaluatedPlan]] = []
    near_plans: list[_EvaluatedPlan] = []
    for recipe in recipes:
        runs = max(1, math.ceil(demand.quantity / recipe.output.quantity))
        counter = [0]
        for raw_plan in _iter_raw_plans(
            project,
            recipe,
            runs,
            strict=strict,
            counter=counter,
        ):
            evaluated = _evaluate_raw_plan(project, raw_plan, strict=strict)
            if not strict:
                near_plans.append(evaluated)
                continue
            plan_steps = _flatten_steps(evaluated)
            recipe_plans = _flatten_recipe_plans(evaluated)
            processes = _plan_processes(recipe_plans)
            demand_passed, demand_checks = evaluate_constraints(
                evaluated.output_attributes,
                demand.attributes,
                source=f"demand:{demand.id}",
                missing_value=0.0,
            )
            missing_processes = [
                process
                for process in demand.required_processes
                if process not in processes
            ]
            output_quantity = (
                recipe.output.quantity * runs
            )
            quantity_passed = output_quantity >= demand.quantity
            all_materials_pass = evaluated.all_material_checks_pass
            all_steps_pass = evaluated.all_step_checks_pass
            all_stock_pass = all(item["passed"] for item in evaluated.stock_checks)
            feasible = (
                all_materials_pass
                and all_steps_pass
                and all_stock_pass
                and demand_passed
                and not missing_processes
                and quantity_passed
            )
            if not feasible:
                continue
            material_signature_rows = [
                [
                    item["recipe_id"],
                    item["slot"],
                    item["material_id"],
                    item["units_per_run"],
                ]
                for item in sorted(
                    evaluated.material_selections,
                    key=lambda item: (
                        item["recipe_id"],
                        item["slot"],
                        item["material_id"],
                        item["units_per_run"],
                    ),
                )
            ]
            sort_key = (
                evaluated.material_use_units,
                evaluated.step_count,
                recipe.id,
                tuple(tuple(row) for row in material_signature_rows),
            )
            material_selections = sorted(
                evaluated.material_selections,
                key=lambda item: (
                    item["recipe_id"],
                    item["slot"],
                    item["material_id"],
                ),
            )
            distinct_materials = len({item["material_id"] for item in material_selections})
            steps = sorted(plan_steps, key=lambda item: item["sequence"])
            combo = {
                "demand_id": demand.id,
                "recipe_id": recipe.id,
                "runs": runs,
                "output_asset_type": recipe.output.asset_type,
                "output_quantity": output_quantity,
                "material_use_units": evaluated.material_use_units,
                "distinct_material_count": distinct_materials,
                "material_reuse_units": evaluated.material_use_units - distinct_materials,
                "step_count": evaluated.step_count,
                "material_selections": material_selections,
                "recipe_plans": recipe_plans,
                "steps": steps,
                "output_effects": [
                    {
                        "recipe_id": recipe_plan["recipe_id"],
                        **effect,
                    }
                    for recipe_plan in recipe_plans
                    for effect in recipe_plan.get("output_effects", [])
                ],
                "output_attributes": evaluated.output_attributes,
                "processes": processes,
                "execution_basis": {
                    "material_checks": evaluated.material_checks,
                    "step_checks": evaluated.step_checks,
                    "stock_checks": evaluated.stock_checks,
                    "demand_checks": demand_checks,
                    "quantity_check": {
                        "required": demand.quantity,
                        "produced": output_quantity,
                        "passed": quantity_passed,
                    },
                    "required_processes": list(demand.required_processes),
                    "executed_processes": processes,
                    "missing_processes": missing_processes,
                    "all_passed": True,
                },
                "sort_key": [
                    evaluated.material_use_units,
                    evaluated.step_count,
                    recipe.id,
                    material_signature_rows,
                ],
                "canonical_signature": {
                    "recipe_path": [
                        plan["recipe_id"] for plan in recipe_plans
                    ],
                    "materials": material_signature_rows,
                },
            }
            candidates.append((sort_key, evaluated, combo))
    candidates.sort(key=lambda item: item[0])
    combos: list[dict[str, Any]] = []
    for index, (_sort_key, _evaluated, combo) in enumerate(candidates, start=1):
        combo["combination_id"] = f"{demand.id}::C{index:03d}"
        combos.append(combo)
    return combos, near_plans


def _near_candidates(
    project: Project,
    demand: Demand,
    near_plans: list[_EvaluatedPlan],
) -> list[dict[str, Any]]:
    material_map = project.material_by_id
    candidates: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for evaluated in near_plans:
        recipe_plans = _flatten_recipe_plans(evaluated)
        steps = _flatten_steps(evaluated)
        processes = _plan_processes(recipe_plans)
        missing_processes = [
            process
            for process in demand.required_processes
            if process not in processes
        ]
        deficits = _attribute_deficits(evaluated.output_attributes, demand.attributes)
        failed_material_checks = [
            item for item in evaluated.material_checks if not item["passed"]
        ]
        failed_step_checks = [
            item for item in evaluated.step_checks if not item["passed"]
        ]
        failed_stock = [item for item in evaluated.stock_checks if not item["passed"]]
        normalized = sum(
            _normalized_deficit(
                item["actual"],
                item["requirements"],
                project.attribute_bounds,
                item["attribute"],
            )
            for item in deficits
        )
        output_quantity = (
            evaluated.recipe_plan["output_quantity"]
        )
        quantity_gap = max(0, demand.quantity - output_quantity)
        normalized += quantity_gap
        material_selections = sorted(
            evaluated.material_selections,
            key=lambda item: (
                item["recipe_id"],
                item["slot"],
                item["material_id"],
            ),
        )
        candidate = {
            "recipe_id": evaluated.recipe_plan["recipe_id"],
            "runs": evaluated.recipe_plan["runs"],
            "output_asset_type": evaluated.recipe_plan["output_asset_type"],
            "output_quantity": output_quantity,
            "material_selections": material_selections,
            "output_attributes": evaluated.output_attributes,
            "deficits": deficits,
            "quantity_gap": quantity_gap,
            "missing_processes": missing_processes,
            "failed_material_constraints": failed_material_checks,
            "failed_step_constraints": failed_step_checks,
            "failed_stock_checks": failed_stock,
            "processes": processes,
            "material_use_units": evaluated.material_use_units,
            "step_count": evaluated.step_count,
            "steps": steps,
        }
        rank = (
            len(failed_stock),
            len(failed_material_checks),
            len(failed_step_checks),
            len(missing_processes),
            round(normalized, 9),
            evaluated.material_use_units,
            evaluated.step_count,
            evaluated.recipe_plan["recipe_id"],
            _plan_signature(evaluated),
        )
        candidates.append((rank, candidate))
    candidates.sort(key=lambda item: item[0])
    result: list[dict[str, Any]] = []
    for index, (_rank, candidate) in enumerate(candidates[:5], start=1):
        candidate["candidate_id"] = f"{demand.id}::NEAR{index:03d}"
        result.append(candidate)
    return result


def _missing_attribution(
    project: Project,
    demand: Demand,
    near_plans: list[_EvaluatedPlan],
) -> dict[str, Any]:
    matching_recipes = [
        recipe
        for recipe in project.recipes
        if recipe.output.asset_type == demand.asset_type
    ]
    items: list[dict[str, Any]] = []
    missing_material_slots: list[dict[str, Any]] = []
    for recipe in matching_recipes:
        for slot in recipe.required_materials:
            candidates = _candidate_material_ids(
                project, recipe, slot.key, strict=False
            )
            if candidates:
                continue
            item = {
                "kind": "missing_material",
                "recipe_id": recipe.id,
                "slot": slot.key,
                "required_quantity_per_run": slot.quantity,
                "material_id": slot.material_id,
                "types": list(slot.types),
                "constraints": constraint_rows(
                    slot.constraints, source=f"slot:{slot.key}"
                ),
                "message": (
                    f"配方 {recipe.id} 的槽位 {slot.key} 找不到可用素材"
                ),
            }
            items.append(item)
            missing_material_slots.append(item)

    stock_shortages: dict[str, dict[str, Any]] = {}
    for evaluated in near_plans:
        for check in evaluated.stock_checks:
            if check["passed"]:
                continue
            material_id = check["material_id"]
            current = stock_shortages.get(material_id)
            if current is None or check["required_units"] > current["required_units"]:
                stock_shortages[material_id] = {
                    "kind": "missing_material",
                    "reason": "insufficient_stock",
                    "material_id": material_id,
                    "required_units": check["required_units"],
                    "available_units": check["available_units"],
                    "message": (
                        f"素材 {material_id} 需要 {check['required_units']} 个单位，"
                        f"当前库存仅 {check['available_units']} 个"
                    ),
                }
    for material_id in sorted(stock_shortages):
        items.append(stock_shortages[material_id])

    available_processes: set[str] = set()
    for recipe in matching_recipes:
        stack = [recipe]
        seen: set[str] = set()
        while stack:
            current = stack.pop()
            if current.id in seen:
                continue
            seen.add(current.id)
            available_processes.update(step.process for step in current.steps)
            stack.extend(project.recipe_by_id[p] for p in current.prerequisites)
    missing_processes = [
        process for process in demand.required_processes if process not in available_processes
    ]
    if not matching_recipes:
        missing_processes = list(demand.required_processes) or [
            f"produce:{demand.asset_type}"
        ]
    if missing_processes:
        items.append(
            {
                "kind": "missing_step",
                "processes": missing_processes,
                "message": "没有任何可达配方提供所需加工步骤",
            }
        )

    best_by_attr: dict[str, dict[str, Any]] = {}
    for evaluated in near_plans:
        for attr in sorted(demand.attributes):
            actual = evaluated.output_attributes.get(attr)
            deficit = deficit_for_constraint(actual, demand.attributes[attr])
            if deficit <= 0:
                continue
            current = best_by_attr.get(attr)
            if current is None or deficit < current["deficit"]:
                best_by_attr[attr] = {
                    "kind": "attribute_gap",
                    "attribute": attr,
                    "requirements": dict(demand.attributes[attr]),
                    "best_actual": actual,
                    "deficit": deficit,
                    "message": (
                        f"最接近产物的 {attr}={actual!r} 未达到目标 "
                        f"{demand.attributes[attr]!r}"
                    ),
                }
    for attr in sorted(best_by_attr):
        items.append(best_by_attr[attr])

    closest = _near_candidates(project, demand, near_plans)
    if not closest and not items and not matching_recipes:
        items.append(
            {
                "kind": "missing_step",
                "processes": [f"produce:{demand.asset_type}"],
                "message": "没有能够产出目标资产类型的配方",
            }
        )
    elif not closest and not items:
        items.append(
            {
                "kind": "attribute_gap",
                "attribute": None,
                "requirements": {},
                "best_actual": None,
                "deficit": None,
                "message": "配方存在，但没有可枚举的素材选择组合",
            }
        )
    return {
        "demand_id": demand.id,
        "items": items,
        "missing_material_slots": missing_material_slots,
        "closest_candidates": closest,
        "note": "该需求没有任何可行组合；可达但未被选用的组合不会出现在这里。",
    }


def _demand_to_dict(demand: Demand) -> dict[str, Any]:
    return {
        "id": demand.id,
        "name": demand.name,
        "quantity": demand.quantity,
        "asset_type": demand.asset_type,
        "attributes": demand.attributes,
        "required_processes": list(demand.required_processes),
    }


def _analyze_project(project: Project, graph: dict[str, Any]) -> "KernelResult":
    demand_results: list[dict[str, Any]] = []
    all_near_plans: dict[str, list[_EvaluatedPlan]] = {}
    for demand in project.demands:
        combos, near_plans = _search_demand(project, demand, strict=True)
        if not combos:
            _unused_combos, near_plans = _search_demand(
                project, demand, strict=False
            )
        all_near_plans[demand.id] = near_plans
        result = {
            "demand": _demand_to_dict(demand),
            "feasible": bool(combos),
            "combination_count": len(combos),
            "combinations": combos,
            "missing_attribution": None
            if combos
            else _missing_attribution(project, demand, near_plans),
        }
        demand_results.append(result)
    return _finalize_result(project, graph, demand_results)


def _finalize_result(
    project: Project,
    graph: dict[str, Any],
    demand_results: list[dict[str, Any]],
) -> "KernelResult":
    discovery = _build_discovery(project, demand_results)
    stats = _build_stats(project, demand_results, discovery)
    summary = {
        "project_id": project.project_id,
        "name": project.name,
        "materials": len(project.materials),
        "recipes": len(project.recipes),
        "demands": len(project.demands),
        "feasible_demands": sum(1 for item in demand_results if item["feasible"]),
        "missing_demands": sum(1 for item in demand_results if not item["feasible"]),
        "combinations": sum(item["combination_count"] for item in demand_results),
    }
    return KernelResult(
        project=project,
        graph=graph,
        demand_results=demand_results,
        discovery=discovery,
        stats=stats,
        summary=summary,
        search_metadata={
            "sort_order": ["material_use_units", "step_count", "recipe_id", "canonical_material_signature"],
            "deterministic": True,
            "max_plans_per_recipe": MAX_PLANS_PER_RECIPE,
        },
    )


def _build_discovery(
    project: Project, demand_results: list[dict[str, Any]]
) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    first_by_recipe: dict[str, dict[str, Any]] = {}
    first_order = 0
    for demand_result in demand_results:
        demand_id = demand_result["demand"]["id"]
        for combo in demand_result["combinations"]:
            recipe_path: list[str] = []
            for recipe_plan in combo["recipe_plans"]:
                recipe_id = recipe_plan["recipe_id"]
                recipe_path.append(recipe_id)
                already = first_by_recipe.get(recipe_id)
                if already is None:
                    first_order += 1
                    first_id = f"FD{first_order:03d}"
                    event = {
                        "event_id": f"DE{len(events) + 1:04d}",
                        "status": "first",
                        "discovery_index": first_order,
                        "first_discovery_id": first_id,
                        "recipe_id": recipe_id,
                        "demand_id": demand_id,
                        "combination_id": combo["combination_id"],
                        "path": {
                            "demand_id": demand_id,
                            "combination_id": combo["combination_id"],
                            "recipe_id": recipe_id,
                            "material_ids": sorted(
                                {
                                    item["material_id"]
                                    for item in recipe_plan["material_selections"]
                                }
                            ),
                            "prerequisite_recipe_ids": list(
                                recipe_plan["prerequisite_recipe_ids"]
                            ),
                            "recipe_path": list(recipe_path),
                        },
                    }
                    first_by_recipe[recipe_id] = event
                else:
                    event = {
                        "event_id": f"DE{len(events) + 1:04d}",
                        "status": "duplicate",
                        "discovery_index": None,
                        "first_discovery_id": already["first_discovery_id"],
                        "first_discovery_index": already["discovery_index"],
                        "recipe_id": recipe_id,
                        "demand_id": demand_id,
                        "combination_id": combo["combination_id"],
                        "path": {
                            "demand_id": demand_id,
                            "combination_id": combo["combination_id"],
                            "recipe_id": recipe_id,
                            "material_ids": sorted(
                                {
                                    item["material_id"]
                                    for item in recipe_plan["material_selections"]
                                }
                            ),
                            "prerequisite_recipe_ids": list(
                                recipe_plan["prerequisite_recipe_ids"]
                            ),
                            "recipe_path": list(recipe_path),
                        },
                    }
                events.append(event)

    duplicate_counts: dict[str, int] = {}
    for event in events:
        if event["status"] == "duplicate":
            recipe_id = event["recipe_id"]
            duplicate_counts[recipe_id] = duplicate_counts.get(recipe_id, 0) + 1
    first_table: list[dict[str, Any]] = []
    for recipe in project.recipes:
        first = first_by_recipe.get(recipe.id)
        if first is None:
            continue
        first_table.append(
            {
                "recipe_id": recipe.id,
                "recipe_name": recipe.name,
                "discovery_index": first["discovery_index"],
                "first_discovery_id": first["first_discovery_id"],
                "demand_id": first["demand_id"],
                "combination_id": first["combination_id"],
                "path": first["path"],
                "duplicate_count": duplicate_counts.get(recipe.id, 0),
            }
        )
    first_table.sort(key=lambda item: item["discovery_index"])
    reachable = set(first_by_recipe)
    unreachable = [
        {
            "recipe_id": recipe.id,
            "recipe_name": recipe.name,
            "output_asset_type": recipe.output.asset_type,
            "reason": "没有任何可行需求组合触达该配方",
        }
        for recipe in project.recipes
        if recipe.id not in reachable
    ]
    return {
        "events": events,
        "first_discoveries": first_table,
        "unreachable_recipes": unreachable,
        "distribution": {
            "first": sum(1 for event in events if event["status"] == "first"),
            "duplicate": sum(1 for event in events if event["status"] == "duplicate"),
            "total": len(events),
            "reachable_recipes": len(reachable),
            "unreachable_recipes": len(unreachable),
        },
    }


def _build_stats(
    project: Project,
    demand_results: list[dict[str, Any]],
    discovery: dict[str, Any],
) -> dict[str, Any]:
    material_usage: dict[str, dict[str, Any]] = {
        material.id: {
            "material_id": material.id,
            "material_type": material.type,
            "scene": material.scene,
            "attributes": material.attributes,
            "available": material.available,
            "reference_count": 0,
            "combination_references": 0,
            "combination_ids": set(),
            "recipes": set(),
        }
        for material in project.materials
    }
    recipe_usage: dict[str, dict[str, Any]] = {
        recipe.id: {
            "recipe_id": recipe.id,
            "recipe_name": recipe.name,
            "output_asset_type": recipe.output.asset_type,
            "combination_references": 0,
            "executions": 0,
            "step_executions": 0,
            "demands": set(),
            "duplicate_discoveries": 0,
        }
        for recipe in project.recipes
    }
    duplicate_counts: dict[str, int] = {}
    for event in discovery["events"]:
        if event["status"] == "duplicate":
            duplicate_counts[event["recipe_id"]] = (
                duplicate_counts.get(event["recipe_id"], 0) + 1
            )
    total_units = 0
    for demand_result in demand_results:
        demand_id = demand_result["demand"]["id"]
        for combo in demand_result["combinations"]:
            combo_id = combo["combination_id"]
            for selection in combo["material_selections"]:
                stats = material_usage[selection["material_id"]]
                stats["reference_count"] += selection["total_units"]
                stats["combination_ids"].add(combo_id)
                stats["recipes"].add(selection["recipe_id"])
                total_units += selection["total_units"]
            for recipe_plan in combo["recipe_plans"]:
                stats = recipe_usage[recipe_plan["recipe_id"]]
                stats["combination_references"] += 1
                stats["executions"] += recipe_plan["runs"]
                stats["step_executions"] += (
                    len(recipe_plan["steps"]) * recipe_plan["runs"]
                )
                stats["demands"].add(demand_id)
    for recipe_id, count in duplicate_counts.items():
        recipe_usage[recipe_id]["duplicate_discoveries"] = count

    material_rows: list[dict[str, Any]] = []
    for material in project.materials:
        row = dict(material_usage[material.id])
        row["combination_references"] = len(row["combination_ids"])
        row["combination_ids"] = sorted(row["combination_ids"])
        row["recipes"] = sorted(row["recipes"])
        material_rows.append(row)
    material_rows.sort(key=lambda item: (-item["reference_count"], item["material_id"]))

    recipe_rows: list[dict[str, Any]] = []
    for recipe in project.recipes:
        row = dict(recipe_usage[recipe.id])
        row["demands"] = sorted(row["demands"])
        recipe_rows.append(row)
    recipe_rows.sort(
        key=lambda item: (-item["executions"], -item["combination_references"], item["recipe_id"])
    )

    return {
        "materials": {
            "rows": material_rows,
            "total_reference_units": total_units,
            "used_materials": sum(1 for row in material_rows if row["reference_count"] > 0),
            "unused_materials": [
                row["material_id"] for row in material_rows if row["reference_count"] == 0
            ],
        },
        "recipes": {
            "rows": recipe_rows,
            "used_recipes": sum(
                1 for row in recipe_rows if row["combination_references"] > 0
            ),
        },
        "discovery_distribution": discovery["distribution"],
    }


@dataclass
class KernelResult:
    project: Project
    graph: dict[str, Any]
    demand_results: list[dict[str, Any]]
    discovery: dict[str, Any]
    stats: dict[str, Any]
    summary: dict[str, Any]
    search_metadata: dict[str, Any]

    def to_dict(self, *, include_project: bool = True) -> dict[str, Any]:
        payload = {
            "summary": self.summary,
            "search_metadata": self.search_metadata,
            "graph": self.graph,
            "demand_results": self.demand_results,
            "discovery": self.discovery,
            "stats": self.stats,
        }
        if include_project:
            payload["project"] = self.project.raw
        return payload

    def demand_result(self, demand_id: str) -> dict[str, Any] | None:
        return next(
            (
                item
                for item in self.demand_results
                if item["demand"]["id"] == demand_id
            ),
            None,
        )

    def search_assets(
        self,
        *,
        material_type: str | None = None,
        attributes: Mapping[str, float] | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        attributes = attributes or {}
        query_lower = query.lower() if query else None
        materials: list[dict[str, Any]] = []
        for row in self.stats["materials"]["rows"]:
            if material_type and row["material_type"] != material_type:
                continue
            if any(
                row["attributes"].get(attr, float("-inf")) < expected
                for attr, expected in attributes.items()
            ):
                continue
            if query_lower:
                haystack = " ".join(
                    [
                        row["material_id"],
                        row["material_type"],
                        row["scene"],
                        *row["recipes"],
                    ]
                ).lower()
                if query_lower not in haystack:
                    continue
            materials.append(row)
        recipes: list[dict[str, Any]] = []
        for row in self.stats["recipes"]["rows"]:
            if query_lower:
                haystack = " ".join(
                    [row["recipe_id"], row["recipe_name"], row["output_asset_type"]]
                ).lower()
                if query_lower not in haystack:
                    continue
            recipes.append(row)
        return {
            "filters": {
                "material_type": material_type,
                "attributes": dict(attributes),
                "query": query,
            },
            "materials": materials,
            "recipes": recipes,
        }
