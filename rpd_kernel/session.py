"""Interactive operation session with audited undo/replay."""

from __future__ import annotations

from typing import Any

from .evaluator import evaluate_step, measure_teeth
from .incremental import COMPARISON_FIELDS, compare_steps, dependency_closure
from .kernel import DesignKernel
from .model import Project
from .util import deep_copy, first_difference


class DesignSession:
    def __init__(self, project: Project | dict[str, Any]):
        self.project = project if isinstance(project, Project) else Project.from_dict(project)
        self.kernel = DesignKernel(self.project)
        self.operations: list[dict[str, Any]] = []

    def apply(self, operation: dict[str, Any]) -> dict[str, Any]:
        snapshot = self.kernel.apply_operation(deep_copy(operation))
        self.operations.append(deep_copy(operation))
        return snapshot

    def run_sequence(
        self,
        operations: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        selected = operations if operations is not None else self.project.operations
        self.kernel.reset()
        self.operations = []
        for index, operation in enumerate(selected):
            item = deep_copy(operation)
            item.setdefault("path", f"$.operations[{index}]")
            self.apply(item)
        return self.kernel.snapshots

    def undo(self) -> dict[str, Any]:
        if not self.kernel.history:
            return {
                "status": "NOTHING_TO_UNDO",
                "consistent": True,
                "mutated": False,
                "inconsistent_fields": [],
                "message": "没有可撤销的操作",
            }

        history_audit = self._audit_history()
        top = self.kernel.history[-1]
        current_differences = first_difference(self.kernel.state, top["after_state"], "$.state")
        if history_audit or current_differences:
            differences = history_audit + current_differences
            return {
                "status": "INCONSISTENT_BEFORE_UNDO",
                "consistent": False,
                "mutated": False,
                "inconsistent_fields": differences,
                "message": "撤销点之前的状态与快照不一致，已拒绝覆盖",
            }

        undone_operation = deep_copy(top["operation"])
        self.kernel.history.pop()
        self.kernel.snapshots.pop()
        self.kernel.restore_state(top["before_state"], step=self.kernel.step - 1)
        self.operations.pop()

        replay_kernel = DesignKernel(self.project)
        replay_kernel.replay(self.operations)
        replay_differences: list[dict[str, Any]] = []
        if len(self.kernel.snapshots) != len(replay_kernel.snapshots):
            replay_differences.append(
                {
                    "path": "$.snapshots.length",
                    "left": len(self.kernel.snapshots),
                    "right": len(replay_kernel.snapshots),
                }
            )
        for index, (actual, expected) in enumerate(
            zip(self.kernel.snapshots, replay_kernel.snapshots),
            start=1,
        ):
            differences = first_difference(actual, expected, f"$.snapshots[{index}]")
            replay_differences.extend(differences)
        current_full = replay_kernel.evaluate_current()
        current_incremental = self.kernel.evaluate_current()
        current_differences = first_difference(
            current_incremental,
            current_full,
            "$.current_evaluation",
        )
        replay_differences.extend(current_differences)

        incremental_recheck = self._post_undo_incremental_check(
            undone_operation,
            replay_kernel,
        )
        consistent = not replay_differences and incremental_recheck["consistent"]
        return {
            "status": "UNDONE" if consistent else "REPLAY_INCONSISTENT",
            "consistent": consistent,
            "mutated": True,
            "undone_operation": undone_operation,
            "restored_step": self.kernel.step,
            "restored_state_hash": self.kernel.state_hash(),
            "inconsistent_fields": replay_differences,
            "replay_comparison": {
                "snapshot_count": len(replay_kernel.snapshots),
                "field_difference_count": len(replay_differences),
                "consistent": not replay_differences,
            },
            "incremental_recheck": incremental_recheck,
            "message": (
                "已恢复上一快照，增量复核与全量回放逐字段一致"
                if consistent
                else "已恢复状态，但复核发现字段差异"
            ),
        }

    def _audit_history(self) -> list[dict[str, Any]]:
        differences: list[dict[str, Any]] = []
        for index, (history_entry, snapshot) in enumerate(
            zip(self.kernel.history, self.kernel.snapshots),
            start=1,
        ):
            differences.extend(
                first_difference(
                    snapshot,
                    history_entry["snapshot"],
                    f"$.history[{index}]",
                )
            )
        return differences

    def _post_undo_incremental_check(
        self,
        undone_operation: dict[str, Any],
        replay_kernel: DesignKernel,
    ) -> dict[str, Any]:
        if not replay_kernel.snapshots:
            return {
                "affected_components": [],
                "affected_teeth": [],
                "recomputed_component_ids": [],
                "consistent": True,
                "differences": [],
            }
        closure = dependency_closure(
            self.project,
            {undone_operation["target"]},
        )
        affected_components = set(closure["components"])
        affected_teeth = set(closure["teeth"])
        measurements = measure_teeth(
            self.project,
            self.kernel.state,
            affected_teeth,
        )
        partial = evaluate_step(
            self.project,
            self.kernel.state,
            only_component_ids=affected_components,
            measurement_map=measurements,
        )
        partial_by_id = {
            item["component_id"]: item for item in partial["components"]
        }
        full_last = replay_kernel.snapshots[-1]
        merged = deep_copy(full_last)
        merged_components = []
        for item in full_last["components"]:
            component_id = item["component_id"]
            if component_id in partial_by_id:
                merged_components.append(partial_by_id[component_id])
            else:
                merged_components.append(item)
        merged["components"] = merged_components
        comparison = compare_steps(merged, full_last)
        return {
            "affected_components": sorted(affected_components),
            "affected_teeth": sorted(affected_teeth),
            "recomputed_component_ids": sorted(affected_components),
            "consistent": comparison["metrics_consistent"],
            "differences": comparison["differences"],
            "fields_compared": list(COMPARISON_FIELDS),
        }
