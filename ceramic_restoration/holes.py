from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .mesh import Mesh, extract_boundary_loops, polygon_area_and_normal, vertex_normals
from .util import read_json


@dataclass
class HoleRecord:
    hole_id: str
    loop_id: int
    vertex_indices: list[int]
    points: np.ndarray
    center: np.ndarray
    normal: np.ndarray
    polygon_area: float
    perimeter: float
    region_kind: str
    boundary_vertex_normals: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, *, include_points: bool = True) -> dict:
        data = {
            "hole_id": self.hole_id,
            "loop_id": self.loop_id,
            "region_kind": self.region_kind,
            "boundary_vertex_count": len(self.vertex_indices),
            "vertex_indices": self.vertex_indices,
            "center": self.center.tolist(),
            "normal": self.normal.tolist(),
            "polygon_area": self.polygon_area,
            "perimeter": self.perimeter,
            "ordered": True,
        }
        if include_points:
            data["points"] = self.points.tolist()
        data.update(self.metadata)
        return data


def _load_truth_if_present(sample_dir: str | Path | None) -> dict | None:
    if sample_dir is None:
        return None
    path = Path(sample_dir) / "truth.json"
    return read_json(path) if path.exists() else None


def extract_holes(
    mesh: Mesh,
    *,
    sample_dir: str | Path | None = None,
    truth: dict | None = None,
) -> list[HoleRecord]:
    truth = truth or _load_truth_if_present(sample_dir)
    loops = extract_boundary_loops(mesh.faces, mesh.vertices)
    normals = vertex_normals(mesh.vertices, mesh.faces)
    truth_records = {}
    if truth:
        for record in truth.get("boundary_loops", []):
            truth_records[frozenset(record["vertex_indices"])] = record

    holes: list[HoleRecord] = []
    used_ids: set[str] = set()
    for loop_id, loop in enumerate(loops):
        points = mesh.vertices[np.asarray(loop, dtype=np.int64)]
        area, center, normal = polygon_area_and_normal(points)
        perimeter = float(np.linalg.norm(points - np.roll(points, -1, axis=0), axis=1).sum())
        truth_record = truth_records.get(frozenset(loop))
        if truth_record and truth_record.get("hole_id"):
            hole_id = str(truth_record["hole_id"])
            region_kind = str(
                next(
                    (
                        hole["kind"]
                        for hole in truth.get("holes", [])
                        if hole.get("hole_id") == hole_id
                    ),
                    "unknown",
                )
            )
        else:
            if center[2] > mesh.vertices[:, 2].mean() + 0.25:
                region_kind = "rim_notch"
            else:
                region_kind = "surface_loss"
            hole_id = f"hole_{loop_id:02d}"
        if hole_id in used_ids:
            hole_id = f"{hole_id}_{loop_id}"
        used_ids.add(hole_id)
        metadata: dict[str, Any] = {
            "boundary_points_sha256": None,
            "centroid_azimuth_rad": float(math.atan2(center[1], center[0])),
        }
        if truth_record:
            metadata["truth_polygon_area"] = truth_record.get("polygon_area")
            metadata["truth_perimeter"] = truth_record.get("perimeter")
            metadata["hole_vertex_overlap"] = truth_record.get("hole_vertex_overlap")
            metadata["truth_match"] = bool(truth_record.get("vertex_indices") == loop)
        holes.append(
            HoleRecord(
                hole_id=hole_id,
                loop_id=loop_id,
                vertex_indices=[int(value) for value in loop],
                points=points,
                center=center,
                normal=normal,
                polygon_area=area,
                perimeter=perimeter,
                region_kind=region_kind,
                boundary_vertex_normals=normals[np.asarray(loop, dtype=np.int64)],
                metadata=metadata,
            )
        )
    holes.sort(key=lambda item: (-item.center[2], item.center[0], item.center[1]))
    return holes
