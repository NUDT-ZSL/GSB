"""Component metrics, rule adjudication, failure attribution and remediation."""

from __future__ import annotations

import math
from typing import Any

from .geometry import (
    ToothMeasurement,
    engaged_undercut_um,
    measure_tooth,
    radius_at,
    retention_force_mn,
)
from .model import Project, select_rule
from .util import deep_copy, rounded

FAILURE_ORDER = (
    "UNDERCUT_LOW",
    "RETENTION_LOW",
    "RETENTION_HIGH",
    "INTERFERENCE_EXCEEDED",
)

FAILURE_LABELS_ZH = {
    "PASS": "通过",
    "UNDERCUT_LOW": "倒凹不足",
    "RETENTION_LOW": "固位力低于下限",
    "RETENTION_HIGH": "固位力超上限",
    "INTERFERENCE_EXCEEDED": "干涉超出",
    "MULTIPLE_FAILURES": "多项同时失败",
    "NOT_APPLICABLE": "不适用",
    "OPERATION_REJECTED": "操作被拒绝",
}


def measure_all(
    project: Project,
    state: dict[str, Any],
) -> dict[str, ToothMeasurement]:
    from .geometry import measure_tooth

    return {
        tooth_id: measure_tooth(
            project.teeth[tooth_id],
            state["teeth"][tooth_id],
            project.insertion_direction,
        )
        for tooth_id in project.tooth_ids()
    }


def measure_teeth(
    project: Project,
    state: dict[str, Any],
    tooth_ids: set[str],
) -> dict[str, ToothMeasurement]:
    from .geometry import measure_tooth

    return {
        tooth_id: measure_tooth(
            project.teeth[tooth_id],
            state["teeth"][tooth_id],
            project.insertion_direction,
        )
        for tooth_id in sorted(tooth_ids)
    }


def _ordered_failures(failures: list[str]) -> list[str]:
    return sorted(set(failures), key=lambda item: FAILURE_ORDER.index(item))


def _classify(failures: list[str]) -> tuple[str, str]:
    ordered = _ordered_failures(failures)
    if not ordered:
        return "PASS", "通过"
    if len(ordered) == 1:
        return ordered[0], FAILURE_LABELS_ZH[ordered[0]]
    return "MULTIPLE_FAILURES", FAILURE_LABELS_ZH["MULTIPLE_FAILURES"]


def _rule_basis(project: Project, component_id: str) -> dict[str, Any]:
    selected, matching_ids = select_rule(project, component_id)
    matching = [project.rules_by_id[rule_id] for rule_id in matching_ids]
    return {
        "selected_rule_id": selected["id"],
        "selected_priority": selected["priority"],
        "matching_rule_ids": matching_ids,
        "conflict_resolved_by": "priority" if len(matching_ids) > 1 else "single_match",
        "matching_rules": [
            {"id": rule["id"], "priority": rule["priority"]}
            for rule in matching
        ],
        "retention_min_mn": selected["retention_min_mn"],
        "retention_max_mn": selected["retention_max_mn"],
        "min_undercut_um": selected["min_undercut_um"],
        "max_interference_um": selected["max_interference_um"],
        "retention_coefficient": selected["retention_coefficient"],
    }


def evaluate_component(
    project: Project,
    state: dict[str, Any],
    measurement_map: dict[str, ToothMeasurement],
    component_id: str,
    *,
    override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    component = project.components[component_id]
    component_state = deep_copy(state["components"][component_id])
    if override:
        component_state.update(deep_copy(override))
    tooth = project.teeth[component["tooth_id"]]
    measurement = measurement_map[component["tooth_id"]]
    kind = component["kind"]

    result: dict[str, Any] = {
        "component_id": component_id,
        "kind": kind,
        "tooth_id": component["tooth_id"],
        "aspect": component["aspect"],
        "state": component_state,
        "retention_force_mn": None,
        "undercut_depth_um": None,
        "axial_convergence_deg": None,
        "interference_um": None,
        "fit_gap_shortfall_um": None,
        "geometric_overlap_um": None,
        "failure_codes": [],
        "primary_label": "NOT_APPLICABLE",
        "primary_label_zh": FAILURE_LABELS_ZH["NOT_APPLICABLE"],
    }

    if kind == "artificial_tooth":
        result["status"] = "NOT_APPLICABLE"
        result["rule"] = None
        result["deviation"] = _empty_deviation()
        return result

    rule_basis = _rule_basis(project, component_id)
    selected_rule = project.rules_by_id[rule_basis["selected_rule_id"]]
    result["rule"] = rule_basis
    failures: list[str] = []

    if kind == "clasp":
        tip_height = int(component_state["tip_height_um"])
        arm_length = int(component_state["arm_length_um"])
        undercut = engaged_undercut_um(measurement, component["aspect"], tip_height)
        convergence = measurement.axial_convergence_deg
        force = retention_force_mn(
            arm_length,
            undercut,
            convergence,
            selected_rule["retention_coefficient"],
        )
        result.update(
            {
                "retention_force_mn": force,
                "undercut_depth_um": undercut,
                "axial_convergence_deg": convergence,
                "tooth_undercut_depth_um": measurement.undercut_depth_um,
                "tooth_axial_convergence_deg": measurement.axial_convergence_deg,
                "engagement_height_um": tip_height,
            }
        )
        minimum_undercut = selected_rule["min_undercut_um"]
        retention_min = selected_rule["retention_min_mn"]
        retention_max = selected_rule["retention_max_mn"]
        if undercut < minimum_undercut:
            failures.append("UNDERCUT_LOW")
        elif force < retention_min:
            failures.append("RETENTION_LOW")
        if force > retention_max:
            failures.append("RETENTION_HIGH")

        result["deviation"] = {
            "undercut_shortfall_um": max(0, minimum_undercut - undercut),
            "interference_excess_um": 0,
            "retention_above_max_mn": max(0, force - retention_max),
            "retention_below_min_mn": max(0, retention_min - force),
        }

    else:  # base
        fit_gap = int(component_state["fit_gap_um"])
        offset = [int(item) for item in component_state["offset_um"]]
        offset_radius = math.hypot(offset[0], offset[1])
        tooth_radius = radius_at(
            measurement,
            component["aspect"],
            float(component["geometry"]["seat_height_um"]),
        )
        available_radius = component["geometry"]["inner_radius_um"] - offset_radius
        overlap = max(0.0, tooth_radius - available_radius)
        gap_shortfall = max(
            0,
            component["geometry"]["required_gap_um"] - fit_gap,
        )
        interference = int(round(gap_shortfall + overlap))
        result.update(
            {
                "interference_um": interference,
                "fit_gap_um": fit_gap,
                "required_gap_um": component["geometry"]["required_gap_um"],
                "fit_gap_shortfall_um": gap_shortfall,
                "geometric_overlap_um": int(round(overlap)),
                "offset_radius_um": rounded(offset_radius, 3),
                "tooth_radius_um": rounded(tooth_radius, 3),
                "inner_radius_um": component["geometry"]["inner_radius_um"],
            }
        )
        maximum_interference = selected_rule["max_interference_um"]
        if maximum_interference is not None and interference > maximum_interference:
            failures.append("INTERFERENCE_EXCEEDED")
        result["deviation"] = {
            "undercut_shortfall_um": 0,
            "interference_excess_um": max(0, interference - (maximum_interference or 0)),
            "retention_above_max_mn": 0,
            "retention_below_min_mn": 0,
        }

    failures = _ordered_failures(failures)
    primary, primary_zh = _classify(failures)
    result["failure_codes"] = failures
    result["primary_label"] = primary
    result["primary_label_zh"] = primary_zh
    result["status"] = "PASS" if not failures else "FAIL"
    return result


def _empty_deviation() -> dict[str, int]:
    return {
        "undercut_shortfall_um": 0,
        "interference_excess_um": 0,
        "retention_above_max_mn": 0,
        "retention_below_min_mn": 0,
    }


def aggregate_evaluations(
    project: Project,
    evaluations: list[dict[str, Any]],
) -> dict[str, Any]:
    failure_events: list[str] = []
    for evaluation in evaluations:
        for failure in evaluation["failure_codes"]:
            failure_events.append(failure)
    ordered_codes = _ordered_failures(failure_events)
    if not failure_events:
        primary, primary_zh = "PASS", FAILURE_LABELS_ZH["PASS"]
    elif len(failure_events) == 1:
        primary, primary_zh = ordered_codes[0], FAILURE_LABELS_ZH[ordered_codes[0]]
    else:
        primary, primary_zh = (
            "MULTIPLE_FAILURES",
            FAILURE_LABELS_ZH["MULTIPLE_FAILURES"],
        )
    deviation = _empty_deviation()
    for evaluation in evaluations:
        for key in deviation:
            deviation[key] += int(evaluation["deviation"][key])
    return {
        "status": "PASS" if not failure_events else "FAIL",
        "failure_codes": ordered_codes,
        "failure_events": failure_events,
        "primary_label": primary,
        "primary_label_zh": primary_zh,
        "deviation": deviation,
    }


def evaluate_step(
    project: Project,
    state: dict[str, Any],
    *,
    only_component_ids: set[str] | None = None,
    component_overrides: dict[str, dict[str, Any]] | None = None,
    prep_overrides: dict[str, dict[str, Any]] | None = None,
    measurement_map: dict[str, ToothMeasurement] | None = None,
) -> dict[str, Any]:
    measurements = measurement_map or measure_all(project, state)
    if prep_overrides:
        measurements = dict(measurements)
        for tooth_id, prep_override in prep_overrides.items():
            merged_prep = deep_copy(state["teeth"][tooth_id])
            merged_prep.update(deep_copy(prep_override))
            measurements[tooth_id] = measure_tooth(
                project.teeth[tooth_id],
                merged_prep,
                project.insertion_direction,
            )
    selected_ids = (
        sorted(only_component_ids)
        if only_component_ids is not None
        else project.component_ids()
    )
    overrides = component_overrides or {}
    evaluations = [
        evaluate_component(
            project,
            state,
            measurements,
            component_id,
            override=overrides.get(component_id),
        )
        for component_id in selected_ids
    ]
    if only_component_ids is not None:
        return {
            "teeth": [],
            "components": evaluations,
            "evaluated_component_ids": selected_ids,
            "status": None,
            "failure_codes": [],
            "failure_events": [],
            "primary_label": None,
            "primary_label_zh": None,
            "deviation": _empty_deviation(),
        }
    aggregate = aggregate_evaluations(project, evaluations)
    return {
        "teeth": [
            measurements[tooth_id].to_dict()
            for tooth_id in project.tooth_ids()
        ],
        "components": evaluations,
        "evaluated_component_ids": selected_ids,
        **aggregate,
    }


def _pass_runs(
    values: list[int],
    predicate: Any,
    *,
    max_runs: int = 12,
) -> list[dict[str, int]]:
    runs: list[dict[str, int]] = []
    start: int | None = None
    previous: int | None = None
    for value in values:
        passing = bool(predicate(value))
        if passing and start is None:
            start = value
        if not passing and start is not None:
            runs.append({"min": start, "max": previous if previous is not None else start})
            start = None
        previous = value
        if len(runs) >= max_runs:
            break
    if start is not None and len(runs) < max_runs:
        runs.append({"min": start, "max": values[-1]})
    return runs


def _widest_run(runs: list[dict[str, int]]) -> dict[str, int] | None:
    if not runs:
        return None
    return max(runs, key=lambda item: (item["max"] - item["min"], -item["min"]))


def _component_candidate_levers(
    project: Project,
    component_id: str,
) -> list[dict[str, Any]]:
    component = project.components[component_id]
    levers: list[dict[str, Any]] = []
    if component["kind"] == "clasp":
        for field_name in ("arm_length_um", "tip_height_um"):
            limit = component["allowed"][field_name]
            levers.append(
                {
                    "parameter": f"{component_id}.{field_name}",
                    "operation": "place_clasp",
                    "field": field_name,
                    "unit": "um",
                    "min": limit["min"],
                    "max": limit["max"],
                    "scope": "component",
                    "component_id": component_id,
                }
            )
        tooth_id = component["tooth_id"]
        reduction_limit = project.teeth[tooth_id]["preparation_limits"][
            "axial_reduction_um"
        ]
        levers.append(
            {
                "parameter": f"{tooth_id}.axial_reduction_um",
                "operation": "prepare_tooth",
                "field": "axial_reduction_um",
                "unit": "um",
                "min": reduction_limit["min"],
                "max": reduction_limit["max"],
                "scope": "tooth",
                "tooth_id": tooth_id,
            }
        )
    elif component["kind"] == "base":
        fit_limit = component["allowed"]["fit_gap_um"]
        levers.append(
            {
                "parameter": f"{component_id}.fit_gap_um",
                "operation": "place_base",
                "field": "fit_gap_um",
                "unit": "um",
                "min": fit_limit["min"],
                "max": fit_limit["max"],
                    "scope": "component",
                    "component_id": component_id,
            }
        )
        offset_limit = component["allowed"]["offset_um"]
        for index in (0, 1):
            levers.append(
                {
                    "parameter": f"{component_id}.offset_um[{index}]",
                    "operation": "place_base",
                    "field": f"offset_um[{index}]",
                    "unit": "um",
                    "min": offset_limit["min"][index],
                    "max": offset_limit["max"][index],
                    "scope": "component",
                    "component_id": component_id,
                }
            )
    return levers


def _override_for_lever(
    current_state: dict[str, Any],
    lever: dict[str, Any],
    value: int,
) -> dict[str, Any]:
    field_name = lever["field"]
    if field_name in {"offset_um[0]", "offset_um[1]"}:
        index = int(field_name[-2])
        offset = list(current_state["offset_um"])
        offset[index] = value
        return {"offset_um": offset}
    return {field_name: value}


def _target_undercut_runs(
    component_eval: dict[str, Any],
    measurement: ToothMeasurement,
    component: dict[str, Any],
) -> list[dict[str, int]]:
    rule = component_eval["rule"]
    coefficient = rule["retention_coefficient"]
    convergence = measurement.axial_convergence_deg
    minimum = rule["min_undercut_um"]
    retention_min = rule["retention_min_mn"]
    retention_max = rule["retention_max_mn"]
    arm_length = int(component_eval["state"]["arm_length_um"])
    maximum_possible = measurement.aspects[component["aspect"]].contour_radius_um
    values = list(range(0, max(1, int(round(maximum_possible))) + 1))

    def passes(value: int) -> bool:
        force = retention_force_mn(
            arm_length,
            value,
            convergence,
            coefficient,
        )
        return value >= minimum and retention_min <= force <= retention_max

    return _pass_runs(values, passes)


def build_feasible_adjustments(
    project: Project,
    state: dict[str, Any],
    measurement_map: dict[str, ToothMeasurement],
    evaluations: list[dict[str, Any]],
) -> dict[str, Any]:
    failing = [item for item in evaluations if item["status"] == "FAIL"]
    if not failing:
        return {
            "required": False,
            "single_parameter_intervals": [],
            "joint_plan": None,
            "target_intervals": {},
            "message": "当前步骤已通过，无需调整",
        }

    component_by_id = project.components
    local_intervals: dict[str, dict[str, Any]] = {}
    lever_runs: dict[str, dict[str, list[dict[str, int]]]] = {}

    for evaluation in failing:
        component_id = evaluation["component_id"]
        component = component_by_id[component_id]
        current_state = state["components"][component_id]
        lever_runs[component_id] = {}
        for lever in _component_candidate_levers(project, component_id):
            values = list(range(lever["min"], lever["max"] + 1))

            def passes(value: int, lever: dict[str, Any] = lever) -> bool:
                candidate_measurements = measurement_map
                override = None
                if lever["scope"] == "tooth":
                    merged_prep = deep_copy(state["teeth"][lever["tooth_id"]])
                    merged_prep[lever["field"]] = value
                    candidate_measurements = dict(measurement_map)
                    candidate_measurements[lever["tooth_id"]] = measure_tooth(
                        project.teeth[lever["tooth_id"]],
                        merged_prep,
                        project.insertion_direction,
                    )
                else:
                    override = _override_for_lever(current_state, lever, value)
                candidate = evaluate_component(
                    project,
                    state,
                    candidate_measurements,
                    component_id,
                    override=override,
                )
                return candidate["status"] == "PASS"

            runs = _pass_runs(values, passes)
            lever_runs[component_id][lever["parameter"]] = runs
            local_intervals[lever["parameter"]] = {
                "component_id": component_id,
                "operation": lever["operation"],
                "scope": lever["scope"],
                "tooth_id": lever.get("tooth_id"),
                "unit": lever["unit"],
                "bounds": [lever["min"], lever["max"]],
                "intervals": runs,
                "passes_component": bool(runs),
                "passes_whole_step": False,
            }

    if len(failing) == 1:
        component_id = failing[0]["component_id"]
        for parameter, info in local_intervals.items():
            if info["component_id"] == component_id and info["intervals"]:
                info["passes_whole_step"] = True

    target_intervals: dict[str, Any] = {}
    for evaluation in failing:
        component_id = evaluation["component_id"]
        component = component_by_id[component_id]
        measurement = measurement_map[component["tooth_id"]]
        if component["kind"] == "clasp":
            target_intervals[component_id] = {
                "undercut_depth_um": _target_undercut_runs(
                    evaluation,
                    measurement,
                    component,
                ),
                "retention_force_mn": [
                    evaluation["rule"]["retention_min_mn"],
                    evaluation["rule"]["retention_max_mn"],
                ],
            }
        else:
            target_intervals[component_id] = {
                "interference_um_max": evaluation["rule"]["max_interference_um"],
                "fit_gap_um": local_intervals[
                    f"{component_id}.fit_gap_um"
                ]["intervals"],
            }

    chosen: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for evaluation in failing:
        component_id = evaluation["component_id"]
        failures = evaluation["failure_codes"]
        ordering = list(lever_runs[component_id])
        if "RETENTION_HIGH" in failures:
            ordering.sort(key=lambda name: 0 if name.endswith("arm_length_um") else 1)
        elif any(code in failures for code in ("UNDERCUT_LOW", "RETENTION_LOW")):
            ordering.sort(key=lambda name: 0 if name.endswith("tip_height_um") else 1)
        selected_parameter: str | None = None
        selected_run: dict[str, int] | None = None
        for parameter in ordering:
            run = _widest_run(lever_runs[component_id][parameter])
            if run:
                selected_parameter = parameter
                selected_run = run
                break
        if selected_parameter is None or selected_run is None:
            blocked.append(
                {
                    "component_id": component_id,
                    "failure_codes": failures,
                    "message": "该部件的单个可调整参数无法消除全部失败条件",
                }
            )
        else:
            chosen.append(
                {
                    "component_id": component_id,
                    "parameter": selected_parameter,
                    "field": selected_parameter.split(".", 1)[1],
                    "operation": local_intervals[selected_parameter]["operation"],
                    "scope": local_intervals[selected_parameter]["scope"],
                    "tooth_id": local_intervals[selected_parameter]["tooth_id"],
                    "unit": local_intervals[selected_parameter]["unit"],
                    "interval": [selected_run["min"], selected_run["max"]],
                    "resolves_failure_codes": failures,
                }
            )

    joint_plan = None
    if not blocked:
        candidate_values = []
        for adjustment in chosen:
            low, high = adjustment["interval"]
            candidate_values.append(sorted({low, (low + high) // 2, high}))
        verified_samples: list[dict[str, Any]] = []
        for combination in _cartesian(candidate_values):
            overrides: dict[str, dict[str, Any]] = {}
            prep_overrides: dict[str, dict[str, Any]] = {}
            values: dict[str, int] = {}
            for adjustment, value in zip(chosen, combination):
                field_name = adjustment["field"]
                if adjustment["scope"] == "tooth":
                    prep_overrides[adjustment["tooth_id"]] = {
                        field_name: value
                    }
                else:
                    component_id = adjustment["component_id"]
                    current_state = state["components"][component_id]
                    if field_name in {"offset_um[0]", "offset_um[1]"}:
                        index = int(field_name[-2])
                        offset = list(current_state["offset_um"])
                        offset[index] = value
                        overrides[component_id] = {"offset_um": offset}
                    else:
                        overrides[component_id] = {field_name: value}
                values[adjustment["parameter"]] = value
            verification = evaluate_step(
                project,
                state,
                component_overrides=overrides,
                prep_overrides=prep_overrides,
                measurement_map=measurement_map,
            )
            verified_samples.append(
                {
                    "values": values,
                    "status": verification["status"],
                    "primary_label": verification["primary_label"],
                }
            )
        joint_plan = {
            "adjustments": chosen,
            "guarantee": (
                "各区间通过逐整数重算筛选；调整量指向不同部件且相互独立，"
                "组合区间内任一整数取值均应通过"
            ),
            "verified_samples": verified_samples,
            "verification_passed": bool(verified_samples)
            and all(sample["status"] == "PASS" for sample in verified_samples),
        }
        if not joint_plan["verification_passed"]:
            joint_plan["guarantee"] = "端点/中点复核未通过，需进一步分解耦合参数"

    return {
        "required": True,
        "single_parameter_intervals": [
            info for info in local_intervals.values()
        ],
        "joint_plan": joint_plan,
        "blocked": blocked,
        "target_intervals": target_intervals,
        "message": (
            "存在可执行修复方案"
            if joint_plan and joint_plan["verification_passed"]
            else "不存在经复核的修复方案"
        ),
    }


def _cartesian(groups: list[list[int]]) -> list[list[int]]:
    result: list[list[int]] = [[]]
    for group in groups:
        result = [prefix + [value] for prefix in result for value in group]
    return result
