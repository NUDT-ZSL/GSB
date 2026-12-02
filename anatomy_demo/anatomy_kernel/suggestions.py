"""Evidence-backed interactive adjustment suggestions."""

from typing import Any

from .clipping import (
    REASON_GRAZING_BOUNDARY,
    REASON_OUTSIDE_BBOX,
    REASON_TARGET_HIDDEN,
)
from .model import Hierarchy
from .occlusion import PairRecord
from .state import OrgState


def conflict_ref(record: PairRecord) -> str:
    return f"conflict:{record.occluder}->{record.target}:ratio={record.ratio:.4f}"


def clip_miss_ref(clip_result: dict[str, Any]) -> str:
    return f"clip_miss:{clip_result['target']}:{clip_result['reason_code']}"


def _round_vec(values, digits: int = 4):
    return [round(float(v), digits) for v in values]


def build_suggestions(
    hier: Hierarchy,
    states: dict[str, OrgState],
    clip_result: dict[str, Any] | None,
    pairs: list[PairRecord],
) -> list[dict[str, Any]]:
    suggestions: list[dict[str, Any]] = []
    conflicts = [p for p in pairs if p.conflict]

    # Group conflict items by the blocking (occluder) organ.
    groups: dict[str, list[PairRecord]] = {}
    for record in conflicts:
        groups.setdefault(record.occluder, []).append(record)

    for occluder_id, records in groups.items():
        occluder = hier.organs[occluder_id]
        refs = [conflict_ref(r) for r in records]
        coverage = len(records)
        ancestor_targets = [
            r.target
            for r in records
            if occluder_id in hier.ancestors(r.target) and occluder_id != r.target
        ]
        cascade = hier.subtree(occluder_id) if ancestor_targets else []

        hide_action: dict[str, Any] = {"op": "hide", "id": occluder_id}
        hide_suggestion: dict[str, Any] = {
            "kind": "hide_upper",
            "title": f"隐藏上层遮挡器官 {occluder_id} {occluder.name}",
            "target_id": occluder_id,
            "action": hide_action,
            "coverage": coverage,
            "evidence_refs": refs,
            "basis": (
                f"{occluder_id} 作为遮挡器官在 {coverage} 个冲突对中阻挡深层器官采样，"
                f"最高遮挡面积比 {max(r.ratio for r in records):.2f}"
            ),
            "expected_effect": f"从同屏可见集合移除 {occluder_id}，消除上述 {coverage} 个冲突对",
        }
        if cascade:
            hide_suggestion["cascade_warning"] = {
                "descendant_ids": cascade,
                "note": (
                    f"{occluder_id} 是 {ancestor_targets} 的祖先，隐藏它会按继承规则"
                    f"连带隐藏子树 {cascade}；若目标是深层器官，优先使用降低透明度或先展开路径"
                ),
            }
        suggestions.append(hide_suggestion)

        current_own = states[occluder_id].opacity_own
        suggested_value = round(min(0.25, max(0.05, current_own * 0.35)), 2)
        opacity_action = {
            "op": "opacity",
            "id": occluder_id,
            "value": suggested_value,
        }
        suggestions.append(
            {
                "kind": "lower_opacity",
                "title": f"降低上层器官 {occluder_id} {occluder.name} 的透明度至 {suggested_value}",
                "target_id": occluder_id,
                "action": opacity_action,
                "coverage": coverage,
                "evidence_refs": refs,
                "basis": (
                    f"冲突对 {', '.join(refs)} 显示 {occluder_id} 几何遮挡，"
                    f"当前自身透明度 {current_own:.2f}，调低后课堂上可透视深层结构"
                ),
                "expected_effect": (
                    f"不改变可见性继承，仅把 {occluder_id} 自身透明度改为 {suggested_value}，"
                    "其后代透明度按乘法继承同步变透"
                ),
            }
        )

    # Clipping miss suggestions.
    if clip_result and clip_result.get("status") == "miss":
        reason_code = clip_result["reason_code"]
        target_id = clip_result["target"]
        target = hier.organs[target_id]
        ref = clip_miss_ref(clip_result)
        plane_report = clip_result["plane"]
        normal = plane_report["normal"]
        current_offset = float(plane_report["offset"])
        range_info = clip_result.get("target_bbox_dot_range", {})
        dot_min = float(range_info.get("dot_min", current_offset))
        dot_max = float(range_info.get("dot_max", current_offset))
        center_dot = (dot_min + dot_max) / 2.0

        if reason_code in (REASON_OUTSIDE_BBOX, REASON_GRAZING_BOUNDARY):
            delta = center_dot - current_offset
            direction = [
                round(normal[i] * (1.0 if delta >= 0 else -1.0), 4)
                for i in range(3)
            ]
            suggested_offset = round(center_dot, 6)
            action = {
                "op": "clip",
                "target": target_id,
                "normal": [round(normal[i], 6) for i in range(3)],
                "offset": suggested_offset,
            }
            if reason_code == REASON_OUTSIDE_BBOX:
                title = (
                    f"把剖切平面沿法向{'正向' if delta >= 0 else '反向'}"
                    f"移动 {abs(delta):.3f} 至 {target_id} 包围盒中心"
                )
                basis = (
                    f"{ref}：平面偏移 {current_offset:.3f} 落在目标包围盒投影区间 "
                    f"[{dot_min:.3f}, {dot_max:.3f}] 之外"
                )
            else:
                title = (
                    f"把擦边剖切平面向 {target_id} 实体内部平移 {abs(delta):.3f}"
                    f"（新偏移 {suggested_offset:.3f}）"
                )
                basis = (
                    f"{ref}：平面仅与包围盒边界接触或截面零面积"
                    f"（面积 {clip_result.get('section_area', 0.0)}），"
                    "需要移入包围盒投影中部以获得内部截面"
                )
            suggestions.append(
                {
                    "kind": "reposition_plane",
                    "title": title,
                    "target_id": target_id,
                    "action": action,
                    "coverage": 1,
                    "evidence_refs": [ref],
                    "basis": basis,
                    "plane_shift": {
                        "direction": direction,
                        "magnitude": round(abs(delta), 6),
                        "current_offset": round(current_offset, 6),
                        "suggested_offset": suggested_offset,
                        "normal": [round(normal[i], 6) for i in range(3)],
                    },
                    "expected_effect": f"重新对 {target_id} {target.name} 执行剖切并得到非零内部截面",
                }
            )
        elif reason_code == REASON_TARGET_HIDDEN:
            blocking_path = list(clip_result.get("visibility", {}).get("blocking_path", []))
            full_chain = hier.ancestors(target_id)
            actions = [{"op": "show", "id": node} for node in blocking_path]
            suggestions.append(
                {
                    "kind": "expand_ancestors",
                    "title": f"按祖先链先展开隐藏节点 {blocking_path}，再剖切 {target_id}",
                    "target_id": target_id,
                    "action": actions[0] if actions else {"op": "show", "id": target_id},
                    "action_sequence": actions,
                    "path": full_chain,
                    "blocking_path": blocking_path,
                    "coverage": 1,
                    "evidence_refs": [ref],
                    "basis": (
                        f"{ref}：{target_id} 的有效可见性为假，继承来源 "
                        f"{clip_result['visibility'].get('hidden_by')}；"
                        f"根→目标路径 {full_chain} 中被显式隐藏的节点为 {blocking_path}"
                    ),
                    "expected_effect": (
                        "按根到叶顺序 show 阻塞祖先后，"
                        f"{target_id} 恢复可见，同一平面可重新判定为有效剖切"
                    ),
                }
            )

    kind_rank = {
        "hide_upper": 0,
        "lower_opacity": 1,
        "expand_ancestors": 2,
        "reposition_plane": 3,
    }
    suggestions.sort(
        key=lambda item: (
            -int(item["coverage"]),
            kind_rank.get(item["kind"], 9),
            str(item.get("target_id", "")),
        )
    )
    for index, suggestion in enumerate(suggestions, start=1):
        suggestion["id"] = f"S{index:02d}"
    return suggestions
