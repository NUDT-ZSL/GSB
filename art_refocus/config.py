"""Configuration loading and normalization."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .canonical import camera_fingerprint, focus_signature
from .io_utils import read_json


@dataclass(frozen=True)
class CameraConfig:
    raw: dict[str, Any]
    camera_id: str
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    k1: float
    k2: float
    p1: float
    p2: float
    fingerprint: str

    @property
    def intrinsics_matrix(self) -> np.ndarray:
        return np.array(
            [[self.fx, 0.0, self.cx], [0.0, self.fy, self.cy], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "width": self.width,
            "height": self.height,
            "fx": self.fx,
            "fy": self.fy,
            "cx": self.cx,
            "cy": self.cy,
            "k1": self.k1,
            "k2": self.k2,
            "p1": self.p1,
            "p2": self.p2,
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class FocusCandidate:
    id: str
    depth: float
    target_layer: int
    label: str = ""

    def as_dict(self) -> dict[str, Any]:
        result = {"id": self.id, "depth": self.depth, "target_layer": self.target_layer}
        if self.label:
            result["label"] = self.label
        return result


@dataclass(frozen=True)
class FocusConfig:
    candidates: tuple[FocusCandidate, ...]
    layer_depths: tuple[float, ...]
    layer_names: tuple[str, ...]
    signature: str


def _expect_number(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a number") from exc
    if not np.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def load_camera(path: str | Path) -> CameraConfig:
    raw = read_json(path)
    if not isinstance(raw, dict):
        raise ValueError("camera config must be a JSON object")
    image_size = raw.get("image_size")
    if isinstance(image_size, (list, tuple)) and len(image_size) >= 2:
        size_width, size_height = int(image_size[0]), int(image_size[1])
    else:
        size_width = size_height = 0
    width = int(raw.get("width", raw.get("image_width", size_width)))
    height = int(raw.get("height", raw.get("image_height", size_height)))
    if width <= 0 or height <= 0:
        raise ValueError("camera width and height must be positive")
    matrix = raw.get("K", raw.get("intrinsics"))
    if isinstance(matrix, (list, tuple)) and len(matrix) >= 2:
        matrix_fx = float(matrix[0][0]) if len(matrix[0]) >= 2 else None
        matrix_fy = float(matrix[1][1]) if len(matrix[1]) >= 2 else matrix_fx
        matrix_cx = float(matrix[0][2]) if len(matrix[0]) >= 3 else None
        matrix_cy = float(matrix[1][2]) if len(matrix[1]) >= 3 else None
    else:
        matrix_fx = matrix_fy = matrix_cx = matrix_cy = None
    fx_value = raw.get("fx", matrix_fx)
    fy_value = raw.get("fy", matrix_fy)
    cx_value = raw.get("cx", matrix_cx)
    cy_value = raw.get("cy", matrix_cy)
    if fx_value is None or fy_value is None or cx_value is None or cy_value is None:
        raise ValueError("camera config needs fx/fy/cx/cy or a 3x3 K matrix")
    camera = {
        "camera_id": str(raw.get("camera_id", raw.get("model", "inspection-camera"))),
        "width": width,
        "height": height,
        "fx": _expect_number(fx_value, "fx"),
        "fy": _expect_number(fy_value, "fy"),
        "cx": _expect_number(cx_value, "cx"),
        "cy": _expect_number(cy_value, "cy"),
        "k1": _expect_number(raw.get("k1", 0.0), "k1"),
        "k2": _expect_number(raw.get("k2", 0.0), "k2"),
        "p1": _expect_number(raw.get("p1", 0.0), "p1"),
        "p2": _expect_number(raw.get("p2", 0.0), "p2"),
    }
    fingerprint = camera_fingerprint(camera)
    return CameraConfig(raw=raw, fingerprint=fingerprint, **camera)


def load_focus_config(path: str | Path) -> FocusConfig:
    raw = read_json(path)
    if not isinstance(raw, dict):
        raise ValueError("focus config must be a JSON object")
    candidate_values = raw.get("candidates", raw.get("focus_candidates"))
    if not isinstance(candidate_values, list) or not candidate_values:
        raise ValueError("focus config must contain a non-empty candidates list")
    candidates: list[FocusCandidate] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(candidate_values):
        if not isinstance(item, dict):
            item = {"depth": item, "target_layer": index}
        candidate_id = str(item.get("id", f"focus_{index:03d}"))
        if candidate_id in seen_ids:
            raise ValueError(f"duplicate focus candidate id: {candidate_id}")
        seen_ids.add(candidate_id)
        depth = _expect_number(item.get("depth"), f"candidates[{index}].depth")
        target_layer = int(item.get("target_layer", index))
        if target_layer < 0:
            raise ValueError(f"candidates[{index}].target_layer must be non-negative")
        candidates.append(
            FocusCandidate(
                id=candidate_id,
                depth=depth,
                target_layer=target_layer,
                label=str(item.get("label", "")),
            )
        )
    depths = _read_depths(raw, candidates)
    names = tuple(str(name) for name in raw.get("layer_names", []))
    if not names:
        names = tuple(f"layer_{index:03d}" for index in range(len(depths)))
    if len(names) != len(depths):
        raise ValueError("layer_names length must match layer_depths length")
    for candidate in candidates:
        if candidate.target_layer >= len(depths):
            raise ValueError(
                f"focus candidate {candidate.id!r} target_layer exceeds {len(depths) - 1}"
            )
    normalized = [candidate.as_dict() for candidate in candidates]
    return FocusConfig(
        candidates=tuple(candidates),
        layer_depths=depths,
        layer_names=names,
        signature=focus_signature(normalized),
    )


def _read_depths(raw: dict[str, Any], candidates: list[FocusCandidate]) -> tuple[float, ...]:
    values = raw.get("layer_depths")
    if values is None:
        layers = raw.get("layers")
        if isinstance(layers, list):
            values = [
                layer.get("depth") if isinstance(layer, dict) else layer for layer in layers
            ]
        else:
            highest = max(candidate.target_layer for candidate in candidates)
            values = [0.2 + 0.3 * index for index in range(highest + 1)]
    if not isinstance(values, list) or not values:
        raise ValueError("focus config needs layer_depths")
    result = tuple(_expect_number(value, "layer_depths[]") for value in values)
    if len(result) != len(set(result)):
        raise ValueError("layer depths must be distinct")
    return result

