from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import Connection, Crease, Face, Plan, ValidationIssue, Vertex
from .validation import has_errors, validate_plan_data


class PlanValidationError(ValueError):
    def __init__(self, issues: list[ValidationIssue]):
        self.issues = issues
        super().__init__(f"Plan validation failed with {sum(i.severity == 'error' for i in issues)} error(s)")


def parse_plan(data: dict[str, Any], source_path: str | Path | None = None) -> Plan:
    issues = validate_plan_data(data)
    if has_errors(issues):
        raise PlanValidationError(issues)

    vertices = [Vertex(id=str(item["id"]), x=float(item["x"]), y=float(item["y"])) for item in data["vertices"]]
    faces = [
        Face(
            index=index,
            id=str(item.get("id", f"F_{index}")),
            vertex_ids=[str(vertex_id) for vertex_id in item["vertex_ids"]],
            color=str(item.get("color", "#d9d9d9")),
            texture=dict(item.get("texture") or {}),
        )
        for index, item in enumerate(data["faces"])
    ]
    creases = [
        Crease(
            id=str(item["id"]),
            vertex_a=str(item["vertex_a"]),
            vertex_b=str(item["vertex_b"]),
            face_a=item.get("face_a"),
            face_b=item.get("face_b"),
            connection_id=item.get("connection_id"),
            kind=str(item.get("kind", "fold")),
        )
        for item in data.get("creases", [])
    ]
    connections = [
        Connection(
            id=str(item["id"]),
            face_a=int(item["face_a"]),
            face_b=int(item["face_b"]),
            angle_min=float(item["angle_range"][0]),
            angle_max=float(item["angle_range"][1]),
            crease_id=item.get("crease_id"),
            kind=str(item.get("type", "hinge")),
            edge_a=[str(value) for value in item.get("edge_a", [])],
            edge_b=[str(value) for value in item.get("edge_b", [])],
            endpoint_pairs=[[str(left), str(right)] for left, right in item.get("endpoint_pairs", [])],
            target_angle=(float(item["target_angle"]) if item.get("target_angle") is not None else None),
            fold_sign=(int(item["fold_sign"]) if item.get("fold_sign") is not None else None),
            note=str(item.get("note", "")),
        )
        for item in data["connections"]
    ]
    return Plan(
        plan_id=str(data.get("plan_id", Path(source_path).stem if source_path else "unnamed")),
        vertices=vertices,
        faces=faces,
        creases=creases,
        connections=connections,
        ground_truth=dict(data.get("ground_truth") or {}),
        seed=data.get("seed"),
        source_path=str(source_path) if source_path else None,
        raw=data,
    )
