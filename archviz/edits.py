"""Material/light edit parsing and validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    E_EDIT_FORMAT,
    E_EDIT_LIGHT_INTENSITY_NEGATIVE,
    E_EDIT_LIGHT_NOT_FOUND,
    E_EDIT_MATERIAL_DIFFUSE_RANGE,
    E_EDIT_MATERIAL_NOT_FOUND,
    fail,
)
from .io import read_json
from .scene import Scene, color_temperature_rgb, validate_scene


@dataclass
class AppliedEdit:
    scene: Scene
    kind: str
    target_id: str
    affected_material_id: str | None
    affected_light_id: str | None
    payload: dict


def load_edit(path: str | Path) -> dict:
    raw = read_json(Path(path).resolve())
    if not isinstance(raw, dict):
        fail(E_EDIT_FORMAT, "$.edit", "Edit JSON root must be an object")
    return raw


def _finite_vector(value: Any, field: str, length: int) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        fail(E_EDIT_FORMAT, field, f"Expected a numeric {length}-vector")
    if array.shape != (length,) or not np.all(np.isfinite(array)):
        fail(E_EDIT_FORMAT, field, f"Expected a finite numeric {length}-vector")
    return array


def apply_edit(scene: Scene, edit: dict) -> AppliedEdit:
    edited = scene.clone()
    kind = edit.get("type")
    if not isinstance(kind, str):
        if "diffuse" in edit:
            kind = "material_diffuse"
        elif any(key in edit for key in ("intensity", "position", "color_temperature")):
            kind = "light"
        else:
            fail(E_EDIT_FORMAT, "$.edit.type", "Edit requires a supported type")
    kind = kind.lower()

    if kind in ("material", "material_diffuse", "set_material_diffuse"):
        material_id = edit.get("material_id", edit.get("material", edit.get("id")))
        if not isinstance(material_id, str) or not material_id:
            fail(E_EDIT_FORMAT, "$.edit.material_id", "Edit requires a material id")
        if material_id not in edited.materials:
            fail(
                E_EDIT_MATERIAL_NOT_FOUND,
                "$.edit.material_id",
                f"Edit references an unknown material: {material_id}",
                material_id,
            )
        if "diffuse" not in edit:
            fail(E_EDIT_FORMAT, "$.edit.diffuse", "Material edit requires diffuse")
        diffuse = _finite_vector(edit["diffuse"], "$.edit.diffuse", 3)
        if np.any(diffuse < 0.0) or np.any(diffuse > 1.0):
            fail(
                E_EDIT_MATERIAL_DIFFUSE_RANGE,
                "$.edit.diffuse",
                "Edited diffuse reflectance must be in [0, 1]",
                diffuse.tolist(),
            )
        material = edited.materials[material_id]
        material.diffuse = diffuse
        for key in ("metallic", "roughness", "ior"):
            if key in edit:
                setattr(material, key, float(edit[key]))
        validate_scene(edited)
        return AppliedEdit(
            scene=edited,
            kind="material_diffuse",
            target_id=material_id,
            affected_material_id=material_id,
            affected_light_id=None,
            payload=edit,
        )

    if kind in ("light", "light_move", "light_intensity", "set_light"):
        light_id = edit.get("light_id", edit.get("id"))
        if not isinstance(light_id, str) or not light_id:
            fail(E_EDIT_FORMAT, "$.edit.light_id", "Edit requires a light id")
        light_index = next(
            (index for index, light in enumerate(edited.lights) if light.id == light_id),
            None,
        )
        if light_index is None:
            fail(
                E_EDIT_LIGHT_NOT_FOUND,
                "$.edit.light_id",
                f"Edit references an unknown light: {light_id}",
                light_id,
            )
        light = edited.lights[light_index]
        if "position" in edit:
            light.position = _finite_vector(edit["position"], "$.edit.position", 3)
        if "size" in edit:
            size = _finite_vector(edit["size"], "$.edit.size", 2)
            if np.any(size < 0.0):
                fail(E_EDIT_FORMAT, "$.edit.size", "Light size must be non-negative")
            light.size = size
        if "normal" in edit:
            normal = _finite_vector(edit["normal"], "$.edit.normal", 3)
            length = float(np.linalg.norm(normal))
            if length < 1e-12:
                fail(E_EDIT_FORMAT, "$.edit.normal", "Light normal must be non-zero")
            light.normal = normal / length
        if "intensity" in edit:
            intensity = float(edit["intensity"])
            if not np.isfinite(intensity):
                fail(E_EDIT_FORMAT, "$.edit.intensity", "Intensity must be finite")
            if intensity < 0.0:
                fail(
                    E_EDIT_LIGHT_INTENSITY_NEGATIVE,
                    "$.edit.intensity",
                    "Edited light intensity must not be negative",
                    intensity,
                )
            light.intensity = intensity
        if "color_temperature" in edit or "temperature" in edit:
            light.color_temperature = float(
                edit.get("color_temperature", edit.get("temperature"))
            )
            light.rgb = color_temperature_rgb(light.color_temperature)
        validate_scene(edited)
        return AppliedEdit(
            scene=edited,
            kind="light",
            target_id=light_id,
            affected_material_id=None,
            affected_light_id=light_id,
            payload=edit,
        )

    fail(
        E_EDIT_FORMAT,
        "$.edit.type",
        f"Unsupported edit type: {kind!r}",
        kind,
    )
