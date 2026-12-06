"""Fail-closed scene validation with E_GEOM / E_ATTR diagnostics."""

from __future__ import annotations

import numpy as np

from .errors import SceneValidationError
from .geometry import validate_mesh
from .models import Scene


def _validate_layer_attributes(scene: Scene) -> None:
    ids: set[int] = set()
    for layer in scene.layers:
        if layer.layer_id in ids:
            raise SceneValidationError(
                "E_ATTR",
                "duplicate coating layer id",
                layer_id=layer.layer_id,
                interface_id=layer.mesh.interface_id,
                source=layer.mesh.source,
            )
        ids.add(layer.layer_id)
        checks = {
            "opacity": (layer.opacity, 0.0, 1.0),
            "ior": (layer.ior, 1.0, 10.0),
            "nominal_thickness": (layer.nominal_thickness, 0.0, 1.0),
        }
        for attr, (value, lo, hi) in checks.items():
            if not np.isfinite(value) or value < lo or value > hi:
                raise SceneValidationError(
                    "E_ATTR",
                    f"{attr} out of bounds",
                    layer_id=layer.layer_id,
                    interface_id=layer.mesh.interface_id,
                    source=layer.mesh.source,
                    attribute=attr,
                    value=float(value),
                    bounds=[lo, hi],
                )
        base = np.asarray(layer.base_rgb, dtype=np.float64)
        if base.shape != (3,) or not np.all(np.isfinite(base)) or np.any(base < 0.0) or np.any(base > 1.0):
            raise SceneValidationError(
                "E_ATTR",
                "layer base color must be finite RGB in [0,1]",
                layer_id=layer.layer_id,
                interface_id=layer.mesh.interface_id,
                source=layer.mesh.source,
                attribute="base_rgb",
            )
        if layer.mesh.layer_id != layer.layer_id:
            raise SceneValidationError(
                "E_ATTR",
                "mesh.layer_id does not match owning layer",
                layer_id=layer.layer_id,
                interface_id=layer.mesh.interface_id,
                source=layer.mesh.source,
            )


def _validate_measurements(scene: Scene) -> None:
    cabin_ids: set[str] = set()
    cabin_positions: dict[str, np.ndarray] = {}
    for cabin in scene.cabins:
        if cabin.cabin_id in cabin_ids:
            old = cabin_positions[cabin.cabin_id]
            if not np.allclose(old, cabin.position, rtol=0.0, atol=0.0):
                raise SceneValidationError(
                    "E_ATTR",
                    "cabin id is associated with conflicting positions",
                    cabin_id=cabin.cabin_id,
                    existing_position=[float(x) for x in old],
                    conflicting_position=[float(x) for x in cabin.position],
                )
        cabin_ids.add(cabin.cabin_id)
        cabin_positions[cabin.cabin_id] = np.asarray(cabin.position, dtype=np.float64)

    seen_points: dict[str, str] = {}
    for point in scene.measurements:
        if point.point_id in seen_points:
            raise SceneValidationError(
                "E_ATTR",
                "duplicate thickness point id with conflicting record",
                point_id=point.point_id,
                first_cabin_id=seen_points[point.point_id],
                second_cabin_id=point.cabin_id,
            )
        seen_points[point.point_id] = point.cabin_id
        if point.cabin_id not in cabin_ids:
            raise SceneValidationError(
                "E_ATTR",
                "thickness point references unknown cabin id",
                point_id=point.point_id,
                cabin_id=point.cabin_id,
            )


def validate_scene(scene: Scene) -> None:
    for layer in scene.layers:
        validate_mesh(layer.mesh)
    validate_mesh(scene.substrate)
    _validate_layer_attributes(scene)
    pit = np.asarray(scene.pit_depth, dtype=np.float64)
    if pit.shape != (scene.camera.height, scene.camera.width):
        raise SceneValidationError(
            "E_GEOM",
            "pit depth field dimensions do not match camera image",
            shape=list(pit.shape),
            expected=[scene.camera.height, scene.camera.width],
        )
    if not np.all(np.isfinite(pit)):
        raise SceneValidationError("E_ATTR", "pit depth field contains non-finite values")
    pit_ids: set[str] = set()
    for p in scene.pits:
        if p.pit_id in pit_ids:
            raise SceneValidationError(
                "E_ATTR", "duplicate pit id", pit_id=p.pit_id
            )
        pit_ids.add(p.pit_id)
        if not np.isfinite(p.center_u) or not np.isfinite(p.center_v):
            raise SceneValidationError(
                "E_ATTR", "pit center is not finite", pit_id=p.pit_id
            )
        if not np.isfinite(p.radius_px) or p.radius_px <= 0:
            raise SceneValidationError(
                "E_ATTR", "pit radius must be positive and finite", pit_id=p.pit_id
            )
    _validate_measurements(scene)
