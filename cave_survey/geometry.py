"""Camera / projection / mesh geometry helpers shared by all modules."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class Camera:
    """Pinhole camera with a forward-depth convention.

    World frame: X = main-passage advance, Y = cross-section horizontal,
    Z = up.  The camera looks along ``forward``; screen columns grow along
    ``right = normalize(cross(forward, world_up))`` and rows grow downward.
    Depth stored in buffers is the distance along ``forward`` (metres).
    """

    name: str
    station_id: str
    view_type: str  # "oblique" | "closeup"
    position: np.ndarray
    target: np.ndarray
    hfov_deg: float
    width: int
    height: int
    near: float = 0.05
    direction: str = "+X"
    seq: int = 0
    section_orientation: str = "cross-section in Y-Z plane; up=+Z; sweep along +X"

    def __post_init__(self) -> None:
        self.position = np.asarray(self.position, dtype=np.float64)
        self.target = np.asarray(self.target, dtype=np.float64)
        world_up = np.array([0.0, 0.0, 1.0])
        self.forward = self.target - self.position
        self.forward /= np.linalg.norm(self.forward)
        right = np.cross(self.forward, world_up)
        if np.linalg.norm(right) < 1e-9:
            right = np.array([0.0, 1.0, 0.0])
        self.right = right / np.linalg.norm(right)
        self.up = np.cross(self.right, self.forward)
        self.up /= np.linalg.norm(self.up)
        hfov = np.deg2rad(self.hfov_deg)
        self.fx = (self.width / 2.0) / np.tan(hfov / 2.0)
        self.fy = self.fx  # square pixels
        self.cx = (self.width - 1) / 2.0
        self.cy = (self.height - 1) / 2.0

    # -- coordinate transforms -------------------------------------------------

    def camera_coords(self, points: np.ndarray) -> np.ndarray:
        """Return (vx, vy, depth) arrays for world points of shape (..., 3)."""
        rel = points - self.position
        vx = rel @ self.right
        vy = rel @ self.up
        depth = rel @ self.forward
        return vx, vy, depth

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Project world points to pixel coordinates (x=column, y=row)."""
        vx, vy, depth = self.camera_coords(points)
        safe = np.where(depth > self.near, depth, np.nan)
        px = self.cx + self.fx * vx / safe
        py = self.cy - self.fy * vy / safe
        return np.stack([px, py], axis=-1), depth

    def pixel_ray_world(self, px: np.ndarray, py: np.ndarray) -> np.ndarray:
        """Unit-ish ray direction through pixel centres (not normalized)."""
        rx = (px - self.cx) / self.fx
        ry = (self.cy - py) / self.fy
        return self.forward[None, :] + self.right[None, :] * rx[..., None] + self.up[None, :] * ry[..., None]

    def to_spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "station_id": self.station_id,
            "view_type": self.view_type,
            "position": [float(v) for v in self.position],
            "target": [float(v) for v in self.target],
            "up": [0.0, 0.0, 1.0],
            "hfov_deg": float(self.hfov_deg),
            "width": int(self.width),
            "height": int(self.height),
            "near": float(self.near),
            "direction": self.direction,
            "seq": int(self.seq),
            "section_orientation": self.section_orientation,
            # Derived intrinsics are recorded so the projection is reproducible.
            "fx": float(self.fx),
            "fy": float(self.fy),
            "cx": float(self.cx),
            "cy": float(self.cy),
            "forward": [float(v) for v in self.forward],
            "right": [float(v) for v in self.right],
            "up_cam": [float(v) for v in self.up],
        }

    @classmethod
    def from_spec(cls, spec: dict[str, Any]) -> "Camera":
        return cls(
            name=spec["name"],
            station_id=spec["station_id"],
            view_type=spec["view_type"],
            position=spec["position"],
            target=spec["target"],
            hfov_deg=spec["hfov_deg"],
            width=spec["width"],
            height=spec["height"],
            near=spec.get("near", 0.05),
            direction=spec.get("direction", "+X"),
            seq=spec.get("seq", 0),
            section_orientation=spec.get("section_orientation", ""),
        )


def face_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Unit geometric normal per triangle (winding-dependent)."""
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    n = np.cross(v1 - v0, v2 - v0)
    lengths = np.linalg.norm(n, axis=1)
    n = n / np.maximum(lengths[:, None], 1e-12)
    return n


def triangle_world_areas(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    return 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)


def deterministic_rng(seed: int, salt: int = 0) -> np.random.Generator:
    """A fresh deterministic PCG64 generator for a labelled sub-stream."""
    return np.random.default_rng(np.random.PCG64(seed * 1_000_003 + salt * 97 + 17))


def save_npy(path: str, array: np.ndarray) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    np.save(path, np.asarray(array))


def save_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def encode_float_array(array: np.ndarray) -> str:
    """Base64 little-endian float32 encoding for the web API."""
    import base64

    return base64.b64encode(np.asarray(array, dtype="<f4").tobytes()).decode("ascii")


def decode_float_array(payload: str, shape: tuple[int, ...]) -> np.ndarray:
    import base64

    raw = base64.b64decode(payload)
    return np.frombuffer(raw, dtype="<f4").reshape(shape).astype(np.float64)


def encode_uint8_array(array: np.ndarray) -> str:
    import base64

    return base64.b64encode(np.asarray(array, dtype=np.uint8).tobytes()).decode("ascii")


def decode_uint8_array(payload: str, shape: tuple[int, ...]) -> np.ndarray:
    import base64

    return np.frombuffer(base64.b64decode(payload), dtype=np.uint8).reshape(shape)
