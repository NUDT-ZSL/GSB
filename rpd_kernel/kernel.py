"""Deterministic stepwise design kernel."""

from __future__ import annotations

from typing import Any

from .errors import BusinessError
from .evaluator import (
    FAILURE_LABELS_ZH,
    build_feasible_adjustments,
    evaluate_step,
    measure_all,
)
from .model import OPERATION_KINDS, Project
from .util import canonical_json, deep_copy, is_int, is_number, sha256_json


class DesignKernel:
    """Runs an operation sequence against one validated project.

    A rejected operation is still recorded as a step, but the design state is
    left byte-for-byte unchanged.  All output is derived from the same state
    and rule selection path used by the diagnostic view.
    """

    def __init__(self, project: Project | dict[str, Any]):
        self.project = project if isinstance(project, Project) else Project.from_dict(project)
        self.state = self.project.initial_state()
        self.step = 0
        self.history: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.state = self.project.initial_state()
        self.step = 0
        self.history = []
        self.snapshots = []

    def state_hash(self, state: dict[str, Any] | None = None) -> str:
        return sha256_json(state if state is not None else self.state)

    def restore_state(self, state: dict[str, Any], step: int | None = None) -> None:
        """Restore a validated snapshot payload; used by undo/replay tests."""
        self.state = deep_copy(state)
        if step is not None:
            self.step = step

    def apply_operation(
        self,
        operation: dict[str, Any],
        *,
        use_stored_path: bool = True,
    ) -> dict[str, Any]:
        before = deep_copy(self.state)
        operation_status, failure = self.advance_operation(
            operation,
            use_stored_path=use_stored_path,
        )
        measurements = measure_all(self.project, self.state)
        evaluation = evaluate_step(
            self.project,
            self.state,
            measurement_map=measurements,
        )
        feasible = (
            build_feasible_adjustments(
                self.project,
                self.state,
                measurements,
                evaluation["components"],
            )
            if evaluation["status"] == "FAIL"
            else {
                "required": False,
                "single_parameter_intervals": [],
                "joint_plan": None,
                "blocked": [],
                "target_intervals": {},
                "message": "当前步骤已通过，无需调整",
            }
        )

        if operation_status == "REJECTED":
            status = "OPERATION_REJECTED"
            primary_label = "OPERATION_REJECTED"
            primary_label_zh = FAILURE_LABELS_ZH["OPERATION_REJECTED"]
            failure_codes = [failure["code"], *evaluation["failure_codes"]]
        else:
            status = evaluation["status"]
            primary_label = evaluation["primary_label"]
            primary_label_zh = evaluation["primary_label_zh"]
            failure_codes = evaluation["failure_codes"]

        snapshot: dict[str, Any] = {
            "step": self.step,
            "operation": _public_operation(operation),
            "operation_status": operation_status,
            "operation_failure": failure,
            "state_unchanged": canonical_json(before) == canonical_json(self.state),
            "state_hash": self.state_hash(self.state),
            "state": deep_copy(self.state),
            "design_status": evaluation["status"],
            "design_failure_codes": evaluation["failure_codes"],
            "design_primary_label": evaluation["primary_label"],
            "design_primary_label_zh": evaluation["primary_label_zh"],
            "status": status,
            "primary_label": primary_label,
            "primary_label_zh": primary_label_zh,
            "failure_codes": failure_codes,
            "deviation": evaluation["deviation"],
            "teeth": evaluation["teeth"],
            "components": evaluation["components"],
            "evaluated_component_ids": evaluation["evaluated_component_ids"],
            "feasible_adjustments": feasible,
        }
        snapshot["snapshot_hash"] = sha256_json(snapshot)
        self.history.append(
            {
                "operation": deep_copy(operation),
                "before_state": before,
                "after_state": deep_copy(self.state),
                "snapshot": deep_copy(snapshot),
            }
        )
        self.snapshots.append(snapshot)
        return snapshot

    def advance_operation(
        self,
        operation: dict[str, Any],
        *,
        use_stored_path: bool = True,
    ) -> tuple[str, dict[str, Any] | None]:
        """Validate and mutate state without running the full evaluation.

        Incremental recomputation uses this primitive so it can evaluate only
        the dependency-closed component subset.
        """
        operation_path = (
            operation.get("path", "$.operation")
            if use_stored_path
            else "$.operation"
        )
        failure = _validate_operation(self.project, self.state, operation, operation_path)
        if failure is None:
            _apply_mutation(self.project, self.state, operation)
            operation_status = "APPLIED"
        else:
            operation_status = "REJECTED"
        self.step += 1
        return operation_status, failure

    def replay(
        self,
        operations: list[dict[str, Any]] | None = None,
        *,
        operation_paths: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        self.reset()
        selected = operations if operations is not None else self.project.operations
        paths = operation_paths if operation_paths is not None else self.project.operation_paths
        for index, operation in enumerate(selected):
            op = deep_copy(operation)
            if operation_paths is None and "path" not in op:
                op["path"] = (
                    paths[index]
                    if index < len(paths)
                    else f"$.operations[{index}]"
                )
            self.apply_operation(op)
        return self.snapshots

    def evaluate_current(self) -> dict[str, Any]:
        return evaluate_step(self.project, self.state)


def _public_operation(operation: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": operation["id"],
        "kind": operation["kind"],
        "target": operation["target"],
        "params": deep_copy(operation["params"]),
    }


def _fail(
    code: str,
    path: str,
    message: str,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "path": path,
        "message": message,
        "detail": detail or {},
    }


def _expect_int(value: Any, path: str) -> tuple[int | None, dict[str, Any] | None]:
    if not is_int(value):
        return None, _fail(
            "E_OPERATION_INVALID_TYPE",
            path,
            "操作参数应为整数微米",
            {"actual_type": type(value).__name__},
        )
    return int(value), None


def _expect_number(value: Any, path: str) -> tuple[float | None, dict[str, Any] | None]:
    if not is_number(value):
        return None, _fail(
            "E_OPERATION_INVALID_TYPE",
            path,
            "操作参数应为数值",
            {"actual_type": type(value).__name__},
        )
    return float(value), None


def _check_bounds(
    value: int | float,
    limit: dict[str, Any],
    path: str,
) -> dict[str, Any] | None:
    if value < limit["min"] or value > limit["max"]:
        return _fail(
            "E_OPERATION_PARAM_OUT_OF_RANGE",
            path,
            f"操作参数 {value!r} 超出允许范围 [{limit['min']!r}, {limit['max']!r}]",
            {"value": value, "min": limit["min"], "max": limit["max"]},
        )
    return None


def _validate_operation(
    project: Project,
    state: dict[str, Any],
    operation: dict[str, Any],
    path: str,
) -> dict[str, Any] | None:
    kind = operation.get("kind")
    target = operation.get("target")
    params = operation.get("params")
    if kind not in OPERATION_KINDS:
        return _fail(
            "E_OPERATION_UNKNOWN_KIND",
            f"{path}.kind",
            f"未知操作类型 {kind!r}",
        )
    if not isinstance(params, dict) or not params:
        return _fail(
            "E_OPERATION_EMPTY_PARAMS",
            f"{path}.params",
            "操作至少需要一个参数",
        )

    if kind == "prepare_tooth":
        if target not in project.teeth:
            return _fail(
                "E_OPERATION_TARGET_KIND",
                f"{path}.target",
                "prepare_tooth 的目标必须是基牙",
                {"target": target},
            )
        allowed_fields = {"axial_reduction_um", "convergence_delta_deg"}
        unknown = sorted(set(params) - allowed_fields)
        if unknown:
            return _fail(
                "E_OPERATION_UNKNOWN_PARAM",
                f"{path}.params.{unknown[0]}",
                f"prepare_tooth 不支持的参数 {unknown[0]!r}",
            )
        limits = project.teeth[target]["preparation_limits"]
        if "axial_reduction_um" in params:
            value, error = _expect_int(
                params["axial_reduction_um"],
                f"{path}.params.axial_reduction_um",
            )
            if error:
                return error
            error = _check_bounds(value, limits["axial_reduction_um"], f"{path}.params.axial_reduction_um")
            if error:
                return error
        if "convergence_delta_deg" in params:
            value, error = _expect_number(
                params["convergence_delta_deg"],
                f"{path}.params.convergence_delta_deg",
            )
            if error:
                return error
            error = _check_bounds(
                value,
                limits["convergence_delta_deg"],
                f"{path}.params.convergence_delta_deg",
            )
            if error:
                return error
        return None

    if target not in project.components:
        return _fail(
            "E_OPERATION_TARGET_KIND",
            f"{path}.target",
            "放置操作的目标必须是已声明部件",
            {"target": target},
        )
    component = project.components[target]
    expected_kind = {
        "place_clasp": "clasp",
        "place_base": "base",
        "place_artificial_tooth": "artificial_tooth",
    }[kind]
    if component["kind"] != expected_kind:
        return _fail(
            "E_OPERATION_TARGET_KIND",
            f"{path}.target",
            f"{kind} 的目标类型应为 {expected_kind}",
            {"target": target, "actual_kind": component["kind"]},
        )

    if kind == "place_clasp":
        allowed_fields = {"arm_length_um", "tip_height_um"}
        unknown = sorted(set(params) - allowed_fields)
        if unknown:
            return _fail(
                "E_OPERATION_UNKNOWN_PARAM",
                f"{path}.params.{unknown[0]}",
                f"place_clasp 不支持的参数 {unknown[0]!r}",
            )
        for field_name in sorted(params):
            value, error = _expect_int(params[field_name], f"{path}.params.{field_name}")
            if error:
                return error
            error = _check_bounds(
                value,
                component["allowed"][field_name],
                f"{path}.params.{field_name}",
            )
            if error:
                return error
        return None

    if kind == "place_base":
        allowed_fields = {"fit_gap_um", "offset_um"}
        unknown = sorted(set(params) - allowed_fields)
        if unknown:
            return _fail(
                "E_OPERATION_UNKNOWN_PARAM",
                f"{path}.params.{unknown[0]}",
                f"place_base 不支持的参数 {unknown[0]!r}",
            )
        if "fit_gap_um" in params:
            value, error = _expect_int(params["fit_gap_um"], f"{path}.params.fit_gap_um")
            if error:
                return error
            error = _check_bounds(
                value,
                component["allowed"]["fit_gap_um"],
                f"{path}.params.fit_gap_um",
            )
            if error:
                return error
        if "offset_um" in params:
            offset = params["offset_um"]
            if not isinstance(offset, list) or len(offset) != 2:
                return _fail(
                    "E_OPERATION_INVALID_TYPE",
                    f"{path}.params.offset_um",
                    "offset_um 必须为长度 2 的整数数组",
                )
            for index, value in enumerate(offset):
                if not is_int(value):
                    return _fail(
                        "E_OPERATION_INVALID_TYPE",
                        f"{path}.params.offset_um[{index}]",
                        "offset_um 分量应为整数微米",
                    )
                error = _check_bounds(
                    value,
                    {
                        "min": component["allowed"]["offset_um"]["min"][index],
                        "max": component["allowed"]["offset_um"]["max"][index],
                    },
                    f"{path}.params.offset_um[{index}]",
                )
                if error:
                    return error
        return None

    # artificial tooth
    allowed_fields = {"position_um", "rotation_deg"}
    unknown = sorted(set(params) - allowed_fields)
    if unknown:
        return _fail(
            "E_OPERATION_UNKNOWN_PARAM",
            f"{path}.params.{unknown[0]}",
            f"place_artificial_tooth 不支持的参数 {unknown[0]!r}",
        )
    if "position_um" in params:
        position = params["position_um"]
        if not isinstance(position, list) or len(position) != 3:
            return _fail(
                "E_OPERATION_INVALID_TYPE",
                f"{path}.params.position_um",
                "position_um 必须为长度 3 的整数数组",
            )
        for index, value in enumerate(position):
            if not is_int(value):
                return _fail(
                    "E_OPERATION_INVALID_TYPE",
                    f"{path}.params.position_um[{index}]",
                    "position_um 分量应为整数微米",
                )
            error = _check_bounds(
                value,
                {
                    "min": component["allowed"]["position_um"]["min"][index],
                    "max": component["allowed"]["position_um"]["max"][index],
                },
                f"{path}.params.position_um[{index}]",
            )
            if error:
                return error
    if "rotation_deg" in params:
        value, error = _expect_number(
            params["rotation_deg"],
            f"{path}.params.rotation_deg",
        )
        if error:
            return error
        error = _check_bounds(
            value,
            component["allowed"]["rotation_deg"],
            f"{path}.params.rotation_deg",
        )
        if error:
            return error
    return None


def _apply_mutation(
    project: Project,
    state: dict[str, Any],
    operation: dict[str, Any],
) -> None:
    kind = operation["kind"]
    target = operation["target"]
    params = operation["params"]
    if kind == "prepare_tooth":
        state["teeth"][target].update(deep_copy(params))
        return
    if kind == "place_clasp":
        state["components"][target].update(deep_copy(params))
        return
    if kind == "place_base":
        state["components"][target].update(deep_copy(params))
        return
    if kind == "place_artificial_tooth":
        state["components"][target].update(deep_copy(params))
        return
    raise BusinessError(
        "E_OPERATION_UNKNOWN_KIND",
        f"{operation.get('path', '$.operation')}.kind",
        f"未知操作类型 {kind!r}",
    )
