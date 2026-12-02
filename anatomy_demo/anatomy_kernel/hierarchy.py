"""Load and validate the fixed-seed organ hierarchy definition."""

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import HierarchyError
from .geometry import Triangle, Vec3
from .model import Hierarchy, OrganDef


def _as_vec3(value: Any, node: str, field_name: str) -> Vec3:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise HierarchyError(
            f"器官 {node} 的 {field_name} 必须是 3 元坐标",
            node=node,
            details={"field": field_name},
        )
    try:
        return (float(value[0]), float(value[1]), float(value[2]))
    except (TypeError, ValueError) as exc:
        raise HierarchyError(
            f"器官 {node} 的 {field_name} 含非数值坐标",
            node=node,
            details={"field": field_name, "reason": str(exc)},
        ) from exc


def _parse_mesh(raw: Any, node: str) -> list[Triangle]:
    if not isinstance(raw, list) or not raw:
        raise HierarchyError(
            f"器官 {node} 的三角网格为空或格式错误", node=node
        )
    mesh: list[Triangle] = []
    for index, tri in enumerate(raw):
        if not isinstance(tri, (list, tuple)) or len(tri) != 3:
            raise HierarchyError(
                f"器官 {node} 的第 {index} 个三角形不是 3 个顶点",
                node=node,
            )
        mesh.append(
            (
                _as_vec3(tri[0], node, f"mesh[{index}].v0"),
                _as_vec3(tri[1], node, f"mesh[{index}].v1"),
                _as_vec3(tri[2], node, f"mesh[{index}].v2"),
            )
        )
    return mesh


def canonical_hierarchy_hash(organs: list[OrganDef], seed: int) -> str:
    payload = {
        "seed": seed,
        "organs": [organ.to_canonical() for organ in organs],
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def build_hierarchy(data: dict[str, Any], source_path: str | None = None) -> Hierarchy:
    """Validate raw JSON-ish data and construct the organ tree.

    Raises :class:`HierarchyError` (``E_HIER``) on duplicate ids, dangling
    parent references or parent cycles.
    """
    if not isinstance(data, dict):
        raise HierarchyError("层级定义顶层必须是 JSON 对象")
    raw_organs = data.get("organs")
    if not isinstance(raw_organs, list) or not raw_organs:
        raise HierarchyError("层级定义缺少非空 organs 列表")

    seed = int(data.get("seed", 0))
    meta = data.get("meta", {}) or {}
    viewpoint = _as_vec3(meta.get("viewpoint", [0.0, 0.0, 14.0]), "<meta>", "viewpoint")
    sample_step = float(meta.get("sample_step", 0.25))
    conflict_threshold = float(meta.get("conflict_threshold", 0.5))
    if sample_step <= 0:
        raise HierarchyError("sample_step 必须为正数", node="<meta>")
    if not 0.0 <= conflict_threshold <= 1.0:
        raise HierarchyError(
            "conflict_threshold 必须在 [0,1] 区间", node="<meta>"
        )

    organs: dict[str, OrganDef] = {}
    file_order: list[str] = []
    for raw in raw_organs:
        if not isinstance(raw, dict):
            raise HierarchyError("器官条目必须是对象")
        organ_id = raw.get("id")
        if not isinstance(organ_id, str) or not organ_id.strip():
            raise HierarchyError("存在缺少有效 id 的器官条目")
        organ_id = organ_id.strip()
        if organ_id in organs:
            raise HierarchyError(
                f"器官编号重复: {organ_id}",
                node=organ_id,
                details={"conflict": "duplicate_id"},
            )
        name = str(raw.get("name", organ_id))
        parent = raw.get("parent")
        if parent is not None:
            parent = str(parent)
        bbox_raw = raw.get("bbox")
        if not isinstance(bbox_raw, (list, tuple)) or len(bbox_raw) != 2:
            raise HierarchyError(
                f"器官 {organ_id} 的 bbox 必须是 [min, max]", node=organ_id
            )
        bbox_min = _as_vec3(bbox_raw[0], organ_id, "bbox.min")
        bbox_max = _as_vec3(bbox_raw[1], organ_id, "bbox.max")
        if any(bbox_min[i] > bbox_max[i] + 1e-9 for i in range(3)):
            raise HierarchyError(
                f"器官 {organ_id} 的包围盒 min 大于 max", node=organ_id
            )
        default_visible = bool(raw.get("default_visible", True))
        default_opacity = float(raw.get("default_opacity", 1.0))
        if not 0.0 <= default_opacity <= 1.0:
            raise HierarchyError(
                f"器官 {organ_id} 默认透明度越界: {default_opacity}",
                node=organ_id,
                details={"field": "default_opacity"},
            )
        aliases = [str(a) for a in raw.get("aliases", [])]
        mesh = _parse_mesh(raw.get("mesh"), organ_id)
        organs[organ_id] = OrganDef(
            id=organ_id,
            name=name,
            parent=parent,
            bbox=(bbox_min, bbox_max),
            mesh=mesh,
            default_visible=default_visible,
            default_opacity=default_opacity,
            aliases=aliases,
        )
        file_order.append(organ_id)

    for organ_id, organ in organs.items():
        if organ.parent is not None and organ.parent not in organs:
            raise HierarchyError(
                f"器官 {organ_id} 的父引用不存在: {organ.parent}",
                node=organ_id,
                details={"missing_parent": organ.parent},
            )

    children: dict[str, list[str]] = {oid: [] for oid in organs}
    roots: list[str] = []
    for organ_id, organ in organs.items():
        if organ.parent is None:
            roots.append(organ_id)
        else:
            children[organ.parent].append(organ_id)

    # Cycle detection with explicit conflict node (the id that closes a loop).
    state: dict[str, int] = {}

    def visit(node: str, stack: list[str]) -> None:
        state[node] = 1
        stack.append(node)
        for child in children[node]:
            if state.get(child, 0) == 1:
                cycle_start = stack.index(child) if child in stack else 0
                cycle = stack[cycle_start:] + [child]
                raise HierarchyError(
                    f"器官父引用成环: {' -> '.join(cycle)}",
                    node=child,
                    details={"cycle": cycle},
                )
            if state.get(child, 0) == 0:
                visit(child, stack)
        stack.pop()
        state[node] = 2

    for root in roots:
        if state.get(root, 0) == 0:
            visit(root, [])
    for organ_id in file_order:
        if state.get(organ_id, 0) == 0:
            # A component without a root means a cycle not reached from roots.
            visit(organ_id, [])

    # Root-first traversal order for stable state tables.
    order: list[str] = []
    seen: set[str] = set()

    def walk(node: str) -> None:
        if node in seen:
            return
        seen.add(node)
        order.append(node)
        for child in children[node]:
            walk(child)

    for root in roots:
        walk(root)
    for organ_id in file_order:
        walk(organ_id)

    version = canonical_hierarchy_hash([organs[oid] for oid in order], seed)
    return Hierarchy(
        seed=seed,
        organs=organs,
        order=order,
        children=children,
        roots=roots,
        viewpoint=viewpoint,
        sample_step=sample_step,
        conflict_threshold=conflict_threshold,
        hierarchy_version=version,
        source_path=source_path,
    )


def load_hierarchy(path: str | Path) -> Hierarchy:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HierarchyError(f"无法读取层级定义文件 {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HierarchyError(
            f"层级定义 JSON 解析失败: {exc.msg} (line {exc.lineno})"
        ) from exc
    return build_hierarchy(data, source_path=str(path.resolve()))
