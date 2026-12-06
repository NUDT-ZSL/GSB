from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ValidationIssue:
    code: str
    message: str
    element_type: str
    element_id: str | None = None
    severity: str = "error"
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "element_type": self.element_type,
            "element_id": self.element_id,
            "details": self.details,
        }


@dataclass
class Vertex:
    id: str
    x: float
    y: float


@dataclass
class Face:
    index: int
    id: str
    vertex_ids: list[str]
    color: str
    texture: dict[str, Any]


@dataclass
class Crease:
    id: str
    vertex_a: str
    vertex_b: str
    face_a: int | None
    face_b: int | None
    connection_id: str | None = None
    kind: str = "fold"


@dataclass
class Connection:
    id: str
    face_a: int
    face_b: int
    angle_min: float
    angle_max: float
    crease_id: str | None = None
    kind: str = "hinge"
    edge_a: list[str] = field(default_factory=list)
    edge_b: list[str] = field(default_factory=list)
    endpoint_pairs: list[list[str]] = field(default_factory=list)
    target_angle: float | None = None
    fold_sign: int | None = None
    note: str = ""


@dataclass
class Plan:
    plan_id: str
    vertices: list[Vertex]
    faces: list[Face]
    creases: list[Crease]
    connections: list[Connection]
    ground_truth: dict[str, Any] = field(default_factory=dict)
    seed: int | None = None
    source_path: str | None = None
    raw: dict[str, Any] | None = None

    @property
    def vertex_map(self) -> dict[str, Vertex]:
        return {vertex.id: vertex for vertex in self.vertices}

    @property
    def face_map(self) -> dict[str, Face]:
        return {face.id: face for face in self.faces}

    @property
    def crease_map(self) -> dict[str, Crease]:
        return {crease.id: crease for crease in self.creases}

    def face_id_by_index(self, index: int) -> str:
        return self.faces[index].id
