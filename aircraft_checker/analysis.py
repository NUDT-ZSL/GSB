"""Support-chain, connectivity-conflict, and maintenance reachability analysis."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .model import (
    AssemblyModel,
    Component,
    DisassemblyStep,
    FACE_NORMALS,
    Fastener,
    SupportContact,
    Vec3,
)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(value: Vec3) -> Vec3:
    length = math.sqrt(_dot(value, value))
    if length < 1e-12:
        return (0.0, 0.0, 0.0)
    return (value[0] / length, value[1] / length, value[2] / length)


def _rotate(rotation_deg: Vec3, value: Vec3) -> Vec3:
    roll, pitch, yaw = (math.radians(angle) for angle in rotation_deg)
    cos_r, sin_r = math.cos(roll), math.sin(roll)
    cos_p, sin_p = math.cos(pitch), math.sin(pitch)
    cos_y, sin_y = math.cos(yaw), math.sin(yaw)

    x1 = value[0]
    y1 = value[1] * cos_r - value[2] * sin_r
    z1 = value[1] * sin_r + value[2] * cos_r

    x2 = x1 * cos_p + z1 * sin_p
    y2 = y1
    z2 = -x1 * sin_p + z1 * cos_p

    x3 = x2 * cos_y - y2 * sin_y
    y3 = x2 * sin_y + y2 * cos_y
    z3 = z2
    return (x3, y3, z3)


def _angle_between(a: Vec3, b: Vec3) -> float:
    a_norm = _norm(a)
    b_norm = _norm(b)
    value = max(-1.0, min(1.0, _dot(a_norm, b_norm)))
    return math.degrees(math.acos(value))


def _face_world_normal(model: AssemblyModel, component_id: str, face: str) -> Vec3:
    local = FACE_NORMALS[face]
    return _norm(_rotate(model.components[component_id].pose.rotation_deg, local))


def _contact_geometry(
    model: AssemblyModel,
    contact: SupportContact,
) -> Dict[str, Any]:
    child_normal = _face_world_normal(model, contact.child_id, contact.child_face)
    parent_normal = _face_world_normal(model, contact.parent_id, contact.parent_face)
    gravity = _norm(model.gravity)
    inverse_gravity = (-gravity[0], -gravity[1], -gravity[2])

    child_alignment_deg = _angle_between(child_normal, gravity)
    parent_alignment_deg = _angle_between(parent_normal, inverse_gravity)
    face_opposition_deg = _angle_between(child_normal, parent_normal)
    tolerance = contact.tolerance_deg

    failures: List[str] = []
    if child_alignment_deg > tolerance + 1e-9:
        failures.append("CHILD_FACE_NOT_DOWN")
    if parent_alignment_deg > tolerance + 1e-9:
        failures.append("PARENT_FACE_NOT_UP")
    if abs(180.0 - face_opposition_deg) > tolerance + 1e-9:
        failures.append("FACES_NOT_OPPOSING")

    valid = not failures
    if valid:
        reason = "OK"
        cause = "NONE"
    elif failures == ["CHILD_FACE_NOT_DOWN"]:
        reason = "CHILD_CONTACT_FACE_TILTED"
        cause = "ASSEMBLY_POSE"
    elif failures == ["PARENT_FACE_NOT_UP"]:
        reason = "PARENT_CONTACT_FACE_TILTED"
        cause = "ASSEMBLY_POSE"
    elif failures == ["FACES_NOT_OPPOSING"]:
        reason = "CONTACT_FACES_NOT_OPPOSING"
        cause = "ASSEMBLY_POSE"
    else:
        reason = "CONTACT_NOT_LOAD_BEARING"
        cause = "ASSEMBLY_POSE"

    return {
        "valid": valid,
        "reason": reason,
        "cause": cause,
        "failures": failures,
        "tolerance_deg": tolerance,
        "child_face_world_normal": [round(item, 6) for item in child_normal],
        "parent_face_world_normal": [round(item, 6) for item in parent_normal],
        "child_alignment_deg": round(child_alignment_deg, 6),
        "parent_alignment_deg": round(parent_alignment_deg, 6),
        "face_opposition_deg": round(face_opposition_deg, 6),
    }


def _support_edge(
    model: AssemblyModel,
    component_id: str,
) -> Dict[str, Any]:
    component = model.components[component_id]
    parent_id = component.parent_id
    if parent_id is None:
        raise ValueError("root component has no support edge")

    contacts = model.support_by_child_parent.get((component_id, parent_id), ())
    if not contacts:
        return {
            "valid": False,
            "reason": "MISSING_SUPPORT_CONTACT",
            "cause": "MISSING_SUPPORT_RECORD",
            "contact": None,
            "attempted_contacts": [],
            "detail": "父件之间没有支撑接触记录",
        }

    candidates: List[Dict[str, Any]] = []
    valid_contact: Optional[SupportContact] = None
    for contact in contacts:
        geometry = _contact_geometry(model, contact)
        candidate = {
            "contact_id": contact.id,
            "child_face": contact.child_face,
            "parent_face": contact.parent_face,
            "geometry": geometry,
        }
        candidates.append(candidate)
        if geometry["valid"] and valid_contact is None:
            valid_contact = contact

    if valid_contact is not None:
        matching = next(
            item for item in candidates if item["contact_id"] == valid_contact.id
        )
        return {
            "valid": True,
            "reason": "OK",
            "cause": "NONE",
            "contact": valid_contact,
            "attempted_contacts": candidates,
            "detail": "接触面在姿态旋转后仍满足自下而上的受力方向",
            "geometry": matching["geometry"],
        }

    best = min(
        candidates,
        key=lambda item: max(
            item["geometry"]["child_alignment_deg"],
            item["geometry"]["parent_alignment_deg"],
            abs(180.0 - item["geometry"]["face_opposition_deg"]),
        ),
    )
    geometry = best["geometry"]
    return {
        "valid": False,
        "reason": geometry["reason"],
        "cause": geometry["cause"],
        "contact": next(
            item for item in contacts if item.id == best["contact_id"]
        ),
        "attempted_contacts": candidates,
        "detail": "已有支撑接触记录，但姿态旋转后接触面不再承担自下而上的载荷",
        "geometry": geometry,
    }


def _raw_component_entry(
    model: AssemblyModel,
    component_id: str,
    edge: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    model_component = component_id
    actual_parent_id = model.components[component_id].parent_id
    if edge is None:
        return {
            "component_id": model_component,
            "parent_id": actual_parent_id,
            "contact_id": None,
            "contact_faces": None,
            "edge_valid": True,
            "terminal": True,
        }
    contact: Optional[SupportContact] = edge.get("contact")
    parent_id = contact.parent_id if contact is not None else actual_parent_id
    return {
        "component_id": model_component,
        "parent_id": parent_id,
        "contact_id": contact.id if contact is not None else None,
        "contact_faces": (
            {"child": contact.child_face, "parent": contact.parent_face}
            if contact is not None
            else None
        ),
        "edge_valid": bool(edge["valid"]),
        "edge_reason": edge["reason"],
        "terminal": False,
    }


def _compute_support_results(
    model: AssemblyModel,
    selected_ids: Optional[Iterable[str]] = None,
    baseline: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    selected = set(selected_ids) if selected_ids is not None else None
    cache: Dict[str, Dict[str, Any]] = {}
    parent_id_cache: Dict[str, Optional[str]] = {}

    def evaluate(component_id: str) -> Dict[str, Any]:
        if component_id in cache:
            return cache[component_id]
        if selected is not None and component_id not in selected:
            if baseline is not None and component_id in baseline:
                result = dict(baseline[component_id])
                cache[component_id] = result
                return result

        component = model.components[component_id]
        parent_id_cache[component_id] = component.parent_id
        if component.parent_id is None:
            if component_id != model.root_id:
                result = {
                    "component_id": component_id,
                    "closed": False,
                    "chain": [],
                    "break": {
                        "component_id": component_id,
                        "parent_id": None,
                        "contact_id": None,
                        "contact_faces": None,
                        "reason": "NO_ROOT_PATH",
                        "cause": "PARENT_REFERENCE",
                        "detail": "部件没有父件且不是根舱段",
                    },
                }
            else:
                root_entry = {
                    "component_id": component_id,
                    "parent_id": None,
                    "contact_id": None,
                    "contact_faces": None,
                    "edge_valid": True,
                    "terminal": True,
                }
                result = {
                    "component_id": component_id,
                    "closed": True,
                    "chain": [root_entry],
                    "break": None,
                }
            cache[component_id] = result
            return result

        parent_id = component.parent_id
        if parent_id not in model.components:
            result = {
                "component_id": component_id,
                "closed": False,
                "chain": [],
                "break": {
                    "component_id": component_id,
                    "parent_id": parent_id,
                    "contact_id": None,
                    "contact_faces": None,
                    "reason": "PARENT_MISSING",
                    "cause": "PARENT_REFERENCE",
                    "detail": "父件编号不存在",
                },
            }
            cache[component_id] = result
            return result

        edge = _support_edge(model, component_id)
        parent_result = evaluate(parent_id)
        entry = _raw_component_entry(model, component_id, edge)
        chain = [entry] + list(parent_result["chain"])

        if not parent_result["closed"]:
            result = {
                "component_id": component_id,
                "closed": False,
                "chain": chain,
                "break": dict(parent_result["break"]),
                "local_edge_valid": bool(edge["valid"]),
                "local_edge_reason": edge["reason"],
            }
        elif not edge["valid"]:
            contact: Optional[SupportContact] = edge.get("contact")
            result = {
                "component_id": component_id,
                "closed": False,
                "chain": chain,
                "break": {
                    "component_id": component_id,
                    "parent_id": parent_id,
                    "contact_id": contact.id if contact is not None else None,
                    "contact_faces": (
                        {
                            "child": contact.child_face,
                            "parent": contact.parent_face,
                        }
                        if contact is not None
                        else None
                    ),
                    "reason": edge["reason"],
                    "cause": edge["cause"],
                    "detail": edge["detail"],
                    "geometry": edge.get("geometry"),
                },
            }
        else:
            result = {
                "component_id": component_id,
                "closed": True,
                "chain": chain,
                "break": None,
            }
        cache[component_id] = result
        return result

    if selected is None:
        scope = sorted(model.components)
    else:
        scope = sorted(selected)
    for component_id in scope:
        evaluate(component_id)
    return {component_id: cache[component_id] for component_id in scope}


def _dangling_entries(
    support_results: Mapping[str, Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    dangling: List[Dict[str, Any]] = []
    for component_id in sorted(support_results):
        result = support_results[component_id]
        if result["closed"]:
            continue
        break_info = result["break"]
        dangling.append(
            {
                "component_id": component_id,
                "disconnected_at": (
                    f"{break_info['component_id']}->{break_info['parent_id']}"
                    if break_info.get("parent_id") is not None
                    else break_info["component_id"]
                ),
                "broken_component_id": break_info["component_id"],
                "broken_parent_id": break_info.get("parent_id"),
                "reason": break_info["reason"],
                "cause": break_info["cause"],
                "support_contact_id": break_info.get("contact_id"),
                "contact_faces": break_info.get("contact_faces"),
                "detail": break_info.get("detail", ""),
                "action_hint": (
                    "补录支撑接触记录"
                    if break_info["reason"] == "MISSING_SUPPORT_CONTACT"
                    else "检查并调整装配姿态"
                ),
            }
        )
    return dangling


def _connectivity_conflicts(
    model: AssemblyModel,
    component_filter: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    selected = set(component_filter) if component_filter is not None else None
    conflicts: List[Dict[str, Any]] = []
    ancestors = {
        component_id: set(model.ancestor_ids_inclusive(component_id))
        for component_id in model.components
    }
    for pair, fasteners in sorted(model.fasteners_by_pair.items()):
        part_a, part_b = pair
        if selected is not None and part_a not in selected and part_b not in selected:
            continue
        if part_a in ancestors[part_b] or part_b in ancestors[part_a]:
            continue
        conflicts.append(
            {
                "component_pair": [part_a, part_b],
                "reason_code": "CROSS_BRANCH_CONNECTION",
                "support_path_a": model.parent_path(part_a),
                "support_path_b": model.parent_path(part_b),
                "fastener_ids": [fastener.id for fastener in fasteners],
                "fasteners": [
                    {
                        "id": fastener.id,
                        "part_a": fastener.part_a,
                        "part_b": fastener.part_b,
                        "face_a": fastener.face_a,
                        "face_b": fastener.face_b,
                        "note": fastener.note,
                    }
                    for fastener in fasteners
                ],
                "detail": "紧固件连接了不同支撑分支，连接方向与自下而上的支撑树不一致",
            }
        )
    return conflicts


def _reachability(
    model: AssemblyModel,
) -> Dict[str, Any]:
    removals: Dict[str, DisassemblyStep] = {}
    removal_order: List[Dict[str, Any]] = []
    for step in model.disassembly_order:
        if step.action != "remove":
            continue
        removal_order.append(
            {
                "step": step.step,
                "component_id": step.component_id,
                "requires_removed": list(step.requires_removed),
            }
        )
        removals.setdefault(step.component_id, step)

    by_component: Dict[str, Dict[str, Any]] = {}
    blocked: List[Dict[str, Any]] = []
    removed: List[Dict[str, Any]] = []
    accessible: List[str] = []

    for component_id in sorted(model.components):
        path = model.parent_path(component_id)
        removal = removals.get(component_id)
        if removal is not None:
            entry = {
                "component_id": component_id,
                "status": "removed",
                "reachable": None,
                "removal_step": removal.step,
                "blocking_source": None,
                "access_path": path,
                "detail": "该部件已在检修顺序中被拆除，不参与剩余部件可达性判定",
            }
            by_component[component_id] = entry
            removed.append(
                {
                    "component_id": component_id,
                    "removal_step": removal.step,
                }
            )
            continue

        removal_on_path = [
            (path_component_id, removals[path_component_id])
            for path_component_id in path[:-1]
            if path_component_id in removals
        ]
        if removal_on_path:
            blocker_id, blocker_step = removal_on_path[0]
            entry = {
                "component_id": component_id,
                "status": "blocked",
                "reachable": False,
                "blocking_source": {
                    "component_id": blocker_id,
                    "removal_step": blocker_step.step,
                    "disconnected_at": f"{blocker_id}->{component_id}",
                },
                "access_path": path,
                "detail": "沿父件检修通道存在已拆除中间件，目标部件不可达",
            }
            by_component[component_id] = entry
            blocked.append(
                {
                    "component_id": component_id,
                    "blocking_component_id": blocker_id,
                    "removal_step": blocker_step.step,
                    "access_path": path,
                }
            )
            continue

        entry = {
            "component_id": component_id,
            "status": "accessible",
            "reachable": True,
            "blocking_source": None,
            "access_path": path,
            "detail": "父件检修通道未被已拆件阻断",
        }
        by_component[component_id] = entry
        accessible.append(component_id)

    return {
        "removed_components": removed,
        "blocked_components": blocked,
        "accessible_components": accessible,
        "removal_order": removal_order,
        "by_component": by_component,
    }


def analyze_model(
    model: AssemblyModel,
    support_results: Optional[Mapping[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    if support_results is None:
        support_results = _compute_support_results(model)
    dangling = _dangling_entries(support_results)
    conflicts = _connectivity_conflicts(model)
    reachability = _reachability(model)
    closed_count = sum(1 for item in support_results.values() if item["closed"])
    return {
        "ok": True,
        "seed": model.seed,
        "root_id": model.root_id,
        "component_count": len(model.components),
        "summary": {
            "support_closed_count": closed_count,
            "dangling_count": len(dangling),
            "conflict_pair_count": len(conflicts),
            "conflict_fastener_count": sum(
                len(item["fastener_ids"]) for item in conflicts
            ),
            "blocked_reachability_count": len(reachability["blocked_components"]),
            "removed_count": len(reachability["removed_components"]),
        },
        "support": {
            "by_component": {
                component_id: support_results[component_id]
                for component_id in sorted(support_results)
            },
            "dangling": dangling,
        },
        "connectivity": {
            "conflicts": conflicts,
        },
        "reachability": reachability,
    }


def recompute_support_subset(
    model: AssemblyModel,
    component_ids: Iterable[str],
    baseline_support: Mapping[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    return _compute_support_results(
        model,
        selected_ids=component_ids,
        baseline=baseline_support,
    )


def detect_connectivity_conflicts(
    model: AssemblyModel,
    component_filter: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    return _connectivity_conflicts(model, component_filter)


def dangling_entries(
    support_results: Mapping[str, Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    return _dangling_entries(support_results)


def snapshot_from_analysis(analysis: Mapping[str, Any]) -> Dict[str, Any]:
    support_chains = {}
    for component_id, result in sorted(
        analysis["support"]["by_component"].items()
    ):
        break_info = result.get("break")
        support_chains[component_id] = {
            "closed": bool(result["closed"]),
            "break_component_id": (
                break_info.get("component_id") if break_info else None
            ),
            "break_parent_id": (
                break_info.get("parent_id") if break_info else None
            ),
            "break_reason": break_info.get("reason") if break_info else None,
            "break_contact_id": (
                break_info.get("contact_id") if break_info else None
            ),
        }

    dangling = [
        {
            "component_id": item["component_id"],
            "broken_component_id": item["broken_component_id"],
            "broken_parent_id": item["broken_parent_id"],
            "reason": item["reason"],
            "support_contact_id": item["support_contact_id"],
        }
        for item in analysis["support"]["dangling"]
    ]

    conflicts = [
        {
            "component_pair": item["component_pair"],
            "reason_code": item["reason_code"],
            "fastener_ids": item["fastener_ids"],
        }
        for item in analysis["connectivity"]["conflicts"]
    ]

    reachability = {}
    for component_id, item in sorted(
        analysis["reachability"]["by_component"].items()
    ):
        blocking = item.get("blocking_source")
        reachability[component_id] = {
            "status": item["status"],
            "reachable": item["reachable"],
            "blocking_component_id": (
                blocking.get("component_id") if blocking else None
            ),
            "removal_step": (
                blocking.get("removal_step")
                if blocking
                else item.get("removal_step")
            ),
        }

    return {
        "seed": analysis["seed"],
        "root_id": analysis["root_id"],
        "support_chains": support_chains,
        "dangling": dangling,
        "conflict_pairs": conflicts,
        "reachability": reachability,
    }


def snapshot_bytes(snapshot: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            snapshot,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def snapshot_digest(snapshot: Mapping[str, Any]) -> str:
    return hashlib.sha256(snapshot_bytes(snapshot)).hexdigest()


def compare_snapshots(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
) -> Dict[str, Any]:
    differences: List[Dict[str, Any]] = []

    left_support = left.get("support_chains", {})
    right_support = right.get("support_chains", {})
    for component_id in sorted(set(left_support) | set(right_support)):
        if left_support.get(component_id) != right_support.get(component_id):
            differences.append(
                {
                    "section": "support",
                    "component_id": component_id,
                    "left": left_support.get(component_id),
                    "right": right_support.get(component_id),
                }
            )

    left_dangling = {
        item["component_id"]: item for item in left.get("dangling", [])
    }
    right_dangling = {
        item["component_id"]: item for item in right.get("dangling", [])
    }
    for component_id in sorted(set(left_dangling) | set(right_dangling)):
        if left_dangling.get(component_id) != right_dangling.get(component_id):
            differences.append(
                {
                    "section": "dangling",
                    "component_id": component_id,
                    "left": left_dangling.get(component_id),
                    "right": right_dangling.get(component_id),
                }
            )

    left_conflicts = {
        tuple(item["component_pair"]): item for item in left.get("conflict_pairs", [])
    }
    right_conflicts = {
        tuple(item["component_pair"]): item for item in right.get("conflict_pairs", [])
    }
    for pair in sorted(set(left_conflicts) | set(right_conflicts)):
        if left_conflicts.get(pair) != right_conflicts.get(pair):
            differences.append(
                {
                    "section": "connectivity",
                    "component_pair": list(pair),
                    "left": left_conflicts.get(pair),
                    "right": right_conflicts.get(pair),
                }
            )

    left_reach = left.get("reachability", {})
    right_reach = right.get("reachability", {})
    for component_id in sorted(set(left_reach) | set(right_reach)):
        if left_reach.get(component_id) != right_reach.get(component_id):
            differences.append(
                {
                    "section": "reachability",
                    "component_id": component_id,
                    "left": left_reach.get(component_id),
                    "right": right_reach.get(component_id),
                }
            )

    return {
        "equal": not differences,
        "difference_count": len(differences),
        "differences": differences,
        "left_sha256": snapshot_digest(left),
        "right_sha256": snapshot_digest(right),
    }
