from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .geometry import normalize


@dataclass
class Scene:
    data: dict[str, Any]
    materials: dict[str, dict[str, Any]] = field(default_factory=dict)
    material_names: list[str] = field(default_factory=list)
    material_index: dict[str, int] = field(default_factory=dict)
    lights: list[dict[str, Any]] = field(default_factory=list)
    cameras: list[dict[str, Any]] = field(default_factory=list)
    primitives: list[dict[str, Any]] = field(default_factory=list)
    caustic_families: list[dict[str, Any]] = field(default_factory=list)
    triangles: np.ndarray = field(default_factory=lambda: np.zeros((0, 3, 3)))
    tri_material: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))
    tri_emission: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    tri_surface: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))
    heightfields: list[dict[str, Any]] = field(default_factory=list)
    heightfield_material: list[int] = field(default_factory=list)
    heightfield_surface: list[int] = field(default_factory=list)
    sphere_emitters: list[dict[str, Any]] = field(default_factory=list)
    surface_registry: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Scene":
        scene = cls(data=data)
        scene.materials = dict(data.get("materials", {}))
        scene.material_names = list(scene.materials.keys())
        scene.material_index = {name: idx for idx, name in enumerate(scene.material_names)}
        scene.lights = list(data.get("lights", []))
        scene.cameras = list(data.get("cameras", []))
        scene.primitives = list(data.get("primitives", []))
        scene.caustic_families = list(data.get("caustic_families", []))
        scene._build_geometry()
        return scene

    def _register_surface(self, surface_id: str, kind: str, **extra: Any) -> int:
        index = len(self.surface_registry)
        self.surface_registry.append({"index": index, "id": surface_id, "kind": kind, **extra})
        return index

    def _append_triangles(
        self,
        triangles: np.ndarray,
        material_name: str | None,
        surface_index: int,
        emission: np.ndarray | None = None,
    ) -> None:
        triangles = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
        count = len(triangles)
        if count == 0:
            return
        self.triangles = np.concatenate([self.triangles, triangles], axis=0) if len(self.triangles) else triangles
        mat_idx = self.material_index.get(material_name, -1) if material_name is not None else -1
        self.tri_material = np.concatenate([self.tri_material, np.full(count, mat_idx, dtype=int)])
        if emission is None:
            emission_array = np.zeros((count, 3), dtype=float)
        else:
            emission_array = np.repeat(np.asarray(emission, dtype=float)[None, :], count, axis=0)
        self.tri_emission = np.concatenate([self.tri_emission, emission_array], axis=0)
        self.tri_surface = np.concatenate([self.tri_surface, np.full(count, surface_index, dtype=int)])

    def _build_geometry(self) -> None:
        for primitive in self.primitives:
            pid = str(primitive["id"])
            kind = primitive["kind"]
            mat_name = primitive.get("material")
            surface_index = self._register_surface(pid, kind, primitive=primitive)
            if kind == "triangle_mesh":
                tris = np.asarray(primitive["triangles"], dtype=float)
                self._append_triangles(tris, mat_name, surface_index)
            elif kind == "quad":
                vertices = np.asarray(primitive["vertices"], dtype=float)
                if vertices.shape != (4, 3):
                    raise ValueError(f"quad 基元 {pid} 需要 4 个三维顶点")
                tris = np.stack(
                    [vertices[[0, 1, 2]], vertices[[0, 2, 3]]], axis=0
                )
                self._append_triangles(tris, mat_name, surface_index)
            elif kind == "heightfield":
                heights = np.asarray(primitive["heights"], dtype=float)
                if heights.ndim != 2:
                    raise ValueError(f"heightfield 基元 {pid} 的 heights 必须是二维数组")
                xmin, ymin, xmax, ymax = map(float, primitive["bounds"])
                ny, nx = heights.shape
                dx = (xmax - xmin) / (nx - 1)
                dy = (ymax - ymin) / (ny - 1)
                grad_y, grad_x = np.gradient(heights, dy, dx)
                hf = dict(primitive)
                hf["grad_x"] = grad_x
                hf["grad_y"] = grad_y
                self.heightfields.append(hf)
                self.heightfield_material.append(self.material_index.get(mat_name, -1))
                self.heightfield_surface.append(surface_index)
            elif kind == "sphere":
                center = np.asarray(primitive["center"], dtype=float)
                radius = float(primitive["radius"])
                self.sphere_emitters.append(
                    {
                        "center": center,
                        "radius": radius,
                        "emission": np.zeros(3),
                        "surface_id": surface_index,
                        "id": pid,
                    }
                )

        for light in self.lights:
            lid = str(light["id"])
            if light["type"] == "area":
                center = np.asarray(light["position"], dtype=float)
                half_u = np.asarray(light["half_u"], dtype=float)
                half_v = np.asarray(light["half_v"], dtype=float)
                corners = np.stack(
                    [
                        center - half_u - half_v,
                        center + half_u - half_v,
                        center + half_u + half_v,
                        center - half_u + half_v,
                    ],
                    axis=0,
                )
                surface_index = self._register_surface(lid, "area_light", light=light)
                tris = np.stack([corners[[0, 1, 2]], corners[[0, 2, 3]]], axis=0)
                self._append_triangles(tris, None, surface_index, emission=light.get("radiance", [1.0, 1.0, 1.0]))
            elif light["type"] == "sphere":
                center = np.asarray(light["position"], dtype=float)
                radius = float(light["radius"])
                surface_index = self._register_surface(lid, "sphere_light", light=light)
                self.sphere_emitters.append(
                    {
                        "center": center,
                        "radius": radius,
                        "emission": np.asarray(light.get("radiance", [1.0, 1.0, 1.0]), dtype=float),
                        "surface_id": surface_index,
                        "id": lid,
                    }
                )

    def material(self, index: int) -> dict[str, Any]:
        if 0 <= index < len(self.material_names):
            return self.materials[self.material_names[index]]
        return {}

    def primitive_by_id(self, primitive_id: str) -> dict[str, Any] | None:
        for primitive in self.primitives:
            if str(primitive["id"]) == primitive_id:
                return primitive
        return None

    def light_by_id(self, light_id: str) -> dict[str, Any] | None:
        for light in self.lights:
            if str(light["id"]) == light_id:
                return light
        return None

    def water_normal_field(self, primitive_id: str = "water_surface") -> np.ndarray | None:
        hf = next((item for item in self.heightfields if item["id"] == primitive_id), None)
        if hf is None:
            return None
        grad_x = np.asarray(hf["grad_x"])
        grad_y = np.asarray(hf["grad_y"])
        normals = normalize(np.stack([-grad_x, -grad_y, np.ones_like(grad_x)], axis=-1))
        return normals

    def primitive_manifest(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for index, primitive in enumerate(self.primitives):
            pid = str(primitive["id"])
            row = {
                "order": index,
                "id": pid,
                "kind": primitive["kind"],
                "material": primitive.get("material"),
                "metadata": primitive.get("metadata", {}),
            }
            if primitive["kind"] == "triangle_mesh":
                tris = np.asarray(primitive["triangles"], dtype=float)
                row["triangle_count"] = int(len(tris))
                row["vertex_count"] = int(len(tris) * 3)
                row["bounds"] = [float(v) for v in np.min(tris.reshape(-1, 3), axis=0)] + [
                    float(v) for v in np.max(tris.reshape(-1, 3), axis=0)
                ]
            elif primitive["kind"] == "quad":
                vertices = np.asarray(primitive["vertices"], dtype=float)
                row["triangle_count"] = 2
                row["bounds"] = [float(v) for v in np.min(vertices, axis=0)] + [
                    float(v) for v in np.max(vertices, axis=0)
                ]
            elif primitive["kind"] == "heightfield":
                heights = np.asarray(primitive["heights"], dtype=float)
                row["grid"] = [int(heights.shape[1]), int(heights.shape[0])]
                row["bounds"] = list(map(float, primitive["bounds"]))
                row["height_min"] = float(heights.min())
                row["height_max"] = float(heights.max())
                normals = self.water_normal_field(pid)
                if normals is not None:
                    row["normal_rms"] = float(np.sqrt(np.mean(np.sum((normals[..., :2]) ** 2, axis=-1))))
            elif primitive["kind"] == "sphere":
                row["radius"] = float(primitive["radius"])
                row["position"] = [float(v) for v in primitive["center"]]
            rows.append(row)

        for light in self.lights:
            rows.append(
                {
                    "order": len(rows),
                    "id": str(light["id"]),
                    "kind": f"light_{light['type']}",
                    "material": None,
                    "metadata": {"light": True},
                    "position": [float(v) for v in light["position"]],
                    "power_weight": float(light.get("power_weight", 1.0)),
                }
            )
        return rows
