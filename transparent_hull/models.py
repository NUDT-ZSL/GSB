"""Scene data structures. All optical/geometry attributes are explicit."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class ColorReference:
    """Analytic transparent spherical-shell thickness/color lookup table."""

    thickness_m: np.ndarray
    ior: np.ndarray
    transmission_rgb: np.ndarray
    shell_rgb: np.ndarray
    source: str = "sphere_shell_reference.csv"

    def _bilinear(self, table: np.ndarray, thickness: float, ior: float) -> np.ndarray:
        ts = np.asarray(self.thickness_m, dtype=np.float64)
        iors = np.asarray(self.ior, dtype=np.float64)
        if ts.ndim != 1 or iors.ndim != 1 or table.shape[:2] != (ts.size, iors.size):
            raise ValueError("color reference table shape mismatch")
        tc = float(np.clip(thickness, ts[0], ts[-1]))
        ic = float(np.clip(ior, iors[0], iors[-1]))
        ti = int(np.searchsorted(ts, tc, side="right") - 1)
        ii = int(np.searchsorted(iors, ic, side="right") - 1)
        ti = min(max(ti, 0), ts.size - 2)
        ii = min(max(ii, 0), iors.size - 2)
        t0, t1 = ts[ti], ts[ti + 1]
        i0, i1 = iors[ii], iors[ii + 1]
        wt = 0.0 if t1 == t0 else (tc - t0) / (t1 - t0)
        wi = 0.0 if i1 == i0 else (ic - i0) / (i1 - i0)
        c = table
        return (
            c[ti, ii] * (1 - wt) * (1 - wi)
            + c[ti + 1, ii] * wt * (1 - wi)
            + c[ti, ii + 1] * (1 - wt) * wi
            + c[ti + 1, ii + 1] * wt * wi
        )

    def transmission(self, thickness: float, ior: float) -> np.ndarray:
        return self._bilinear(self.transmission_rgb, thickness, ior)

    def shell_color(self, thickness: float, ior: float) -> np.ndarray:
        return self._bilinear(self.shell_rgb, thickness, ior)

    def tinted_color(
        self, thickness: float, ior: float, base_rgb: np.ndarray
    ) -> np.ndarray:
        shell = self.shell_color(thickness, ior)
        return np.clip(np.asarray(base_rgb, dtype=np.float64) * shell, 0.0, 1.0)


@dataclass(frozen=True)
class Camera:
    width: int
    height: int
    position: np.ndarray
    target: np.ndarray
    up: np.ndarray
    fov_y_deg: float
    background_rgb: np.ndarray = field(repr=False)

    @property
    def forward(self) -> np.ndarray:
        v = self.target - self.position
        return v / np.linalg.norm(v)

    @property
    def right(self) -> np.ndarray:
        # Camera basis: +u is image-right, +v is image-down.
        v = np.cross(self.up, self.forward)
        return v / np.linalg.norm(v)

    @property
    def camera_up(self) -> np.ndarray:
        v = np.cross(self.forward, self.right)
        return v / np.linalg.norm(v)

    @property
    def tan_half_y(self) -> float:
        return float(np.tan(np.deg2rad(self.fov_y_deg) * 0.5))

    @property
    def tan_half_x(self) -> float:
        return self.tan_half_y * (self.width / self.height)


@dataclass(frozen=True)
class InterfaceMesh:
    layer_id: int
    interface_id: str
    source: str
    vertices: np.ndarray
    triangles: np.ndarray

    def moved(self, offset: np.ndarray) -> "InterfaceMesh":
        return InterfaceMesh(
            layer_id=self.layer_id,
            interface_id=self.interface_id,
            source=self.source,
            vertices=np.asarray(self.vertices, dtype=np.float64)
            + np.asarray(offset, dtype=np.float64),
            triangles=self.triangles.copy(),
        )


@dataclass(frozen=True)
class Layer:
    layer_id: int
    name: str
    opacity: float
    ior: float
    nominal_thickness: float
    base_rgb: np.ndarray
    mesh: InterfaceMesh


@dataclass(frozen=True)
class Pit:
    pit_id: str
    center_u: float
    center_v: float
    radius_px: float
    depth_max_m: float
    max_layer_visible_expectation: int | None = None


@dataclass(frozen=True)
class ThicknessPoint:
    point_id: str
    cabin_id: str
    x: float
    y: float
    thickness_mm: float


@dataclass(frozen=True)
class Cabin:
    cabin_id: str
    position: np.ndarray


@dataclass(frozen=True)
class Scene:
    scene_id: str
    seed: int
    camera: Camera
    layers: tuple[Layer, ...]
    substrate: InterfaceMesh
    pit_depth: np.ndarray
    pits: tuple[Pit, ...]
    color_reference: ColorReference
    measurements: tuple[ThicknessPoint, ...]
    cabins: tuple[Cabin, ...]
    weld_image: np.ndarray
    panel_extent: tuple[float, float, float, float]
    source_dir: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def layer_by_id(self, layer_id: int) -> Layer:
        for layer in self.layers:
            if layer.layer_id == layer_id:
                return layer
        raise KeyError(f"unknown layer_id {layer_id}")

    def replace_layer(self, layer: Layer) -> "Scene":
        layers = tuple(layer if old.layer_id == layer.layer_id else old for old in self.layers)
        return Scene(
            scene_id=self.scene_id,
            seed=self.seed,
            camera=self.camera,
            layers=layers,
            substrate=self.substrate,
            pit_depth=self.pit_depth,
            pits=self.pits,
            color_reference=self.color_reference,
            measurements=self.measurements,
            cabins=self.cabins,
            weld_image=self.weld_image,
            panel_extent=self.panel_extent,
            source_dir=self.source_dir,
            metadata=self.metadata,
        )
