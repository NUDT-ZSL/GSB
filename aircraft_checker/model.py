"""Input model, parsing, and strict validation."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .errors import BusinessError, issue, raise_if_issues


Vec3 = Tuple[float, float, float]

FACE_NORMALS: Dict[str, Vec3] = {
    "BOTTOM": (0.0, 0.0, -1.0),
    "TOP": (0.0, 0.0, 1.0),
    "LEFT": (-1.0, 0.0, 0.0),
    "RIGHT": (1.0, 0.0, 0.0),
    "FRONT": (0.0, -1.0, 0.0),
    "BACK": (0.0, 1.0, 0.0),
}

_FACE_ALIASES = {
    "BOTTOM": "BOTTOM",
    "-Z": "BOTTOM",
    "TOP": "TOP",
    "+Z": "TOP",
    "LEFT": "LEFT",
    "-X": "LEFT",
    "RIGHT": "RIGHT",
    "+X": "RIGHT",
    "FRONT": "FRONT",
    "-Y": "FRONT",
    "BACK": "BACK",
    "+Y": "BACK",
}


def canonical_face(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    return _FACE_ALIASES.get(value.strip().upper())


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _vector3(value: Any) -> Optional[Vec3]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    nums = [_number(item) for item in value]
    if any(item is None for item in nums):
        return None
    return (float(nums[0]), float(nums[1]), float(nums[2]))  # type: ignore[arg-type]


@dataclass(frozen=True)
class Pose:
    position_m: Vec3
    rotation_deg: Vec3


@dataclass(frozen=True)
class BoundingBox:
    size_m: Vec3
    center_m: Vec3


@dataclass(frozen=True)
class Component:
    id: str
    parent_id: Optional[str]
    name: str
    weight_kg: float
    pose: Pose
    bbox: BoundingBox


@dataclass(frozen=True)
class SupportContact:
    id: str
    child_id: str
    parent_id: str
    child_face: str
    parent_face: str
    tolerance_deg: float = 8.0


@dataclass(frozen=True)
class Fastener:
    id: str
    part_a: str
    part_b: str
    face_a: str
    face_b: str
    note: str = ""


@dataclass(frozen=True)
class DisassemblyStep:
    step: int
    component_id: str
    action: str
    requires_removed: Tuple[str, ...] = ()


@dataclass
class AssemblyModel:
    root_id: str
    seed: int
    gravity: Vec3
    components: Dict[str, Component]
    support_contacts: Tuple[SupportContact, ...]
    fasteners: Tuple[Fastener, ...]
    disassembly_order: Tuple[DisassemblyStep, ...]
    children: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    support_by_child_parent: Dict[Tuple[str, str], Tuple[SupportContact, ...]] = field(
        default_factory=dict
    )
    fasteners_by_pair: Dict[Tuple[str, str], Tuple[Fastener, ...]] = field(
        default_factory=dict
    )

    def parent_path(self, component_id: str) -> List[str]:
        path: List[str] = []
        current: Optional[str] = component_id
        while current is not None:
            path.append(current)
            current = self.components[current].parent_id
        path.reverse()
        return path

    def ancestor_ids_inclusive(self, component_id: str) -> Tuple[str, ...]:
        return tuple(self.parent_path(component_id))

    def subtree_ids(self, component_id: str) -> Tuple[str, ...]:
        pending = [component_id]
        collected: List[str] = []
        while pending:
            current = pending.pop()
            collected.append(current)
            pending.extend(reversed(self.children.get(current, ())))
        return tuple(collected)

    def removed_steps(self) -> List[DisassemblyStep]:
        return [
            step for step in self.disassembly_order if step.action == "remove"
        ]


def _parse_pose(raw: Any) -> Optional[Pose]:
    if not isinstance(raw, Mapping):
        return None
    position = raw.get("position_m", raw.get("position"))
    rotation = raw.get("rotation_deg", raw.get("orientation_deg"))
    pos_vec = _vector3(position)
    rot_vec = _vector3(rotation)
    if pos_vec is None or rot_vec is None:
        return None
    return Pose(position_m=pos_vec, rotation_deg=rot_vec)


def _parse_bbox(raw: Any) -> Optional[BoundingBox]:
    if isinstance(raw, (list, tuple)):
        size = _vector3(raw)
        if size is None or any(item <= 0 for item in size):
            return None
        return BoundingBox(size_m=size, center_m=(0.0, 0.0, 0.0))
    if not isinstance(raw, Mapping):
        return None
    size_raw = raw.get("size_m", raw.get("size"))
    center_raw = raw.get("center_m", raw.get("center", [0.0, 0.0, 0.0]))
    size = _vector3(size_raw)
    center = _vector3(center_raw)
    if size is None or center is None or any(item <= 0 for item in size):
        return None
    return BoundingBox(size_m=size, center_m=center)


def _expect_mapping(value: Any, path: str, issues: List[Dict[str, Any]]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        issues.append(issue("E_INPUT", path, "应为 JSON 对象"))
        return {}
    return value


def _expect_list(value: Any, path: str, issues: List[Dict[str, Any]]) -> List[Any]:
    if not isinstance(value, list):
        issues.append(issue("E_INPUT", path, "应为 JSON 数组"))
        return []
    return value


def validate_model_data(
    data: Any,
    source: str = "<memory>",
) -> AssemblyModel:
    """Parse and strictly validate an assembly model.

    Validation error codes:
    - E_REF: broken/missing parent references, multiple roots, or cycles
    - E_POSE: non-finite or non-positive geometry/weight values
    - E_INPUT: dangling references, duplicates, or malformed records
    """

    issues: List[Dict[str, Any]] = []
    root = _expect_mapping(data, "$", issues)

    gravity_raw = root.get("gravity", [0.0, 0.0, -1.0])
    gravity = _vector3(gravity_raw)
    if gravity is None or math.sqrt(sum(item * item for item in gravity)) < 1e-9:
        issues.append(issue("E_POSE", "$.gravity", "重力方向必须是有限非零三维向量"))
        gravity = (0.0, 0.0, -1.0)

    seed_raw = root.get("seed", 0)
    if isinstance(seed_raw, bool) or not isinstance(seed_raw, int):
        issues.append(issue("E_INPUT", "$.seed", "种子必须是整数"))
        seed = 0
    else:
        seed = seed_raw

    raw_components = _expect_list(root.get("components"), "$.components", issues)
    component_records: Dict[str, Dict[str, Any]] = {}
    duplicate_component_ids: set[str] = set()

    for index, raw_component in enumerate(raw_components):
        path = f"$.components[{index}]"
        record = _expect_mapping(raw_component, path, issues)
        component_id = record.get("id")
        if not isinstance(component_id, str) or not component_id.strip():
            issues.append(issue("E_INPUT", f"{path}.id", "部件编号必须是非空字符串"))
            continue
        component_id = component_id.strip()
        if component_id in component_records:
            duplicate_component_ids.add(component_id)
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.id",
                    "部件编号重复",
                    component_id=component_id,
                )
            )
            continue

        parent_raw = record.get("parent_id")
        if parent_raw is not None and (not isinstance(parent_raw, str) or not parent_raw.strip()):
            issues.append(
                issue(
                    "E_REF",
                    f"{path}.parent_id",
                    "父件编号必须是非空字符串或 null",
                    component_id=component_id,
                )
            )
            parent_id: Optional[str] = ""
        elif isinstance(parent_raw, str):
            parent_id = parent_raw.strip()
        else:
            parent_id = None

        weight = _number(record.get("weight_kg"))
        if weight is None or weight <= 0:
            issues.append(
                issue(
                    "E_POSE",
                    f"{path}.weight_kg",
                    "重量必须是有限正数",
                    component_id=component_id,
                )
            )
            weight = 0.0

        pose = _parse_pose(record.get("pose"))
        if pose is None:
            issues.append(
                issue(
                    "E_POSE",
                    f"{path}.pose",
                    "装配姿态的坐标与旋转角必须是有限三维数值",
                    component_id=component_id,
                )
            )
            pose = Pose(position_m=(0.0, 0.0, 0.0), rotation_deg=(0.0, 0.0, 0.0))

        bbox = _parse_bbox(record.get("bbox"))
        if bbox is None:
            issues.append(
                issue(
                    "E_POSE",
                    f"{path}.bbox",
                    "包围盒尺寸必须是有限正三维数值",
                    component_id=component_id,
                )
            )
            bbox = BoundingBox(size_m=(1.0, 1.0, 1.0), center_m=(0.0, 0.0, 0.0))

        name = record.get("name", component_id)
        if not isinstance(name, str):
            name = component_id
        component_records[component_id] = {
            "id": component_id,
            "parent_id": parent_id,
            "name": name,
            "weight": weight,
            "pose": pose,
            "bbox": bbox,
        }

    root_id_raw = root.get("root_id")
    if root_id_raw is not None and (
        not isinstance(root_id_raw, str) or not root_id_raw.strip()
    ):
        issues.append(issue("E_REF", "$.root_id", "根舱段编号必须是非空字符串"))
        root_id: Optional[str] = None
    elif isinstance(root_id_raw, str):
        root_id = root_id_raw.strip()
    else:
        implicit_roots = [
            component_id
            for component_id, record in component_records.items()
            if record["parent_id"] is None
        ]
        if len(implicit_roots) == 1:
            root_id = implicit_roots[0]
        else:
            issues.append(
                issue("E_REF", "$.root_id", "无法唯一确定根舱段，请提供 root_id")
            )
            root_id = None

    if root_id is not None:
        if root_id not in component_records:
            issues.append(
                issue(
                    "E_REF",
                    "$.root_id",
                    "根舱段引用的部件不存在",
                    component_id=root_id,
                )
            )
        elif component_records[root_id]["parent_id"] is not None:
            issues.append(
                issue(
                    "E_REF",
                    f"$.components.{root_id}.parent_id",
                    "根舱段不能有父件",
                    component_id=root_id,
                )
            )

    for component_id, record in component_records.items():
        if component_id == root_id:
            continue
        parent_id = record["parent_id"]
        if parent_id is None or parent_id == "":
            issues.append(
                issue(
                    "E_REF",
                    f"$.components.{component_id}.parent_id",
                    "缺少父件引用",
                    component_id=component_id,
                )
            )
        elif parent_id not in component_records:
            issues.append(
                issue(
                    "E_REF",
                    f"$.components.{component_id}.parent_id",
                    "父件编号不存在",
                    component_id=component_id,
                    parent_id=parent_id,
                )
            )

    components = {
        component_id: Component(
            id=record["id"],
            parent_id=record["parent_id"],
            name=record["name"],
            weight_kg=record["weight"],
            pose=record["pose"],
            bbox=record["bbox"],
        )
        for component_id, record in component_records.items()
        if record["parent_id"] is not None or component_id == root_id
    }

    if root_id in components:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(component_id: str) -> None:
            if component_id in visited:
                return
            if component_id in visiting:
                issues.append(
                    issue(
                        "E_REF",
                        f"$.components.{component_id}.parent_id",
                        "装配树存在父子环",
                        component_id=component_id,
                    )
                )
                return
            visiting.add(component_id)
            parent_id = components[component_id].parent_id
            if parent_id is not None and parent_id in components:
                visit(parent_id)
            visiting.remove(component_id)
            visited.add(component_id)

        for component_id in components:
            visit(component_id)

    support_records: List[SupportContact] = []
    support_ids: set[str] = set()
    raw_supports = _expect_list(
        root.get("support_contacts", []), "$.support_contacts", issues
    )
    for index, raw_support in enumerate(raw_supports):
        path = f"$.support_contacts[{index}]"
        record = _expect_mapping(raw_support, path, issues)
        contact_id = record.get("id")
        if not isinstance(contact_id, str) or not contact_id.strip():
            issues.append(issue("E_INPUT", f"{path}.id", "支撑接触记录编号必须非空"))
            continue
        contact_id = contact_id.strip()
        if contact_id in support_ids:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.id",
                    "支撑接触记录编号重复",
                    record_id=contact_id,
                )
            )
            continue
        support_ids.add(contact_id)

        child_id = record.get("child_id")
        parent_id = record.get("parent_id")
        if not isinstance(child_id, str) or child_id not in component_records:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.child_id",
                    "支撑接触子件引用不存在",
                    record_id=contact_id,
                    component_id=child_id,
                )
            )
        if not isinstance(parent_id, str) or parent_id not in component_records:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.parent_id",
                    "支撑接触父件引用不存在",
                    record_id=contact_id,
                    component_id=parent_id,
                )
            )
        child_face = canonical_face(record.get("child_face"))
        parent_face = canonical_face(record.get("parent_face"))
        if child_face is None or parent_face is None:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.faces",
                    "接触面必须是合法的顶/底/左/右/前/后或轴向面",
                    record_id=contact_id,
                )
            )
        tolerance = _number(record.get("tolerance_deg", 8.0))
        if tolerance is None or tolerance < 0 or tolerance > 90:
            issues.append(
                issue(
                    "E_POSE",
                    f"{path}.tolerance_deg",
                    "接触角容差必须是 0 到 90 度的有限数值",
                    record_id=contact_id,
                )
            )
            tolerance = 8.0
        if (
            isinstance(child_id, str)
            and child_id in component_records
            and isinstance(parent_id, str)
            and parent_id in component_records
            and child_face is not None
            and parent_face is not None
        ):
            support_records.append(
                SupportContact(
                    id=contact_id,
                    child_id=child_id,
                    parent_id=parent_id,
                    child_face=child_face,
                    parent_face=parent_face,
                    tolerance_deg=float(tolerance),
                )
            )

    fastener_records: List[Fastener] = []
    fastener_ids: set[str] = set()
    raw_fasteners = _expect_list(root.get("fasteners", []), "$.fasteners", issues)
    for index, raw_fastener in enumerate(raw_fasteners):
        path = f"$.fasteners[{index}]"
        record = _expect_mapping(raw_fastener, path, issues)
        fastener_id = record.get("id")
        if not isinstance(fastener_id, str) or not fastener_id.strip():
            issues.append(issue("E_INPUT", f"{path}.id", "紧固件记录编号必须非空"))
            continue
        fastener_id = fastener_id.strip()
        if fastener_id in fastener_ids:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.id",
                    "紧固件记录编号重复",
                    record_id=fastener_id,
                )
            )
            continue
        fastener_ids.add(fastener_id)

        part_a = record.get("part_a")
        part_b = record.get("part_b")
        valid = True
        for field_name, part_id in (("part_a", part_a), ("part_b", part_b)):
            if not isinstance(part_id, str) or part_id not in component_records:
                valid = False
                issues.append(
                    issue(
                        "E_INPUT",
                        f"{path}.{field_name}",
                        "紧固件端部件引用不存在",
                        record_id=fastener_id,
                        component_id=part_id,
                    )
                )
        if isinstance(part_a, str) and part_a == part_b:
            valid = False
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.part_b",
                    "紧固件两端不能是同一部件",
                    record_id=fastener_id,
                    component_id=part_a,
                )
            )
        face_a = canonical_face(record.get("face_a", "BOTTOM"))
        face_b = canonical_face(record.get("face_b", "TOP"))
        if face_a is None or face_b is None:
            valid = False
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.faces",
                    "紧固件连接面必须合法",
                    record_id=fastener_id,
                )
            )
        note = record.get("note", "")
        if not isinstance(note, str):
            note = ""
        if valid:
            fastener_records.append(
                Fastener(
                    id=fastener_id,
                    part_a=str(part_a),
                    part_b=str(part_b),
                    face_a=str(face_a),
                    face_b=str(face_b),
                    note=note,
                )
            )

    disassembly_records: List[DisassemblyStep] = []
    step_numbers: set[int] = set()
    raw_steps = _expect_list(
        root.get("disassembly_order", []), "$.disassembly_order", issues
    )
    for index, raw_step in enumerate(raw_steps):
        path = f"$.disassembly_order[{index}]"
        record = _expect_mapping(raw_step, path, issues)
        step_raw = record.get("step")
        if isinstance(step_raw, bool) or not isinstance(step_raw, int) or step_raw <= 0:
            issues.append(
                issue("E_INPUT", f"{path}.step", "拆装顺序号必须是正整数")
            )
            continue
        if step_raw in step_numbers:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.step",
                    "拆装顺序号重复",
                    step=step_raw,
                )
            )
            continue
        step_numbers.add(step_raw)
        component_id = record.get("component_id")
        if not isinstance(component_id, str) or component_id not in component_records:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.component_id",
                    "拆装顺序引用的部件不存在",
                    step=step_raw,
                    component_id=component_id,
                )
            )
            continue
        action = record.get("action", "remove")
        if action not in {"remove", "install"}:
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.action",
                    "拆装动作仅支持 remove/install",
                    step=step_raw,
                    component_id=component_id,
                )
            )
            continue
        requires = record.get("requires_removed", [])
        if not isinstance(requires, list):
            issues.append(
                issue(
                    "E_INPUT",
                    f"{path}.requires_removed",
                    "前置拆除部件必须是数组",
                    step=step_raw,
                )
            )
            requires = []
        normalized_requires: List[str] = []
        for required in requires:
            if not isinstance(required, str) or required not in component_records:
                issues.append(
                    issue(
                        "E_INPUT",
                        f"{path}.requires_removed",
                        "前置拆除部件引用不存在",
                        step=step_raw,
                        component_id=required,
                    )
                )
                continue
            normalized_requires.append(required)
        disassembly_records.append(
            DisassemblyStep(
                step=step_raw,
                component_id=component_id,
                action=str(action),
                requires_removed=tuple(normalized_requires),
            )
        )

    sorted_steps = sorted(disassembly_records, key=lambda item: item.step)
    removed_before: set[str] = set()
    for step in sorted_steps:
        for required in step.requires_removed:
            if required not in removed_before:
                issues.append(
                    issue(
                        "E_INPUT",
                        f"$.disassembly_order[step={step.step}].requires_removed",
                        "拆装顺序违反前置拆除约束",
                        step=step.step,
                        component_id=step.component_id,
                        required_component_id=required,
                    )
                )
        if step.action == "remove":
            removed_before.add(step.component_id)

    raise_if_issues(issues, source)
    assert root_id is not None

    ordered_components = {
        component_id: components[component_id] for component_id in sorted(components)
    }
    children: Dict[str, Tuple[str, ...]] = {component_id: () for component_id in ordered_components}
    for component_id, component in ordered_components.items():
        if component.parent_id is not None:
            children[component.parent_id] = children[component.parent_id] + (component_id,)
    children = {
        component_id: tuple(sorted(ids))
        for component_id, ids in children.items()
    }

    support_by_child_parent: Dict[Tuple[str, str], Tuple[SupportContact, ...]] = {}
    support_groups: Dict[Tuple[str, str], List[SupportContact]] = {}
    for contact in sorted(support_records, key=lambda item: item.id):
        support_groups.setdefault((contact.child_id, contact.parent_id), []).append(contact)
    for key, contacts in support_groups.items():
        support_by_child_parent[key] = tuple(contacts)

    fastener_groups: Dict[Tuple[str, str], List[Fastener]] = {}
    for fastener in sorted(fastener_records, key=lambda item: item.id):
        pair = tuple(sorted((fastener.part_a, fastener.part_b)))
        fastener_groups.setdefault((pair[0], pair[1]), []).append(fastener)

    return AssemblyModel(
        root_id=root_id,
        seed=seed,
        gravity=gravity,
        components=ordered_components,
        support_contacts=tuple(sorted(support_records, key=lambda item: item.id)),
        fasteners=tuple(sorted(fastener_records, key=lambda item: item.id)),
        disassembly_order=tuple(sorted_steps),
        children=children,
        support_by_child_parent=support_by_child_parent,
        fasteners_by_pair={
            key: tuple(value) for key, value in fastener_groups.items()
        },
    )


def load_model_data(data: Any, source: str = "<memory>") -> AssemblyModel:
    return validate_model_data(data, source)


def load_model_path(path: str | Path) -> AssemblyModel:
    source = str(path)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise BusinessError(
            "E_INPUT",
            f"无法读取输入文件 {source}: {exc}",
            [issue("E_INPUT", "$", "输入文件不可读", detail=str(exc))],
        ) from exc
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "E_INPUT",
            f"输入 JSON 解析失败 {source}: {exc.msg}",
            [issue("E_INPUT", "$", "JSON 解析失败", line=exc.lineno, column=exc.colno)],
        ) from exc
    return load_model_data(data, source)


def canonical_component_ids(ids: Iterable[str]) -> List[str]:
    return sorted(set(ids))


def model_to_data(model: AssemblyModel) -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "seed": model.seed,
        "root_id": model.root_id,
        "gravity": list(model.gravity),
        "components": [
            {
                "id": component.id,
                "parent_id": component.parent_id,
                "name": component.name,
                "weight_kg": component.weight_kg,
                "pose": {
                    "position_m": list(component.pose.position_m),
                    "rotation_deg": list(component.pose.rotation_deg),
                },
                "bbox": {
                    "size_m": list(component.bbox.size_m),
                    "center_m": list(component.bbox.center_m),
                },
            }
            for component in (model.components[key] for key in sorted(model.components))
        ],
        "support_contacts": [
            {
                "id": contact.id,
                "child_id": contact.child_id,
                "parent_id": contact.parent_id,
                "child_face": contact.child_face,
                "parent_face": contact.parent_face,
                "tolerance_deg": contact.tolerance_deg,
            }
            for contact in model.support_contacts
        ],
        "fasteners": [
            {
                "id": fastener.id,
                "part_a": fastener.part_a,
                "part_b": fastener.part_b,
                "face_a": fastener.face_a,
                "face_b": fastener.face_b,
                "note": fastener.note,
            }
            for fastener in model.fasteners
        ],
        "disassembly_order": [
            {
                "step": step.step,
                "component_id": step.component_id,
                "action": step.action,
                "requires_removed": list(step.requires_removed),
            }
            for step in model.disassembly_order
        ],
    }
