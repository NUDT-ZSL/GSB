"""样本装载与结构校验。

校验内容（业务要求 1）：
- 关节必填字段与编号唯一；
- 父节点必须存在；全表构成一棵有根树（唯一根、无环、全部可达）；
- 限位下界 <= 上界且为数值；
- 灯幕平面法向非零、栅格参数为正；
- 圈层图边端点、指令引用完整（为后续阶段兜底）。

任一关节级错误抛出 :class:`SchemaError`，携带 ``joint_id`` 与 ``field``，
业务码固定为 ``E_SCHEMA``。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .errors import SchemaError

JOINT_REQUIRED_FIELDS = (
    "id",
    "parent",
    "angle_deg",
    "limit_min_deg",
    "limit_max_deg",
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, np.floating, np.integer)) and not isinstance(
        value, bool
    ) and math.isfinite(float(value))


def validate_sample(sample: dict[str, Any]) -> dict[str, Any]:
    """校验样本，返回骨骼结构摘要；非法时抛出 SchemaError。"""
    if not isinstance(sample, dict):
        raise SchemaError("样本根对象必须是 JSON 对象", joint_id=None, field="root")

    seed = sample.get("seed")
    if not isinstance(seed, int):
        raise SchemaError("缺少整数 seed 字段", joint_id=None, field="seed")

    joints = sample.get("joints")
    if not isinstance(joints, list) or not joints:
        raise SchemaError("joints 必须是非空列表", joint_id=None, field="joints")

    by_id: dict[str, dict[str, Any]] = {}
    for index, joint in enumerate(joints):
        if not isinstance(joint, dict):
            raise SchemaError(
                f"第 {index} 个关节不是对象", joint_id=str(index), field="joints[]"
            )
        joint_id = joint.get("id")
        if not isinstance(joint_id, str) or not joint_id:
            raise SchemaError(
                f"第 {index} 个关节缺少有效 id", joint_id=None, field="id"
            )
        if joint_id in by_id:
            raise SchemaError(
                f"关节编号重复：{joint_id}", joint_id=joint_id, field="id"
            )
        for field_name in JOINT_REQUIRED_FIELDS:
            if field_name not in joint:
                raise SchemaError(
                    f"关节 {joint_id} 缺少字段 {field_name}",
                    joint_id=joint_id,
                    field=field_name,
                )
        if not _is_number(joint["angle_deg"]):
            raise SchemaError(
                f"关节 {joint_id} 的 angle_deg 不是有限数值",
                joint_id=joint_id,
                field="angle_deg",
            )
        if not _is_number(joint["limit_min_deg"]):
            raise SchemaError(
                f"关节 {joint_id} 的 limit_min_deg 不是有限数值",
                joint_id=joint_id,
                field="limit_min_deg",
            )
        if not _is_number(joint["limit_max_deg"]):
            raise SchemaError(
                f"关节 {joint_id} 的 limit_max_deg 不是有限数值",
                joint_id=joint_id,
                field="limit_max_deg",
            )
        if float(joint["limit_min_deg"]) > float(joint["limit_max_deg"]):
            raise SchemaError(
                f"关节 {joint_id} 限位非法：下界 {joint['limit_min_deg']} "
                f"大于上界 {joint['limit_max_deg']}",
                joint_id=joint_id,
                field="limit_min_deg",
            )
        parent = joint["parent"]
        if parent is not None and not isinstance(parent, str):
            raise SchemaError(
                f"关节 {joint_id} 的 parent 必须是关节编号或 null",
                joint_id=joint_id,
                field="parent",
            )
        by_id[joint_id] = joint

    # 父节点存在性
    roots: list[str] = []
    for joint_id, joint in by_id.items():
        parent = joint["parent"]
        if parent is None:
            roots.append(joint_id)
        elif parent not in by_id:
            raise SchemaError(
                f"关节 {joint_id} 的父节点 {parent} 不存在（父节点缺失）",
                joint_id=joint_id,
                field="parent",
            )

    if len(roots) == 0:
        raise SchemaError(
            "关节层级没有根节点（所有关节都有父节点，疑似成环）",
            joint_id=None,
            field="parent",
        )
    if len(roots) > 1:
        raise SchemaError(
            f"关节层级存在 {len(roots)} 个根节点 {roots}，要求恰好一棵有根树",
            joint_id=roots[1],
            field="parent",
        )
    root_id = roots[0]

    # 环检测 + 层深（从根 BFS；树上每个节点唯一父）
    children: dict[str, list[str]] = {jid: [] for jid in by_id}
    for joint_id, joint in by_id.items():
        parent = joint["parent"]
        if parent is not None:
            children[parent].append(joint_id)

    depth: dict[str, int] = {root_id: 0}
    order: list[str] = []
    queue = [root_id]
    while queue:
        current = queue.pop(0)
        order.append(current)
        for child in sorted(children[current]):
            if child in depth:
                raise SchemaError(
                    f"关节 {child} 同时被多条链到达，父子关系成环/交叉",
                    joint_id=child,
                    field="parent",
                )
            depth[child] = depth[current] + 1
            queue.append(child)

    if len(order) != len(by_id):
        unreachable = sorted(set(by_id) - set(order))
        raise SchemaError(
            f"从根 {root_id} 无法到达关节 {unreachable}，层级存在环或断链",
            joint_id=unreachable[0] if unreachable else None,
            field="parent",
        )

    # 灯幕平面参数
    screen = sample.get("screen")
    if not isinstance(screen, dict):
        raise SchemaError("screen 必须是对象", joint_id=None, field="screen")
    normal = screen.get("normal")
    if not (
        isinstance(normal, list)
        and len(normal) == 3
        and all(_is_number(v) for v in normal)
    ):
        raise SchemaError(
            "灯幕平面法向 normal 必须是 3 个有限数值",
            joint_id=None,
            field="screen.normal",
        )
    if float(np.linalg.norm(np.asarray(normal, dtype=float))) <= 1e-9:
        raise SchemaError(
            "灯幕平面法向 normal 为零向量，无法定义投影平面",
            joint_id=None,
            field="screen.normal",
        )
    origin = screen.get("origin")
    if not (
        isinstance(origin, list)
        and len(origin) == 3
        and all(_is_number(v) for v in origin)
    ):
        raise SchemaError(
            "灯幕平面原点 origin 必须是 3 个有限数值",
            joint_id=None,
            field="screen.origin",
        )
    grid = screen.get("grid")
    if not isinstance(grid, dict):
        raise SchemaError("screen.grid 必须是对象", joint_id=None, field="screen.grid")
    for grid_field in ("width_px", "height_px", "units_per_pixel"):
        if not _is_number(grid.get(grid_field)) or float(grid[grid_field]) <= 0:
            raise SchemaError(
                f"screen.grid.{grid_field} 必须是正数",
                joint_id=None,
                field=f"screen.grid.{grid_field}",
            )
    regions = screen.get("regions", {})
    if not isinstance(regions, dict) or int(regions.get("cols", 0)) <= 0 or int(
        regions.get("rows", 0)
    ) <= 0:
        raise SchemaError(
            "screen.regions.cols/rows 必须为正整数",
            joint_id=None,
            field="screen.regions",
        )

    # 圈层图与指令引用（后续阶段依赖）
    circles = sample.get("circles")
    if not isinstance(circles, list) or not circles:
        raise SchemaError("circles 必须是非空列表", joint_id=None, field="circles")
    circle_ids: set[str] = set()
    for circle in circles:
        if not isinstance(circle, dict) or not isinstance(circle.get("id"), str):
            raise SchemaError("圈层节点缺少字符串 id", joint_id=None, field="circles.id")
        cid = circle["id"]
        if cid in circle_ids:
            raise SchemaError(f"圈层编号重复：{cid}", joint_id=cid, field="circles.id")
        circle_ids.add(cid)
        for value_field in ("initial_reputation", "initial_trust", "initial_delta"):
            if not _is_number(circle.get(value_field)):
                raise SchemaError(
                    f"圈层 {cid} 的 {value_field} 不是有限数值",
                    joint_id=cid,
                    field=f"circles.{value_field}",
                )

    edges = sample.get("edges")
    if not isinstance(edges, list):
        raise SchemaError("edges 必须是列表", joint_id=None, field="edges")
    edge_ids: set[str] = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise SchemaError("边必须是对象", joint_id=None, field="edges[]")
        eid = edge.get("id")
        if not isinstance(eid, str) or eid in edge_ids:
            raise SchemaError(f"边编号非法或重复：{eid!r}", joint_id=None, field="edges.id")
        edge_ids.add(eid)
        if edge.get("source") not in circle_ids:
            raise SchemaError(
                f"边 {eid} 的源圈层 {edge.get('source')} 不存在",
                joint_id=edge.get("source"),
                field="edges.source",
            )
        if edge.get("target") not in circle_ids:
            raise SchemaError(
                f"边 {eid} 的目标圈层 {edge.get('target')} 不存在",
                joint_id=edge.get("target"),
                field="edges.target",
            )
        if not _is_number(edge.get("weight")) or float(edge["weight"]) < 0:
            raise SchemaError(
                f"边 {eid} 的 weight 必须是非负数值",
                joint_id=None,
                field="edges.weight",
            )

    instructions = sample.get("instructions")
    if not isinstance(instructions, list) or not instructions:
        raise SchemaError("instructions 必须是非空列表", joint_id=None, field="instructions")
    instruction_ids: set[str] = set()
    for instruction in instructions:
        if not isinstance(instruction, dict) or not isinstance(
            instruction.get("id"), str
        ):
            raise SchemaError("交涉指令缺少字符串 id", joint_id=None, field="instructions.id")
        iid = instruction["id"]
        if iid in instruction_ids:
            raise SchemaError(f"交涉指令编号重复：{iid}", joint_id=iid, field="instructions.id")
        instruction_ids.add(iid)
        refs = instruction.get("circle_refs")
        if not isinstance(refs, list) or not refs:
            raise SchemaError(
                f"指令 {iid} 的 circle_refs 必须是非空列表",
                joint_id=iid,
                field="instructions.circle_refs",
            )
        for ref in refs:
            if ref not in circle_ids:
                raise SchemaError(
                    f"指令 {iid} 引用了不存在的圈层 {ref}",
                    joint_id=ref,
                    field="instructions.circle_refs",
                )
        if not _is_number(instruction.get("impact")):
            raise SchemaError(
                f"指令 {iid} 的 impact 不是有限数值",
                joint_id=iid,
                field="instructions.impact",
            )

    tiers = sample.get("negotiation_tiers")
    if not isinstance(tiers, dict) or not isinstance(tiers.get("boundaries"), list):
        raise SchemaError(
            "negotiation_tiers.boundaries 必须是列表",
            joint_id=None,
            field="negotiation_tiers.boundaries",
        )
    boundaries = [float(b) for b in tiers["boundaries"]]
    if boundaries != sorted(boundaries):
        raise SchemaError(
            "档位边界必须单调非递减",
            joint_id=None,
            field="negotiation_tiers.boundaries",
        )

    return build_bone_summary(sample, by_id, roots[0], depth, order)


def build_bone_summary(
    sample: dict[str, Any],
    by_id: dict[str, dict[str, Any]] | None = None,
    root_id: str | None = None,
    depth: dict[str, int] | None = None,
    order: list[str] | None = None,
) -> dict[str, Any]:
    """生成骨骼结构摘要（业务要求 1 的输出）。"""
    joints = sample["joints"]
    if by_id is None:
        by_id = {j["id"]: j for j in joints}
    if root_id is None or depth is None or order is None:
        # 未经过 validate 时的兜底：按 parent 链计算深度
        roots = [jid for jid, j in by_id.items() if j["parent"] is None]
        root_id = roots[0] if roots else next(iter(by_id))
        depth = {root_id: 0}
        changed = True
        while changed:
            changed = False
            for jid, joint in by_id.items():
                parent = joint["parent"]
                if parent in depth and jid not in depth:
                    depth[jid] = depth[parent] + 1
                    changed = True
        order = sorted(by_id, key=lambda jid: (depth.get(jid, 1 << 30), jid))

    summary_joints = []
    for joint_id in order:
        joint = by_id[joint_id]
        lo = float(joint["limit_min_deg"])
        hi = float(joint["limit_max_deg"])
        summary_joints.append(
            {
                "joint_id": joint_id,
                "joint_name": joint.get("name", ""),
                "parent_id": joint["parent"],
                "depth": int(depth.get(joint_id, -1)),
                "angle_input_deg": float(joint["angle_deg"]),
                "limit_min_deg": lo,
                "limit_max_deg": hi,
                "limit_interval": [lo, hi],
                "bone_width": float(joint.get("bone_width", 6.0)),
                "radius": float(joint.get("radius", 4.0)),
            }
        )
    return {
        "business_code": "OK",
        "seed": sample.get("seed"),
        "root_joint_id": root_id,
        "joint_count": len(summary_joints),
        "tree_order": order,
        "joints": summary_joints,
    }
