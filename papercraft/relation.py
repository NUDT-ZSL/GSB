from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import dump_json, write_csv
from .models import Plan

RELATION_FIELDS = [
    "connection_id",
    "connection_type",
    "face_a_index",
    "face_a_id",
    "face_b_index",
    "face_b_id",
    "crease_id",
    "crease_kind",
    "source_crease_endpoints",
    "edge_a",
    "edge_b",
    "endpoint_pairs",
    "angle_interval_deg",
    "angle_min_deg",
    "angle_max_deg",
    "target_angle_deg",
    "fold_sign",
    "note",
]


def build_relation_rows(plan: Plan) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for connection in plan.connections:
        crease = plan.crease_map.get(connection.crease_id) if connection.crease_id else None
        rows.append(
            {
                "connection_id": connection.id,
                "connection_type": connection.kind,
                "face_a_index": connection.face_a,
                "face_a_id": plan.faces[connection.face_a].id,
                "face_b_index": connection.face_b,
                "face_b_id": plan.faces[connection.face_b].id,
                "crease_id": connection.crease_id or "",
                "crease_kind": crease.kind if crease else ("boundary_pair" if connection.kind == "glue" else ""),
                "source_crease_endpoints": (
                    f"{crease.vertex_a}-{crease.vertex_b}" if crease else ""
                ),
                "edge_a": "|".join(connection.edge_a),
                "edge_b": "|".join(connection.edge_b),
                "endpoint_pairs": ";".join(f"{left}->{right}" for left, right in connection.endpoint_pairs),
                "angle_interval_deg": f"[{connection.angle_min:g}, {connection.angle_max:g}]",
                "angle_min_deg": connection.angle_min,
                "angle_max_deg": connection.angle_max,
                "target_angle_deg": connection.target_angle,
                "fold_sign": connection.fold_sign if connection.fold_sign is not None else "",
                "note": connection.note,
            }
        )
    return rows


def write_relation_table(plan: Plan, out_dir: str | Path) -> dict[str, Path]:
    out_path = Path(out_dir)
    rows = build_relation_rows(plan)
    csv_path = write_csv(out_path / "relation_table.csv", rows, RELATION_FIELDS)
    json_path = dump_json(out_path / "relation_table.json", {"plan_id": plan.plan_id, "rows": rows})
    return {"csv": csv_path, "json": json_path}
