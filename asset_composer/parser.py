"""JSON parsing and all-or-nothing project validation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable

from .errors import ProjectLoadError, ProjectValidationError, ValidationIssue
from .models import (
    AttributeBounds,
    Constraints,
    Demand,
    Material,
    MaterialSlot,
    OutputSpec,
    Project,
    Recipe,
    Step,
)


SCHEMA_VERSION = 1
_EFFECT_OPS = {"add", "mul", "set"}
_CONSTRAINT_OPS = {"min", "max", "eq", "in", "not_in"}
_AGGREGATIONS = {"mean", "sum", "max", "min"}
_BOOLEAN_TYPES = (bool,)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, _BOOLEAN_TYPES)
        and math.isfinite(float(value))
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, _BOOLEAN_TYPES)


def _join(path: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else key


class _Validator:
    def __init__(self, raw: dict[str, Any]):
        self.raw = raw
        self.issues: list[ValidationIssue] = []
        self.bounds: AttributeBounds = {}
        self.materials: list[Material] = []
        self.recipes: list[Recipe] = []
        self.demands: list[Demand] = []

    def add(self, code: str, path: str, message: str) -> None:
        self.issues.append(ValidationIssue(code, path, message))

    def validate(self) -> Project:
        self._validate_header_and_bounds()
        self._validate_materials()
        self._validate_recipes()
        self._validate_demands()
        self._validate_cross_references()
        if self.issues:
            raise ProjectValidationError(self.issues)
        return Project(
            schema_version=SCHEMA_VERSION,
            project_id=self.raw["project_id"],
            name=self.raw.get("name", self.raw["project_id"]),
            attribute_bounds=self.bounds,
            materials=tuple(self.materials),
            recipes=tuple(self.recipes),
            demands=tuple(self.demands),
            raw=json.loads(json.dumps(self.raw)),
        )

    def _validate_header_and_bounds(self) -> None:
        schema_version = self.raw.get("schema_version")
        if schema_version != SCHEMA_VERSION:
            self.add(
                "unsupported_schema",
                "$.schema_version",
                f"must be {SCHEMA_VERSION}, got {schema_version!r}",
            )

        project_id = self.raw.get("project_id")
        if not isinstance(project_id, str) or not project_id.strip():
            self.add(
                "invalid_project_id",
                "$.project_id",
                "must be a non-empty string",
            )
        name = self.raw.get("name", project_id)
        if not isinstance(name, str) or not name.strip():
            self.add("invalid_project_name", "$.name", "must be a non-empty string")

        raw_bounds = self.raw.get("attribute_bounds", {})
        if not isinstance(raw_bounds, dict):
            self.add(
                "invalid_attribute_bounds",
                "$.attribute_bounds",
                "must be an object",
            )
            return
        for attr, bounds in raw_bounds.items():
            path = _join("$.attribute_bounds", attr)
            if not isinstance(attr, str) or not attr:
                self.add("invalid_attribute_name", path, "attribute name is empty")
                continue
            if not isinstance(bounds, dict):
                self.add("invalid_attribute_bound", path, "must be an object")
                continue
            lower = bounds.get("min")
            upper = bounds.get("max")
            if not _is_number(lower) or not _is_number(upper):
                self.add(
                    "invalid_attribute_bound",
                    path,
                    "min and max must be finite numbers",
                )
                continue
            if float(lower) > float(upper):
                self.add(
                    "invalid_attribute_bound",
                    path,
                    "min must not be greater than max",
                )
                continue
            self.bounds[attr] = {"min": float(lower), "max": float(upper)}

        for section in ("materials", "recipes", "demands"):
            if not isinstance(self.raw.get(section), list):
                self.add(
                    "invalid_section",
                    f"$.{section}",
                    "must be an array",
                )

    def _validate_attribute_value(
        self, attr: str, value: Any, path: str, *, context: str
    ) -> None:
        if not _is_number(value):
            self.add(
                "invalid_attribute_value",
                path,
                f"{context} attribute {attr!r} must be a finite number",
            )
            return
        if attr in self.bounds:
            lower = self.bounds[attr]["min"]
            upper = self.bounds[attr]["max"]
            if not lower <= float(value) <= upper:
                self.add(
                    "attribute_out_of_range",
                    path,
                    f"{context} {attr}={value!r} is outside [{lower}, {upper}]",
                )

    def _validate_constraints(
        self,
        value: Any,
        path: str,
        *,
        context: str,
        check_bounds: bool = True,
    ) -> Constraints:
        if value is None:
            return {}
        if not isinstance(value, dict):
            self.add("invalid_constraints", path, f"{context} must be an object")
            return {}
        result: Constraints = {}
        for attr, spec in value.items():
            attr_path = _join(path, attr)
            if not isinstance(attr, str) or not attr:
                self.add(
                    "invalid_constraint_attribute",
                    attr_path,
                    "constraint attribute name is empty",
                )
                continue
            if not isinstance(spec, dict) or not spec:
                self.add(
                    "invalid_constraint",
                    attr_path,
                    "constraint must be a non-empty object",
                )
                continue
            unknown_ops = sorted(set(spec) - _CONSTRAINT_OPS)
            if unknown_ops:
                self.add(
                    "unknown_constraint_op",
                    attr_path,
                    f"unsupported operators: {', '.join(unknown_ops)}",
                )
                continue
            clean: dict[str, Any] = {}
            for op, operand in spec.items():
                op_path = _join(attr_path, op)
                if op in {"min", "max"}:
                    if not _is_number(operand):
                        self.add(
                            "invalid_constraint_operand",
                            op_path,
                            "must be a finite number",
                        )
                        continue
                    if check_bounds and attr in self.bounds:
                        lower = self.bounds[attr]["min"]
                        upper = self.bounds[attr]["max"]
                        if not lower <= float(operand) <= upper:
                            self.add(
                                "attribute_out_of_range",
                                op_path,
                                f"target {operand!r} is outside [{lower}, {upper}]",
                            )
                    clean[op] = float(operand)
                elif op == "eq":
                    if not (_is_number(operand) or isinstance(operand, str)):
                        self.add(
                            "invalid_constraint_operand",
                            op_path,
                            "must be a finite number or string",
                        )
                        continue
                    if _is_number(operand):
                        if check_bounds and attr in self.bounds:
                            lower = self.bounds[attr]["min"]
                            upper = self.bounds[attr]["max"]
                            if not lower <= float(operand) <= upper:
                                self.add(
                                    "attribute_out_of_range",
                                    op_path,
                                    f"target {operand!r} is outside [{lower}, {upper}]",
                                )
                        clean[op] = float(operand)
                    else:
                        clean[op] = operand
                else:
                    if not isinstance(operand, list) or not operand:
                        self.add(
                            "invalid_constraint_operand",
                            op_path,
                            "must be a non-empty array",
                        )
                        continue
                    if not all(_is_number(item) or isinstance(item, str) for item in operand):
                        self.add(
                            "invalid_constraint_operand",
                            op_path,
                            "array values must be finite numbers or strings",
                        )
                        continue
                    clean[op] = [
                        float(item) if _is_number(item) else item for item in operand
                    ]
            lower = clean.get("min")
            upper = clean.get("max")
            if (
                isinstance(lower, float)
                and isinstance(upper, float)
                and lower > upper
            ):
                self.add(
                    "invalid_constraint",
                    attr_path,
                    "min must not be greater than max",
                )
            result[attr] = clean
        return result

    def _validate_effects(
        self, value: Any, path: str, *, context: str
    ) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            self.add("invalid_effects", path, f"{context} must be an object")
            return {}
        result: dict[str, Any] = {}
        for attr, effect in value.items():
            attr_path = _join(path, attr)
            if not isinstance(attr, str) or not attr:
                self.add(
                    "invalid_effect_attribute",
                    attr_path,
                    "effect attribute name is empty",
                )
                continue
            if _is_number(effect):
                result[attr] = float(effect)
                continue
            if not isinstance(effect, dict):
                self.add(
                    "invalid_effect",
                    attr_path,
                    "effect must be a finite number or operation object",
                )
                continue
            unknown_ops = sorted(set(effect) - _EFFECT_OPS)
            if unknown_ops:
                self.add(
                    "unknown_effect_op",
                    attr_path,
                    f"unsupported operations: {', '.join(unknown_ops)}",
                )
                continue
            if len(effect) != 1:
                self.add(
                    "invalid_effect",
                    attr_path,
                    "operation object must contain exactly one operation",
                )
                continue
            op, operand = next(iter(effect.items()))
            if not _is_number(operand):
                self.add(
                    "invalid_effect_operand",
                    _join(attr_path, op),
                    "must be a finite number",
                )
                continue
            result[attr] = {op: float(operand)}
        return result

    def _validate_materials(self) -> None:
        raw_materials = self.raw.get("materials")
        if not isinstance(raw_materials, list):
            return
        seen: dict[str, int] = {}
        for index, raw in enumerate(raw_materials):
            path = f"$.materials[{index}]"
            if not isinstance(raw, dict):
                self.add("invalid_material", path, "must be an object")
                continue
            ok = True
            material_id = raw.get("id")
            if not isinstance(material_id, str) or not material_id.strip():
                self.add(
                    "invalid_material_id",
                    _join(path, "id"),
                    "must be a non-empty string",
                )
                ok = False
            elif material_id in seen:
                self.add(
                    "duplicate_material_id",
                    _join(path, "id"),
                    f"material id {material_id!r} already used at index {seen[material_id]}",
                )
                ok = False
            else:
                seen[material_id] = index

            material_type = raw.get("type")
            if not isinstance(material_type, str) or not material_type.strip():
                self.add(
                    "invalid_material_type",
                    _join(path, "type"),
                    "must be a non-empty string",
                )
                ok = False
            duration = raw.get("duration")
            if not _is_number(duration) or float(duration) <= 0:
                self.add(
                    "invalid_material_duration",
                    _join(path, "duration"),
                    "must be a positive finite number",
                )
                ok = False
            elif "duration" in self.bounds:
                lower = self.bounds["duration"]["min"]
                upper = self.bounds["duration"]["max"]
                if not lower <= float(duration) <= upper:
                    self.add(
                        "attribute_out_of_range",
                        _join(path, "duration"),
                        f"duration={duration!r} is outside [{lower}, {upper}]",
                    )
                    ok = False
            scene = raw.get("scene")
            if not isinstance(scene, str) or not scene.strip():
                self.add(
                    "invalid_material_scene",
                    _join(path, "scene"),
                    "must be a non-empty string",
                )
                ok = False
            attributes = raw.get("attributes")
            clean_attributes: dict[str, float] = {}
            if not isinstance(attributes, dict):
                self.add(
                    "invalid_material_attributes",
                    _join(path, "attributes"),
                    "must be an object",
                )
                ok = False
            else:
                for attr, value in attributes.items():
                    attr_path = _join(_join(path, "attributes"), attr)
                    if not isinstance(attr, str) or not attr:
                        self.add(
                            "invalid_attribute_name",
                            attr_path,
                            "attribute name is empty",
                        )
                        ok = False
                        continue
                    before = len(self.issues)
                    self._validate_attribute_value(
                        attr, value, attr_path, context="material"
                    )
                    if len(self.issues) != before:
                        ok = False
                    if _is_number(value):
                        clean_attributes[attr] = float(value)
            available = raw.get("available", 1)
            if not _is_int(available) or available <= 0:
                self.add(
                    "invalid_material_available",
                    _join(path, "available"),
                    "must be a positive integer",
                )
                ok = False
            if ok:
                self.materials.append(
                    Material(
                        id=material_id,
                        type=material_type,
                        duration=float(duration),
                        scene=scene,
                        attributes=clean_attributes,
                        available=available,
                    )
                )

    def _validate_slots(self, raw_slots: Any, path: str) -> tuple[MaterialSlot, ...]:
        if not isinstance(raw_slots, list):
            self.add("invalid_required_materials", path, "must be an array")
            return ()
        if not raw_slots:
            self.add(
                "empty_required_materials",
                path,
                "a recipe must require at least one base material",
            )
            return ()
        slots: list[MaterialSlot] = []
        seen_keys: dict[str, int] = {}
        for index, raw in enumerate(raw_slots):
            slot_path = f"{path}[{index}]"
            if not isinstance(raw, dict):
                self.add("invalid_material_slot", slot_path, "must be an object")
                continue
            ok = True
            key = raw.get("key")
            if not isinstance(key, str) or not key.strip():
                self.add(
                    "invalid_slot_key",
                    _join(slot_path, "key"),
                    "must be a non-empty string",
                )
                ok = False
            elif key in seen_keys:
                self.add(
                    "duplicate_slot_key",
                    _join(slot_path, "key"),
                    f"slot key {key!r} already used at index {seen_keys[key]}",
                )
                ok = False
            else:
                seen_keys[key] = index
            quantity = raw.get("quantity", 1)
            if not _is_int(quantity) or quantity <= 0:
                self.add(
                    "invalid_slot_quantity",
                    _join(slot_path, "quantity"),
                    "must be a positive integer",
                )
                ok = False
            material_id = raw.get("material_id")
            if material_id is not None and (
                not isinstance(material_id, str) or not material_id.strip()
            ):
                self.add(
                    "invalid_slot_material_id",
                    _join(slot_path, "material_id"),
                    "must be a non-empty string when supplied",
                )
                ok = False
            raw_types = raw.get("types", [])
            if raw_types is None:
                raw_types = []
            if not isinstance(raw_types, list) or not all(
                isinstance(item, str) and item.strip() for item in raw_types
            ):
                self.add(
                    "invalid_slot_types",
                    _join(slot_path, "types"),
                    "must be an array of non-empty strings",
                )
                ok = False
                raw_types = []
            if material_id is None and not raw_types:
                self.add(
                    "empty_slot_selector",
                    slot_path,
                    "slot must declare material_id or at least one type",
                )
                ok = False
            constraints = self._validate_constraints(
                raw.get("constraints", {}),
                _join(slot_path, "constraints"),
                context="material slot constraints",
            )
            if ok:
                slots.append(
                    MaterialSlot(
                        key=key,
                        quantity=quantity,
                        material_id=material_id,
                        types=tuple(dict.fromkeys(raw_types)),
                        constraints=constraints,
                    )
                )
        return tuple(slots)

    def _validate_steps(self, raw_steps: Any, path: str) -> tuple[Step, ...]:
        if not isinstance(raw_steps, list):
            self.add("invalid_steps", path, "must be an array")
            return ()
        if not raw_steps:
            self.add(
                "empty_steps",
                path,
                "a recipe must declare at least one processing step",
            )
            return ()
        steps: list[Step] = []
        seen: dict[str, int] = {}
        for index, raw in enumerate(raw_steps):
            step_path = f"{path}[{index}]"
            if not isinstance(raw, dict):
                self.add("invalid_step", step_path, "must be an object")
                continue
            ok = True
            step_id = raw.get("id")
            if not isinstance(step_id, str) or not step_id.strip():
                self.add(
                    "invalid_step_id",
                    _join(step_path, "id"),
                    "must be a non-empty string",
                )
                ok = False
            elif step_id in seen:
                self.add(
                    "duplicate_step_id",
                    _join(step_path, "id"),
                    f"step id {step_id!r} already used at index {seen[step_id]}",
                )
                ok = False
            else:
                seen[step_id] = index
            name = raw.get("name", step_id)
            if not isinstance(name, str) or not name.strip():
                self.add(
                    "invalid_step_name",
                    _join(step_path, "name"),
                    "must be a non-empty string",
                )
                ok = False
            process = raw.get("process")
            if not isinstance(process, str) or not process.strip():
                self.add(
                    "invalid_step_process",
                    _join(step_path, "process"),
                    "must be a non-empty string",
                )
                ok = False
            params = raw.get("params", {})
            if not isinstance(params, dict):
                self.add(
                    "invalid_step_params",
                    _join(step_path, "params"),
                    "must be an object",
                )
                ok = False
                params = {}
            input_constraints = self._validate_constraints(
                raw.get("input_constraints", {}),
                _join(step_path, "input_constraints"),
                context="step input constraints",
            )
            effects = self._validate_effects(
                raw.get("effects", {}),
                _join(step_path, "effects"),
                context="step effects",
            )
            if ok:
                steps.append(
                    Step(
                        id=step_id,
                        name=name,
                        process=process,
                        params=dict(params),
                        input_constraints=input_constraints,
                        effects=effects,
                    )
                )
        return tuple(steps)

    def _validate_recipes(self) -> None:
        raw_recipes = self.raw.get("recipes")
        if not isinstance(raw_recipes, list):
            return
        seen: dict[str, int] = {}
        for index, raw in enumerate(raw_recipes):
            path = f"$.recipes[{index}]"
            if not isinstance(raw, dict):
                self.add("invalid_recipe", path, "must be an object")
                continue
            ok = True
            recipe_id = raw.get("id")
            if not isinstance(recipe_id, str) or not recipe_id.strip():
                self.add(
                    "invalid_recipe_id",
                    _join(path, "id"),
                    "must be a non-empty string",
                )
                ok = False
            elif recipe_id in seen:
                self.add(
                    "duplicate_recipe_id",
                    _join(path, "id"),
                    f"recipe id {recipe_id!r} already used at index {seen[recipe_id]}",
                )
                ok = False
            else:
                seen[recipe_id] = index
            name = raw.get("name", recipe_id)
            if not isinstance(name, str) or not name.strip():
                self.add(
                    "invalid_recipe_name",
                    _join(path, "name"),
                    "must be a non-empty string",
                )
                ok = False
            slots = self._validate_slots(
                raw.get("required_materials"),
                _join(path, "required_materials"),
            )
            prerequisites_raw = raw.get("prerequisites", [])
            prerequisites: list[str] = []
            if not isinstance(prerequisites_raw, list):
                self.add(
                    "invalid_prerequisites",
                    _join(path, "prerequisites"),
                    "must be an array of recipe ids",
                )
                ok = False
            else:
                for prereq_index, prereq in enumerate(prerequisites_raw):
                    if not isinstance(prereq, str) or not prereq.strip():
                        self.add(
                            "invalid_prerequisite",
                            _join(_join(path, "prerequisites"), prereq_index),
                            "must be a non-empty recipe id",
                        )
                        ok = False
                    else:
                        prerequisites.append(prereq)
                if len(set(prerequisites)) != len(prerequisites):
                    self.add(
                        "duplicate_prerequisite",
                        _join(path, "prerequisites"),
                        "prerequisite recipe ids must be unique",
                    )
                    ok = False
            steps = self._validate_steps(raw.get("steps"), _join(path, "steps"))
            output = raw.get("output")
            output_spec: OutputSpec | None = None
            if not isinstance(output, dict):
                self.add(
                    "invalid_output",
                    _join(path, "output"),
                    "must be an object",
                )
                ok = False
            else:
                asset_type = output.get("asset_type")
                if not isinstance(asset_type, str) or not asset_type.strip():
                    self.add(
                        "invalid_output_asset_type",
                        _join(_join(path, "output"), "asset_type"),
                        "must be a non-empty string",
                    )
                    ok = False
                quantity = output.get("quantity", 1)
                if not _is_int(quantity) or quantity <= 0:
                    self.add(
                        "invalid_output_quantity",
                        _join(_join(path, "output"), "quantity"),
                        "must be a positive integer",
                    )
                    ok = False
                attribute_effects = self._validate_effects(
                    output.get("attribute_effects", {}),
                    _join(_join(path, "output"), "attribute_effects"),
                    context="output attribute effects",
                )
                if isinstance(asset_type, str) and asset_type.strip():
                    output_spec = OutputSpec(
                        asset_type=asset_type,
                        quantity=quantity if _is_int(quantity) and quantity > 0 else 1,
                        attribute_effects=attribute_effects,
                    )
            aggregation_raw = raw.get("aggregation", {})
            aggregation: dict[str, str] = {}
            if not isinstance(aggregation_raw, dict):
                self.add(
                    "invalid_aggregation",
                    _join(path, "aggregation"),
                    "must be an object",
                )
                ok = False
            else:
                for attr, method in aggregation_raw.items():
                    if not isinstance(attr, str) or not attr:
                        self.add(
                            "invalid_aggregation_attribute",
                            _join(_join(path, "aggregation"), attr),
                            "attribute name is empty",
                        )
                        ok = False
                    elif method not in _AGGREGATIONS:
                        self.add(
                            "invalid_aggregation",
                            _join(_join(path, "aggregation"), attr),
                            f"must be one of {', '.join(sorted(_AGGREGATIONS))}",
                        )
                        ok = False
                    else:
                        aggregation[attr] = method
            if ok and output_spec is not None and slots and steps:
                self.recipes.append(
                    Recipe(
                        id=recipe_id,
                        name=name,
                        required_materials=slots,
                        prerequisites=tuple(prerequisites),
                        steps=steps,
                        output=output_spec,
                        aggregation=aggregation,
                    )
                )

    def _validate_demands(self) -> None:
        raw_demands = self.raw.get("demands")
        if not isinstance(raw_demands, list):
            return
        seen: dict[str, int] = {}
        for index, raw in enumerate(raw_demands):
            path = f"$.demands[{index}]"
            if not isinstance(raw, dict):
                self.add("invalid_demand", path, "must be an object")
                continue
            ok = True
            demand_id = raw.get("id")
            if not isinstance(demand_id, str) or not demand_id.strip():
                self.add(
                    "invalid_demand_id",
                    _join(path, "id"),
                    "must be a non-empty string",
                )
                ok = False
            elif demand_id in seen:
                self.add(
                    "duplicate_demand_id",
                    _join(path, "id"),
                    f"demand id {demand_id!r} already used at index {seen[demand_id]}",
                )
                ok = False
            else:
                seen[demand_id] = index
            name = raw.get("name", demand_id)
            if not isinstance(name, str) or not name.strip():
                self.add(
                    "invalid_demand_name",
                    _join(path, "name"),
                    "must be a non-empty string",
                )
                ok = False
            quantity = raw.get("quantity")
            if not _is_int(quantity) or quantity <= 0:
                self.add(
                    "invalid_demand_quantity",
                    _join(path, "quantity"),
                    "must be a positive integer",
                )
                ok = False
            requirements = raw.get("requirements")
            asset_type: str | None = None
            attributes: Constraints = {}
            required_processes: list[str] = []
            if not isinstance(requirements, dict):
                self.add(
                    "invalid_requirements",
                    _join(path, "requirements"),
                    "must be an object",
                )
                ok = False
            else:
                raw_asset_type = requirements.get("asset_type")
                if not isinstance(raw_asset_type, str) or not raw_asset_type.strip():
                    self.add(
                        "invalid_requirement_asset_type",
                        _join(_join(path, "requirements"), "asset_type"),
                        "must be a non-empty string",
                    )
                    ok = False
                else:
                    asset_type = raw_asset_type
                attributes = self._validate_constraints(
                    requirements.get("attributes", {}),
                    _join(_join(path, "requirements"), "attributes"),
                    context="demand constraints",
                )
                raw_processes = requirements.get("required_processes", [])
                if not isinstance(raw_processes, list) or not all(
                    isinstance(item, str) and item.strip() for item in raw_processes
                ):
                    self.add(
                        "invalid_required_processes",
                        _join(_join(path, "requirements"), "required_processes"),
                        "must be an array of non-empty process names",
                    )
                    ok = False
                else:
                    required_processes = list(dict.fromkeys(raw_processes))
            if ok and asset_type is not None:
                self.demands.append(
                    Demand(
                        id=demand_id,
                        name=name,
                        quantity=quantity,
                        asset_type=asset_type,
                        attributes=attributes,
                        required_processes=tuple(required_processes),
                    )
                )

    def _validate_cross_references(self) -> None:
        material_ids = {material.id for material in self.materials}
        recipe_ids = {recipe.id for recipe in self.recipes}
        missing_material_reported: set[tuple[str, str]] = set()
        for recipe_index, raw in enumerate(self.raw.get("recipes", [])):
            if not isinstance(raw, dict):
                continue
            raw_slots = raw.get("required_materials", [])
            if not isinstance(raw_slots, list):
                continue
            for slot_index, slot in enumerate(raw_slots):
                if not isinstance(slot, dict):
                    continue
                material_id = slot.get("material_id")
                if isinstance(material_id, str) and material_id not in material_ids:
                    key = (material_id, f"$.recipes[{recipe_index}].required_materials[{slot_index}].material_id")
                    if key not in missing_material_reported:
                        self.add(
                            "unknown_material_reference",
                            key[1],
                            f"material id {material_id!r} does not exist",
                        )
                        missing_material_reported.add(key)

        for recipe_index, raw in enumerate(self.raw.get("recipes", [])):
            if not isinstance(raw, dict):
                continue
            raw_processes = raw.get("prerequisites", [])
            if not isinstance(raw_processes, list):
                continue
            for prereq_index, prereq in enumerate(raw_processes):
                if isinstance(prereq, str) and prereq not in recipe_ids:
                    self.add(
                        "unknown_recipe_reference",
                        f"$.recipes[{recipe_index}].prerequisites[{prereq_index}]",
                        f"prerequisite recipe {prereq!r} does not exist",
                    )

        graph: dict[str, list[str]] = {
            recipe.id: [p for p in recipe.prerequisites if p in recipe_ids]
            for recipe in self.recipes
        }
        raw_recipe_by_id = {
            raw.get("id"): raw
            for raw in self.raw.get("recipes", [])
            if isinstance(raw, dict) and isinstance(raw.get("id"), str)
        }
        state: dict[str, int] = {}
        stack: list[str] = []

        def visit(recipe_id: str) -> None:
            state[recipe_id] = 1
            stack.append(recipe_id)
            for prereq in graph.get(recipe_id, []):
                if state.get(prereq, 0) == 0:
                    visit(prereq)
                elif state.get(prereq) == 1:
                    cycle_start = stack.index(prereq)
                    cycle = stack[cycle_start:] + [prereq]
                    recipe_index = next(
                        (
                            index
                            for index, recipe in enumerate(self.recipes)
                            if recipe.id == recipe_id
                        ),
                        None,
                    )
                    raw_recipe = raw_recipe_by_id.get(recipe_id, {})
                    prereq_index = next(
                        (
                            index
                            for index, item in enumerate(
                                raw_recipe.get("prerequisites", [])
                            )
                            if item == prereq
                        ),
                        None,
                    )
                    path = f"$.recipes[{recipe_index}]"
                    if prereq_index is not None:
                        path += f".prerequisites[{prereq_index}]"
                    self.add(
                        "cyclic_prerequisite",
                        path,
                        "recipe prerequisite cycle: " + " -> ".join(cycle),
                    )
            stack.pop()
            state[recipe_id] = 2

        for recipe in self.recipes:
            if state.get(recipe.id, 0) == 0:
                visit(recipe.id)

        for recipe_index, recipe in enumerate(self.recipes):
            for slot_index, slot in enumerate(recipe.required_materials):
                if slot.material_id is None:
                    continue
                material = next(
                    (item for item in self.materials if item.id == slot.material_id),
                    None,
                )
                if material is not None and slot.types and material.type not in slot.types:
                    self.add(
                        "slot_material_type_mismatch",
                        f"$.recipes[{recipe_index}].required_materials[{slot_index}].types",
                        f"fixed material {material.id!r} has type {material.type!r}",
                    )


def parse_project(data: Any) -> Project:
    """Validate a complete project object and return immutable domain models."""
    if not isinstance(data, dict):
        raise ProjectValidationError(
            [
                ValidationIssue(
                    "invalid_project",
                    "$",
                    "project document must be a JSON object",
                )
            ]
        )
    return _Validator(data).validate()


def load_project_data(data: Any) -> Project:
    return parse_project(data)


def load_project_file(path: str | Path) -> Project:
    file_path = Path(path)
    try:
        with file_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise ProjectLoadError(str(exc), "$") from exc
    except json.JSONDecodeError as exc:
        raise ProjectLoadError(
            f"{exc.msg} at line {exc.lineno}, column {exc.colno}",
            f"$ (line {exc.lineno}, column {exc.colno})",
        ) from exc
    return parse_project(data)
