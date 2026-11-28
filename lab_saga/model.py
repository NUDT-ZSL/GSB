from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


class WorkflowValidationError(ValueError):
    def __init__(self, issues: list[dict[str, str]]):
        self.issues = issues
        message = "; ".join(f"{item['code']}: {item['message']}" for item in issues)
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "loaded": False,
            "error_count": len(self.issues),
            "errors": self.issues,
        }


@dataclass(frozen=True)
class ResourceEffect:
    resource_type: str
    resource_id: str
    quantity: int | str

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "quantity": self.quantity,
        }


@dataclass(frozen=True)
class CompensationSpec:
    action: str
    service: str
    timeout_seconds: int | float
    releases: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "service": self.service,
            "timeout_seconds": self.timeout_seconds,
            "timeout_ms": int(float(self.timeout_seconds) * 1000),
            "releases": list(self.releases),
        }


@dataclass(frozen=True)
class StepModel:
    order: int
    step_id: str
    name: str
    service: str
    depends_on: tuple[str, ...]
    inputs: tuple[dict[str, Any], ...]
    outputs: tuple[str, ...]
    timeout_seconds: int | float
    compensation: CompensationSpec
    resource_effects: tuple[ResourceEffect, ...]

    @property
    def timeout_ms(self) -> int:
        return int(float(self.timeout_seconds) * 1000)

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "step_id": self.step_id,
            "name": self.name,
            "service": self.service,
            "depends_on": list(self.depends_on),
            "inputs": list(self.inputs),
            "outputs": list(self.outputs),
            "timeout_seconds": self.timeout_seconds,
            "timeout_ms": self.timeout_ms,
            "compensation": self.compensation.to_dict(),
            "resource_effects": [item.to_dict() for item in self.resource_effects],
        }


@dataclass(frozen=True)
class WorkflowModel:
    workflow_id: str
    name: str
    version: int
    steps: tuple[StepModel, ...]

    def step_map(self) -> dict[str, StepModel]:
        return {step.step_id: step for step in self.steps}

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "name": self.name,
            "version": self.version,
            "step_count": len(self.steps),
            "steps": [step.to_dict() for step in self.steps],
        }


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(target)
    try:
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        pass


def _as_string_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value)


def _as_inputs(value: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    normalized: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, str):
            normalized.append({"name": item, "from": f"request.{item}"})
        elif isinstance(item, dict):
            normalized.append(dict(item))
    return tuple(normalized)


def _normalize_resource_effects(value: Any) -> tuple[ResourceEffect, ...]:
    if not isinstance(value, list):
        return ()
    effects: list[ResourceEffect] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        effects.append(
            ResourceEffect(
                resource_type=str(item.get("resource_type", "")),
                resource_id=str(item.get("resource_id", "")),
                quantity=item.get("quantity", 1),
            )
        )
    return tuple(effects)


def normalize_workflow(raw: dict[str, Any]) -> WorkflowModel:
    steps: list[StepModel] = []
    raw_steps = raw.get("steps")
    if not isinstance(raw_steps, list):
        raw_steps = []
    for index, item in enumerate(raw_steps):
        if not isinstance(item, dict):
            continue
        raw_compensation = item.get("compensation")
        if not isinstance(raw_compensation, dict):
            raw_compensation = {}
        compensation = CompensationSpec(
            action=str(raw_compensation.get("action", "")),
            service=str(raw_compensation.get("service", item.get("service", ""))),
            timeout_seconds=raw_compensation.get("timeout_seconds", 0),
            releases=_as_string_tuple(raw_compensation.get("releases")),
        )
        steps.append(
            StepModel(
                order=item.get("order", index) if isinstance(item.get("order", index), int) else index,
                step_id=str(item.get("step_id", "")),
                name=str(item.get("name", item.get("step_id", ""))),
                service=str(item.get("service", "")),
                depends_on=_as_string_tuple(item.get("depends_on")),
                inputs=_as_inputs(item.get("inputs")),
                outputs=_as_string_tuple(item.get("outputs")),
                timeout_seconds=item.get("timeout_seconds", 0),
                compensation=compensation,
                resource_effects=_normalize_resource_effects(item.get("resource_effects")),
            )
        )
    steps.sort(key=lambda step: (step.order, step.step_id))
    return WorkflowModel(
        workflow_id=str(raw.get("workflow_id", "")),
        name=str(raw.get("name", "")),
        version=int(raw.get("version", 1)),
        steps=tuple(steps),
    )


def _cycle_path(adjacency: dict[str, list[str]]) -> list[str]:
    colors: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        colors[node] = 1
        stack.append(node)
        for neighbor in adjacency.get(node, []):
            if colors.get(neighbor, 0) == 0:
                found = visit(neighbor)
                if found:
                    return found
            elif colors.get(neighbor) == 1:
                index = stack.index(neighbor)
                return stack[index:] + [neighbor]
        stack.pop()
        colors[node] = 2
        return None

    for node in adjacency:
        if colors.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return []


def validate_workflow(raw: Any) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []

    def add(code: str, message: str, path: str = "$.steps") -> None:
        issues.append({"code": code, "message": message, "path": path})

    if not isinstance(raw, dict):
        add("WF_INVALID_DOCUMENT", "流程定义必须是 JSON 对象", "$")
        return issues
    if not str(raw.get("workflow_id", "")).strip():
        add("WF_MISSING_WORKFLOW_ID", "缺少 workflow_id", "$.workflow_id")
    version = raw.get("version", 1)
    if not isinstance(version, int) or version < 1:
        add("WF_INVALID_VERSION", "version 必须是正整数", "$.version")
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        add("WF_NO_STEPS", "流程至少需要一个步骤")
        return issues

    seen_ids: set[str] = set()
    seen_orders: dict[int, str] = {}
    step_ids: list[str] = []
    dependencies: dict[str, list[str]] = {}
    for index, item in enumerate(steps):
        path = f"$.steps[{index}]"
        if not isinstance(item, dict):
            add("WF_INVALID_STEP", "步骤必须是 JSON 对象", path)
            continue
        step_id = str(item.get("step_id", "")).strip()
        if not step_id:
            add("WF_STEP_ID_MISSING", "步骤缺少 step_id", f"{path}.step_id")
            continue
        step_ids.append(step_id)
        if step_id in seen_ids:
            add("WF_DUPLICATE_STEP_ID", f"步骤 ID 重复: {step_id}", f"{path}.step_id")
        seen_ids.add(step_id)
        order = item.get("order")
        if not isinstance(order, int):
            add("WF_INVALID_ORDER", f"步骤 {step_id} 的 order 必须是整数", f"{path}.order")
        elif order in seen_orders:
            add(
                "WF_DUPLICATE_ORDER",
                f"步骤 {step_id} 与 {seen_orders[order]} 使用相同 order={order}",
                f"{path}.order",
            )
        else:
            seen_orders[order] = step_id
        timeout = item.get("timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            add(
                "WF_INVALID_TIMEOUT",
                f"步骤 {step_id} 的 timeout_seconds 必须大于 0",
                f"{path}.timeout_seconds",
            )
        raw_depends = item.get("depends_on", [])
        if not isinstance(raw_depends, list):
            add("WF_INVALID_DEPENDENCY", f"步骤 {step_id} 的 depends_on 必须是数组", path)
            raw_depends = []
        normalized_depends: list[str] = []
        for dependency in raw_depends:
            dependency = str(dependency)
            if dependency == step_id:
                add(
                    "WF_SELF_DEPENDENCY",
                    f"步骤 {step_id} 不能依赖自身",
                    f"{path}.depends_on",
                )
            if dependency in normalized_depends:
                add(
                    "WF_DUPLICATE_DEPENDENCY",
                    f"步骤 {step_id} 重复依赖 {dependency}",
                    f"{path}.depends_on",
                )
            normalized_depends.append(dependency)
        dependencies[step_id] = normalized_depends

        effects = item.get("resource_effects")
        if not isinstance(effects, list) or not effects:
            add(
                "WF_INVALID_RESOURCE_EFFECT",
                f"步骤 {step_id} 至少需要声明一个资源占用效果",
                f"{path}.resource_effects",
            )
            effects = []
        effect_types: set[str] = set()
        for effect_index, effect in enumerate(effects):
            effect_path = f"{path}.resource_effects[{effect_index}]"
            if not isinstance(effect, dict):
                add("WF_INVALID_RESOURCE_EFFECT", "资源效果必须是对象", effect_path)
                continue
            resource_type = str(effect.get("resource_type", "")).strip()
            resource_id = str(effect.get("resource_id", "")).strip()
            quantity = effect.get("quantity", 1)
            if not resource_type or not resource_id:
                add(
                    "WF_INVALID_RESOURCE_EFFECT",
                    "资源效果必须包含 resource_type 与 resource_id",
                    effect_path,
                )
            if isinstance(quantity, bool) or not isinstance(quantity, (int, str)):
                add(
                    "WF_INVALID_RESOURCE_QUANTITY",
                    "quantity 必须是整数或模板字符串",
                    f"{effect_path}.quantity",
                )
            effect_types.add(resource_type)

        compensation = item.get("compensation")
        if not isinstance(compensation, dict) or not str(compensation.get("action", "")).strip():
            add(
                "WF_MISSING_COMPENSATION",
                f"步骤 {step_id} 未声明补偿动作",
                f"{path}.compensation",
            )
        else:
            releases = compensation.get("releases")
            if not isinstance(releases, list) or not releases:
                add(
                    "WF_INCOMPLETE_COMPENSATION",
                    f"步骤 {step_id} 的补偿动作未声明释放资源",
                    f"{path}.compensation.releases",
                )
                releases = []
            release_types = {str(item) for item in releases}
            missing_types = sorted(effect_types - release_types)
            if missing_types:
                add(
                    "WF_INCOMPLETE_COMPENSATION",
                    f"步骤 {step_id} 的补偿未覆盖资源类型: {', '.join(missing_types)}",
                    f"{path}.compensation.releases",
                )
            compensation_timeout = compensation.get("timeout_seconds", 0)
            if (
                isinstance(compensation_timeout, bool)
                or not isinstance(compensation_timeout, (int, float))
                or compensation_timeout <= 0
            ):
                add(
                    "WF_INVALID_COMPENSATION_TIMEOUT",
                    f"步骤 {step_id} 的补偿超时阈值必须大于 0",
                    f"{path}.compensation.timeout_seconds",
                )

    known_steps = set(step_ids)
    for step_id, depends in dependencies.items():
        for dependency in depends:
            if dependency not in known_steps:
                add(
                    "WF_UNKNOWN_DEPENDENCY",
                    f"步骤 {step_id} 依赖不存在的步骤 {dependency}",
                    "$.steps",
                )
    adjacency = {
        step_id: [dep for dep in depends if dep in known_steps]
        for step_id, depends in dependencies.items()
    }
    cycle_path = _cycle_path(adjacency)
    if cycle_path:
        display = " -> ".join(cycle_path)
        add("WF_CYCLE", f"步骤依赖存在环: {display}", "$.steps")
    return issues


def load_workflow(path: str | Path, validate: bool = True) -> WorkflowModel:
    raw = read_json(path)
    issues = validate_workflow(raw)
    if validate and issues:
        raise WorkflowValidationError(issues)
    return normalize_workflow(raw)


def load_json_list(path: str | Path, key: str) -> list[dict[str, Any]]:
    payload = read_json(path)
    if isinstance(payload, dict):
        items = payload.get(key, [])
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    if not isinstance(items, list):
        raise ValueError(f"{path}: {key} 必须是数组")
    return [dict(item) for item in items if isinstance(item, dict)]


def index_by(items: Iterable[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    return {str(item[key]): item for item in items}
