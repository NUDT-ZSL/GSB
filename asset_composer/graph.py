"""Composition graph projection with explicit constraints and step parameters."""

from __future__ import annotations

from typing import Any

from .models import Material, MaterialSlot, Project, Recipe
from .semantics import constraint_rows, effect_rows


def _slot_constraint_rows(slot: MaterialSlot) -> list[dict[str, Any]]:
    rows = constraint_rows(slot.constraints, source=f"slot:{slot.key}")
    for material_type in slot.types:
        rows.append(
            {
                "source": f"slot:{slot.key}",
                "attribute": "type",
                "operator": "eq",
                "value": material_type,
            }
        )
    if slot.material_id is not None:
        rows.append(
            {
                "source": f"slot:{slot.key}",
                "attribute": "id",
                "operator": "eq",
                "value": slot.material_id,
            }
        )
    return rows


def material_matches_slot(material: Material, slot: MaterialSlot) -> bool:
    if slot.material_id is not None and material.id != slot.material_id:
        return False
    if slot.types and material.type not in slot.types:
        return False
    values = {
        "id": material.id,
        "type": material.type,
        "duration": material.duration,
        "scene": material.scene,
        **material.attributes,
    }
    passed, _checks = evaluate_material_constraints(values, slot.constraints)
    return passed


def evaluate_material_constraints(
    values: dict[str, Any], constraints: dict[str, dict[str, Any]]
) -> tuple[bool, list[dict[str, Any]]]:
    from .semantics import evaluate_constraints

    return evaluate_constraints(
        values,
        constraints,
        source="material",
        missing_value=None,
    )


def build_graph(project: Project) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    node_ids: set[str] = set()

    def add_node(node: dict[str, Any]) -> None:
        if node["id"] not in node_ids:
            nodes.append(node)
            node_ids.add(node["id"])

    for material in project.materials:
        add_node(
            {
                "id": f"material:{material.id}",
                "type": "material",
                "entity_id": material.id,
                "label": material.id,
                "material_type": material.type,
                "scene": material.scene,
                "duration": material.duration,
                "available": material.available,
                "attributes": material.attributes,
            }
        )

    for recipe in project.recipes:
        add_node(
            {
                "id": f"recipe:{recipe.id}",
                "type": "recipe",
                "entity_id": recipe.id,
                "label": recipe.name,
                "output": {
                    "asset_type": recipe.output.asset_type,
                    "quantity": recipe.output.quantity,
                    "attribute_effects": recipe.output.attribute_effects,
                },
                "prerequisites": list(recipe.prerequisites),
                "aggregation": recipe.aggregation,
            }
        )
        for slot in recipe.required_materials:
            for material in project.materials:
                if not material_matches_slot(material, slot):
                    continue
                edges.append(
                    {
                        "id": f"recipe:{recipe.id}->material:{material.id}:{slot.key}",
                        "from": f"recipe:{recipe.id}",
                        "to": f"material:{material.id}",
                        "type": "requires_material",
                        "slot": slot.key,
                        "quantity_per_run": slot.quantity,
                        "material_type_filter": list(slot.types),
                        "constraints": _slot_constraint_rows(slot),
                    }
                )
        previous_id: str | None = None
        for order, step in enumerate(recipe.steps, start=1):
            intermediate_id = f"intermediate:{recipe.id}:{step.id}"
            add_node(
                {
                    "id": intermediate_id,
                    "type": "intermediate",
                    "entity_id": f"{recipe.id}:{step.id}",
                    "label": f"{recipe.id} / {step.name}",
                    "recipe_id": recipe.id,
                    "step_id": step.id,
                    "step_order": order,
                    "process": step.process,
                    "params": step.params,
                    "effects": step.effects,
                    "input_constraints": constraint_rows(
                        step.input_constraints, source=f"step:{step.id}"
                    ),
                }
            )
            edges.append(
                {
                    "id": f"recipe:{recipe.id}->{intermediate_id}",
                    "from": f"recipe:{recipe.id}",
                    "to": intermediate_id,
                    "type": "has_step",
                    "step_order": order,
                    "step_id": step.id,
                    "process": step.process,
                    "params": step.params,
                    "constraints": constraint_rows(
                        step.input_constraints, source=f"step:{step.id}"
                    ),
                    "effects": effect_rows(step.effects),
                }
            )
            if previous_id is not None:
                edges.append(
                    {
                        "id": f"{previous_id}->{intermediate_id}",
                        "from": previous_id,
                        "to": intermediate_id,
                        "type": "feeds",
                        "step_order": order,
                        "params": {"next_process": step.process},
                        "constraints": constraint_rows(
                            step.input_constraints, source=f"step:{step.id}"
                        ),
                    }
                )
            previous_id = intermediate_id
        for prerequisite in recipe.prerequisites:
            edges.append(
                {
                    "id": f"recipe:{recipe.id}->recipe:{prerequisite}:prerequisite",
                    "from": f"recipe:{recipe.id}",
                    "to": f"recipe:{prerequisite}",
                    "type": "requires_recipe",
                    "constraints": [],
                }
            )

    for demand in project.demands:
        add_node(
            {
                "id": f"demand:{demand.id}",
                "type": "demand",
                "entity_id": demand.id,
                "label": demand.name,
                "quantity": demand.quantity,
                "asset_type": demand.asset_type,
                "required_processes": list(demand.required_processes),
                "constraints": constraint_rows(
                    demand.attributes, source=f"demand:{demand.id}"
                ),
            }
        )
        for recipe in project.recipes:
            if recipe.output.asset_type != demand.asset_type:
                continue
            edges.append(
                {
                    "id": f"demand:{demand.id}->recipe:{recipe.id}",
                    "from": f"demand:{demand.id}",
                    "to": f"recipe:{recipe.id}",
                    "type": "candidate_recipe",
                    "constraints": constraint_rows(
                        demand.attributes, source=f"demand:{demand.id}"
                    ),
                    "required_processes": list(demand.required_processes),
                    "quantity": demand.quantity,
                }
            )

    nodes.sort(key=lambda item: (item["type"], item["id"]))
    edges.sort(key=lambda item: item["id"])
    node_counts: dict[str, int] = {}
    edge_counts: dict[str, int] = {}
    for node in nodes:
        node_counts[node["type"]] = node_counts.get(node["type"], 0) + 1
    for edge in edges:
        edge_counts[edge["type"]] = edge_counts.get(edge["type"], 0) + 1
    constraint_manifest = [
        {
            "edge_id": edge["id"],
            "from": edge["from"],
            "to": edge["to"],
            "type": edge["type"],
            "constraints": edge.get("constraints", []),
        }
        for edge in edges
        if edge.get("constraints")
    ]
    return {
        "nodes": nodes,
        "edges": edges,
        "node_counts": dict(sorted(node_counts.items())),
        "edge_counts": dict(sorted(edge_counts.items())),
        "constraint_manifest": constraint_manifest,
    }
