"""Data model for the organ hierarchy definition."""

from dataclasses import dataclass, field
from typing import Any

from .geometry import Triangle, Vec3


@dataclass
class OrganDef:
    id: str
    name: str
    parent: str | None
    bbox: tuple[Vec3, Vec3]
    mesh: list[Triangle]
    default_visible: bool = True
    default_opacity: float = 1.0
    aliases: list[str] = field(default_factory=list)

    def to_canonical(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "parent": self.parent,
            "bbox": [list(self.bbox[0]), list(self.bbox[1])],
            "mesh": [
                [list(vertex) for vertex in tri] for tri in self.mesh
            ],
            "default_visible": self.default_visible,
            "default_opacity": self.default_opacity,
        }


@dataclass
class Hierarchy:
    seed: int
    organs: dict[str, OrganDef]
    order: list[str]
    children: dict[str, list[str]]
    roots: list[str]
    viewpoint: Vec3
    sample_step: float
    conflict_threshold: float
    hierarchy_version: str
    source_path: str | None = None

    def ancestors(self, organ_id: str) -> list[str]:
        """Root-to-organ id chain (includes the organ itself)."""
        chain: list[str] = []
        current: str | None = organ_id
        seen: set[str] = set()
        while current is not None:
            if current in seen:
                break
            seen.add(current)
            chain.append(current)
            current = self.organs[current].parent
        chain.reverse()
        return chain

    def subtree(self, organ_id: str) -> list[str]:
        result: list[str] = []
        stack = [organ_id]
        while stack:
            current = stack.pop()
            result.append(current)
            stack.extend(self.children.get(current, []))
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "meta": {
                "viewpoint": list(self.viewpoint),
                "sample_step": self.sample_step,
                "conflict_threshold": self.conflict_threshold,
                "hierarchy_version": self.hierarchy_version,
            },
            "organs": [self.organs[oid].to_canonical() for oid in self.order],
        }
