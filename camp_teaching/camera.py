from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from .util import normalize


@dataclass(frozen=True)
class Camera:
    camera_id: str
    position: np.ndarray
    target: np.ndarray
    up: np.ndarray
    fov_deg: float
    aspect: float
    reach_origin: np.ndarray
    arm_reach_m: float
    grip_reach_m: float

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Camera":
        student = data["student_pose"]
        return cls(
            camera_id=data["camera_id"],
            position=np.asarray(data["position"], dtype=np.float64),
            target=np.asarray(data["target"], dtype=np.float64),
            up=np.asarray(data.get("up", [0.0, 1.0, 0.0]), dtype=np.float64),
            fov_deg=float(data["fov_deg"]),
            aspect=float(data.get("aspect", 16.0 / 9.0)),
            reach_origin=np.asarray(student["reach_origin"], dtype=np.float64),
            arm_reach_m=float(student["arm_reach_m"]),
            grip_reach_m=float(student["grip_reach_m"]),
        )

    @property
    def forward(self) -> np.ndarray:
        return normalize(self.target - self.position)

    @property
    def right(self) -> np.ndarray:
        return normalize(np.cross(self.forward, self.up))

    @property
    def true_up(self) -> np.ndarray:
        return normalize(np.cross(self.right, self.forward))

    def point_in_fov(self, point: np.ndarray, epsilon: float = 1e-9) -> bool:
        delta = point - self.position
        distance = float(np.linalg.norm(delta))
        if distance <= 1e-15:
            return True
        direction = delta / distance
        forward = self.forward
        depth = float(np.dot(direction, forward))
        if depth <= epsilon:
            return False
        half_vertical = math.tan(math.radians(self.fov_deg) * 0.5)
        half_horizontal = half_vertical * self.aspect
        horizontal = float(np.dot(direction, self.right))
        vertical = float(np.dot(direction, self.true_up))
        return (
            abs(horizontal) <= depth * half_horizontal + epsilon
            and abs(vertical) <= depth * half_vertical + epsilon
        )
