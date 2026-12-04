from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .geometry import normalize_vector


@dataclass(frozen=True)
class Camera:
    frame_index: int
    name: str
    position: np.ndarray
    target: np.ndarray
    fov_y_deg: float
    width: int
    height: int
    near: float = 0.05
    far: float = 120.0
    focus_marker: str | None = None

    @classmethod
    def from_frame(
        cls,
        frame: dict[str, Any],
        sequence: dict[str, Any],
        image_width: int,
        image_height: int,
    ) -> "Camera":
        return cls(
            frame_index=int(frame["index"]),
            name=str(frame.get("name", f"frame_{int(frame['index']):03d}")),
            position=np.asarray(frame["position"], dtype=np.float64),
            target=np.asarray(frame["target"], dtype=np.float64),
            fov_y_deg=float(frame.get("fov_y_deg", sequence.get("default_fov_y_deg", 44.0))),
            width=int(frame.get("image_width", image_width)),
            height=int(frame.get("image_height", image_height)),
            near=float(frame.get("near", sequence.get("near", 0.05))),
            far=float(frame.get("far", sequence.get("far", 120.0))),
            focus_marker=frame.get("focus_marker"),
        )

    @property
    def fov_y_rad(self) -> float:
        return np.radians(self.fov_y_deg)

    @property
    def focal_px(self) -> float:
        return self.height / (2.0 * np.tan(self.fov_y_rad / 2.0))

    @property
    def forward(self) -> np.ndarray:
        return normalize_vector(self.target - self.position)

    @property
    def right(self) -> np.ndarray:
        right = np.cross(self.forward, np.array([0.0, 0.0, 1.0]))
        if np.linalg.norm(right) < 1e-10:
            right = np.cross(self.forward, np.array([0.0, 1.0, 0.0]))
        return normalize_vector(right)

    @property
    def up(self) -> np.ndarray:
        return normalize_vector(np.cross(self.right, self.forward))

    def view_coordinates(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        points = np.asarray(points, dtype=np.float64)
        relative = points - self.position
        depth = relative @ self.forward
        cam_x = relative @ self.right
        cam_y = relative @ self.up
        return cam_x, cam_y, depth

    def project_points(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return screen pixel coordinates (x right, y down) and view depth."""
        cam_x, cam_y, depth = self.view_coordinates(points)
        safe_depth = np.maximum(depth, 1e-8)
        scale = self.focal_px / safe_depth
        screen_x = self.width * 0.5 + cam_x * scale
        screen_y = self.height * 0.5 - cam_y * scale
        return np.stack([screen_x, screen_y], axis=-1), depth

    def view_depth_at(self, point: np.ndarray) -> float:
        _, _, depth = self.view_coordinates(np.asarray(point, dtype=np.float64)[None, :])
        return float(depth[0])

    def projection_scale_px_per_world(self, depth: float) -> float:
        return self.focal_px / max(float(depth), 1e-8)

    def projected_length(self, start: np.ndarray, delta: np.ndarray) -> float:
        """Project a world-space error vector and return its screen length in px."""
        start = np.asarray(start, dtype=np.float64)
        delta = np.asarray(delta, dtype=np.float64)
        p0, _ = self.project_points(start[None, :])
        p1, _ = self.project_points((start + delta)[None, :])
        return float(np.linalg.norm(p1[0] - p0[0]))
