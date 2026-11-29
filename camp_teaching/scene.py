from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .camera import Camera
from .geometry import Hit, HeightField, TriangleMesh, ray_from_points
from .transforms import pose_matrix, transform_point, transform_points
from .util import normalize


CATEGORY_PRIORITY = {
    "tent_body": 0,
    "support_pole": 1,
    "campground_slope": 2,
    "tree_rock_obstacle": 3,
}


@dataclass
class SceneEntity:
    object_id: str
    object_kind: str
    category: str
    blocks_view: bool
    matrix: np.ndarray
    local_grip_points: np.ndarray
    mesh: TriangleMesh

    def world_grip_points(self) -> np.ndarray:
        if self.local_grip_points.size == 0:
            return self.local_grip_points.reshape(0, 3)
        return transform_points(self.local_grip_points, self.matrix)

    def world_point(self, local_point: Iterable[float]) -> np.ndarray:
        return transform_point(np.asarray(local_point, dtype=np.float64), self.matrix)


class Scene:
    def __init__(self, project: dict[str, Any]):
        self.ray_epsilon = float(project["thresholds"]["ray_epsilon"])
        self.terrain = HeightField(project["terrain"])
        self.entities: dict[str, SceneEntity] = {}
        self.equipment_ids: set[str] = set()
        self.obstacle_ids: set[str] = set()

        for item in project["equipment"]:
            self._add_entity(item, "equipment", item["equipment_id"])
            self.equipment_ids.add(item["equipment_id"])
        for item in project.get("obstacles", []):
            self._add_entity(item, "obstacle", item["obstacle_id"])
            self.obstacle_ids.add(item["obstacle_id"])

    def _add_entity(self, item: dict[str, Any], kind: str, object_id: str) -> None:
        vertices = np.asarray(item["mesh"]["vertices"], dtype=np.float64)
        triangles = np.asarray(item["mesh"]["triangles"], dtype=np.int64)
        matrix = pose_matrix(item.get("pose"))
        world_vertices = transform_points(vertices, matrix)
        mesh = TriangleMesh(world_vertices, triangles)
        category = item["category"]
        default_blocks = category in ("tent_body", "support_pole")
        grip_points = np.asarray(item.get("grip_points", []), dtype=np.float64)
        if grip_points.size == 0:
            grip_points = np.empty((0, 3), dtype=np.float64)
        self.entities[object_id] = SceneEntity(
            object_id=object_id,
            object_kind=kind,
            category=category,
            blocks_view=bool(item.get("blocks_view", default_blocks)),
            matrix=matrix,
            local_grip_points=grip_points,
            mesh=mesh,
        )

    @staticmethod
    def cameras_from_project(project: dict[str, Any]) -> dict[str, Camera]:
        return {camera["camera_id"]: Camera.from_dict(camera) for camera in project["cameras"]}

    def terrain_hit(
        self, origin: np.ndarray, direction: np.ndarray, t_max: float
    ) -> tuple[float, int] | None:
        return self.terrain.mesh.intersect(
            origin, direction, self.ray_epsilon, t_max, self.ray_epsilon
        )

    def first_blocker(
        self,
        origin: Iterable[float],
        target: Iterable[float],
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> Hit | None:
        origin_array = np.asarray(origin, dtype=np.float64)
        target_array = np.asarray(target, dtype=np.float64)
        direction, distance = ray_from_points(origin_array, target_array)
        lower = self.ray_epsilon if t_min is None else t_min
        upper = distance - self.ray_epsilon if t_max is None else t_max
        if upper <= lower:
            return None
        candidates: list[Hit] = []
        terrain_result = self.terrain_hit(origin_array, direction, upper)
        if terrain_result is not None and terrain_result[0] > lower:
            t, triangle_index = terrain_result
            candidates.append(
                Hit(
                    t=t,
                    point=tuple((origin_array + direction * t).tolist()),
                    category="campground_slope",
                    object_id="terrain",
                    object_kind="terrain",
                    triangle_index=triangle_index,
                )
            )
        for entity in self.entities.values():
            if not entity.blocks_view:
                continue
            result = entity.mesh.intersect(
                origin_array,
                direction,
                t_min=lower,
                t_max=upper,
                epsilon=self.ray_epsilon,
            )
            if result is None:
                continue
            t, triangle_index = result
            candidates.append(
                Hit(
                    t=t,
                    point=tuple((origin_array + direction * t).tolist()),
                    category=entity.category,
                    object_id=entity.object_id,
                    object_kind=entity.object_kind,
                    triangle_index=triangle_index,
                )
            )
        if not candidates:
            return None
        candidates.sort(
            key=lambda hit: (
                hit.t,
                CATEGORY_PRIORITY.get(hit.category, 99),
                hit.object_id,
            )
        )
        first = candidates[0]
        tied = [
            hit
            for hit in candidates
            if abs(hit.t - first.t) <= self.ray_epsilon
        ]
        tied.sort(
            key=lambda hit: (
                CATEGORY_PRIORITY.get(hit.category, 99),
                hit.object_id,
            )
        )
        return tied[0]

    def entity_hits_segment(
        self, entity: SceneEntity, origin: np.ndarray, target: np.ndarray
    ) -> bool:
        direction, distance = ray_from_points(origin, target)
        return entity.mesh.intersects_segment(
            origin, direction, distance - self.ray_epsilon, self.ray_epsilon
        )

    def query_from_camera(
        self, camera: Camera, target: Iterable[float]
    ) -> dict[str, Any]:
        target_array = np.asarray(target, dtype=np.float64)
        hit = self.first_blocker(camera.position, target_array)
        payload = {
            "camera_id": camera.camera_id,
            "origin": camera.position.tolist(),
            "target": target_array.tolist(),
            "target_in_fov": camera.point_in_fov(target_array),
            "first_blocker": None,
        }
        if hit is not None:
            blocker = hit.to_dict()
            distance = float(np.linalg.norm(target_array - camera.position))
            blocker["t"] = hit.t / distance
            blocker["distance_m"] = hit.t
            payload["first_blocker"] = blocker
        return payload

    def query_direction(
        self,
        camera: Camera,
        direction: Iterable[float],
        max_distance: float,
    ) -> dict[str, Any]:
        direction_array = normalize(np.asarray(direction, dtype=np.float64))
        target = camera.position + direction_array * max_distance
        hit = self.first_blocker(
            camera.position, target, t_min=self.ray_epsilon, t_max=max_distance
        )
        payload = {
            "camera_id": camera.camera_id,
            "origin": camera.position.tolist(),
            "direction": direction_array.tolist(),
            "max_distance_m": max_distance,
            "first_blocker": None,
        }
        if hit is not None:
            blocker = hit.to_dict()
            blocker["t"] = hit.t / max_distance
            blocker["distance_m"] = hit.t
            blocker["point"] = (camera.position + direction_array * hit.t).tolist()
            payload["first_blocker"] = blocker
        return payload
