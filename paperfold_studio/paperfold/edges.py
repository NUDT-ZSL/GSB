"""Requirement-4 connection-edge length preservation check."""

from __future__ import annotations

from typing import Any

import numpy as np

from .kinematics import FoldPose
from .topology import Topology


def check_connection_edges(
    topology: Topology,
    pose: FoldPose,
    *,
    rel_tol: float = 1e-6,
    abs_tol_mm: float = 1e-7,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    max_rel = 0.0

    for edge in topology.dataset["connection_edges"]:
        eid = str(edge["id"])
        v0 = str(edge["v0"])
        v1 = str(edge["v1"])
        p0 = pose.vertex_positions[v0]
        p1 = pose.vertex_positions[v1]
        folded_length = float(np.linalg.norm(p1 - p0))

        declared = edge.get("orig_length_mm")
        if declared is not None:
            original_length = float(declared)
        else:
            q0 = topology.vertex_xyz[v0]
            q1 = topology.vertex_xyz[v1]
            original_length = float(np.linalg.norm(q1 - q0))

        delta = folded_length - original_length
        relative = delta / original_length if original_length > 0 else 0.0
        within = abs(relative) <= rel_tol or abs(delta) <= abs_tol_mm
        max_rel = max(max_rel, abs(relative))
        record = {
            "edge_id": eid,
            "kind": edge.get("kind", "connection"),
            "referenced_facets": [str(ref) for ref in edge.get("facets", [])],
            "v0": v0,
            "v1": v1,
            "original_length_mm": original_length,
            "folded_length_mm": folded_length,
            "length_delta_mm": float(delta),
            "relative_elongation": float(relative),
            "within_inextensible_tolerance": bool(within),
        }
        records.append(record)
        if not within:
            violations.append(record)

    return {
        "ok": not violations,
        "edge_count": len(records),
        "violation_count": len(violations),
        "max_abs_relative_elongation": float(max_rel),
        "relative_tolerance": rel_tol,
        "abs_tolerance_mm": abs_tol_mm,
        "edges": records,
        "violations": violations,
    }
