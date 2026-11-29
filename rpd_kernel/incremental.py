"""Dependency-closure based incremental revision evaluation."""

from __future__ import annotations

from typing import Any

from .evaluator import (
    FAILURE_LABELS_ZH,
    aggregate_evaluations,
    evaluate_step,
    measure_teeth,
)
from .kernel import DesignKernel
from .model import Project
from .util import canonical_json, deep_copy, sha256_json

COMPARISON_FIELDS = (
    "retention_force_mn",
    "interference_um",
    "undercut_depth_um",
    "status",
    "primary_label",
    "failure_codes",
)


def dependency_closure(project: Project, target_ids: set[str]) -> dict[str, list[str]]:
    """Return the tooth/component closure for one or more changed targets."""
    adjacency: dict[str, set[str]] = {
        object_id: set() for object_id in project.objects
    }
    for edge in project.edges:
        adjacency[edge["from"]].add(edge["to"])
        adjacency[edge["to"]].add(edge["from"])
    for component_id, component in project.components.items():
        tooth_id = component["tooth_id"]
        adjacency[component_id].add(tooth_id)
        adjacency[tooth_id].add(component_id)

    visited: set[str] = set()
    stack = [target for target in sorted(target_ids) if target in adjacency]
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        for neighbour in sorted(adjacency[current], reverse=True):
            if neighbour not in visited:
                stack.append(neighbour)
    return {
        "teeth": sorted(visited & set(project.teeth)),
        "components": sorted(visited & set(project.components)),
        "all_nodes": sorted(visited),
    }


class IncrementalRunner:
    def __init__(self, project: Project | dict[str, Any]):
        self.project = project if isinstance(project, Project) else Project.from_dict(project)
        self.baseline_kernel = DesignKernel(self.project)
        self.baseline_snapshots = self.baseline_kernel.replay()

    def run_revision(self, revision_id: str) -> dict[str, Any]:
        revision = next(
            (item for item in self.project.revisions if item["id"] == revision_id),
            None,
        )
        if revision is None:
            from .errors import BusinessError

            raise BusinessError(
                "E_UNKNOWN_REVISION",
                "$.revisions",
                f"修订 {revision_id!r} 不存在",
                {"revision_id": revision_id},
            )

        at_step = revision["at_step"]
        index = at_step - 1
        old_operation = self.project.operations[index]
        new_operation = revision["operation"]
        closure = dependency_closure(
            self.project,
            {old_operation["target"], new_operation["target"]},
        )
        affected_components = set(closure["components"])
        affected_teeth = set(closure["teeth"])

        revised_operations = deep_copy(self.project.operations)
        revised_operations[index] = deep_copy(new_operation)
        revised_operations[index]["path"] = f"$.operations[{index}]"
        full_kernel = DesignKernel(self.project)
        full_snapshots = full_kernel.replay(revised_operations)

        prefix_state = (
            deep_copy(self.baseline_snapshots[index - 1]["state"])
            if index > 0
            else self.project.initial_state()
        )
        incremental_kernel = DesignKernel(self.project)
        incremental_kernel.restore_state(prefix_state, step=index)
        incremental_steps: list[dict[str, Any]] = []
        component_recompute_counts: dict[str, int] = {
            component_id: 0 for component_id in self.project.component_ids()
        }

        for absolute_index in range(index, len(revised_operations)):
            operation = deep_copy(revised_operations[absolute_index])
            operation["path"] = f"$.operations[{absolute_index}]"
            before = deep_copy(incremental_kernel.state)
            operation_status, operation_failure = incremental_kernel.advance_operation(
                operation
            )
            measurements = measure_teeth(
                self.project,
                incremental_kernel.state,
                affected_teeth,
            )
            partial = evaluate_step(
                self.project,
                incremental_kernel.state,
                only_component_ids=affected_components,
                measurement_map=measurements,
            )
            for component_id in affected_components:
                component_recompute_counts[component_id] += 1

            baseline_step = self.baseline_snapshots[absolute_index]
            baseline_components = {
                item["component_id"]: item for item in baseline_step["components"]
            }
            merged_components: list[dict[str, Any]] = []
            partial_components = {
                item["component_id"]: item for item in partial["components"]
            }
            for component_id in self.project.component_ids():
                if component_id in affected_components:
                    merged_components.append(partial_components[component_id])
                    continue
                baseline_state = baseline_step["state"]["components"][component_id]
                current_state = incremental_kernel.state["components"][component_id]
                if canonical_json(baseline_state) != canonical_json(current_state):
                    from .errors import BusinessError

                    raise BusinessError(
                        "E_INCREMENTAL_CLOSURE_MISSING",
                        f"$.components.{component_id}",
                        "未受影响部件状态与基线不一致，依赖闭包不完整",
                        {"component_id": component_id, "step": absolute_index + 1},
                    )
                merged_components.append(deep_copy(baseline_components[component_id]))

            aggregate = aggregate_evaluations(self.project, merged_components)
            if operation_status == "REJECTED":
                status = "OPERATION_REJECTED"
                primary_label = "OPERATION_REJECTED"
                primary_label_zh = FAILURE_LABELS_ZH["OPERATION_REJECTED"]
                failure_codes = [operation_failure["code"], *aggregate["failure_codes"]]
            else:
                status = aggregate["status"]
                primary_label = aggregate["primary_label"]
                primary_label_zh = aggregate["primary_label_zh"]
                failure_codes = aggregate["failure_codes"]

            tooth_map = {item["tooth_id"]: item for item in baseline_step["teeth"]}
            for tooth_id, measurement in measurements.items():
                tooth_map[tooth_id] = measurement.to_dict()
            incremental_step: dict[str, Any] = {
                "step": absolute_index + 1,
                "operation": _public_operation(operation),
                "operation_status": operation_status,
                "operation_failure": operation_failure,
                "state_unchanged": canonical_json(before)
                == canonical_json(incremental_kernel.state),
                "state_hash": incremental_kernel.state_hash(),
                "state": deep_copy(incremental_kernel.state),
                "design_status": aggregate["status"],
                "design_failure_codes": aggregate["failure_codes"],
                "design_primary_label": aggregate["primary_label"],
                "design_primary_label_zh": aggregate["primary_label_zh"],
                "status": status,
                "primary_label": primary_label,
                "primary_label_zh": primary_label_zh,
                "failure_codes": failure_codes,
                "deviation": aggregate["deviation"],
                "teeth": [tooth_map[tooth_id] for tooth_id in self.project.tooth_ids()],
                "components": merged_components,
                "evaluated_component_ids": sorted(affected_components),
                "recomputed_component_ids": sorted(affected_components),
                "feasible_adjustments": {
                    "required": aggregate["status"] == "FAIL",
                    "single_parameter_intervals": [],
                    "joint_plan": None,
                    "blocked": [],
                    "target_intervals": {},
                    "message": "增量视图不重复计算修复区间；以全量结果的修复区间为准",
                },
            }
            incremental_step["snapshot_hash"] = sha256_json(incremental_step)
            full_step = full_snapshots[absolute_index]
            comparison = compare_steps(incremental_step, full_step)
            incremental_steps.append(
                {
                    "step": absolute_index + 1,
                    "incremental": incremental_step,
                    "full": full_step,
                    "comparison": comparison,
                }
            )

        consistent = all(
            item["comparison"]["metrics_consistent"]
            for item in incremental_steps
        )
        return {
            "revision_id": revision_id,
            "description": revision.get("description", ""),
            "at_step": at_step,
            "affected_components": sorted(affected_components),
            "affected_teeth": sorted(affected_teeth),
            "reused_prefix_steps": at_step - 1,
            "recomputed_component_ids": sorted(affected_components),
            "component_recompute_counts": component_recompute_counts,
            "steps": incremental_steps,
            "consistent": consistent,
            "consistency_report": {
                "fields_compared": list(COMPARISON_FIELDS),
                "step_count": len(incremental_steps),
                "difference_count": sum(
                    len(item["comparison"]["differences"])
                    for item in incremental_steps
                ),
                "message": (
                    "增量结果与全量重算逐部件一致"
                    if consistent
                    else "增量结果与全量重算存在差异"
                ),
            },
        }


def compare_steps(
    incremental: dict[str, Any],
    full: dict[str, Any],
) -> dict[str, Any]:
    incremental_components = {
        item["component_id"]: item for item in incremental["components"]
    }
    full_components = {
        item["component_id"]: item for item in full["components"]
    }
    component_comparisons: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    for component_id in sorted(set(incremental_components) | set(full_components)):
        left = incremental_components.get(component_id, {})
        right = full_components.get(component_id, {})
        field_values: dict[str, Any] = {}
        component_differences: list[dict[str, Any]] = []
        for field_name in COMPARISON_FIELDS:
            left_value = left.get(field_name)
            right_value = right.get(field_name)
            field_values[field_name] = {
                "incremental": left_value,
                "full": right_value,
            }
            if left_value != right_value:
                difference = {
                    "path": f"components.{component_id}.{field_name}",
                    "incremental": left_value,
                    "full": right_value,
                }
                component_differences.append(difference)
                differences.append(difference)
        component_comparisons.append(
            {
                "component_id": component_id,
                "consistent": not component_differences,
                "fields": field_values,
                "differences": component_differences,
            }
        )
    step_fields = {
        "status": {
            "incremental": incremental.get("status"),
            "full": full.get("status"),
        },
        "state_hash": {
            "incremental": incremental.get("state_hash"),
            "full": full.get("state_hash"),
        },
    }
    for field_name, values in step_fields.items():
        if values["incremental"] != values["full"]:
            differences.append(
                {
                    "path": field_name,
                    "incremental": values["incremental"],
                    "full": values["full"],
                }
            )
    return {
        "metrics_consistent": not differences,
        "component_consistent": all(
            item["consistent"] for item in component_comparisons
        ),
        "step_fields": step_fields,
        "components": component_comparisons,
        "differences": differences,
    }


def _public_operation(operation: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": operation["id"],
        "kind": operation["kind"],
        "target": operation["target"],
        "params": deep_copy(operation["params"]),
    }
