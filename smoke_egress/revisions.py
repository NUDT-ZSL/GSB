"""Construct revised scene configurations for requirement 7.

Two revision types are supported:

* ``smoke_exhaust`` — localized reduction of the deep-plume extinction field
  (simulates mechanical smoke exhaust); a new smoke version is minted and the
  changed grid nodes / cells are recorded for incremental invalidation;
* ``power_boost`` — change one light's power and synchronize its fixture patch
  exitance; a new light-config version is minted.
"""

from __future__ import annotations

import copy
import dataclasses
from pathlib import Path
from typing import Any

import numpy as np

from .generator import Scene, write_scene
from .smoke_field import SmokeField


def apply_smoke_exhaust(scene: Scene, *, scale: float = 0.30,
                       center: tuple[float, float] | None = None,
                       radii: tuple[float, float] = (2.6, 3.6),
                       label: str = "exhaust_deep_plume") -> tuple[Scene, dict[str, Any]]:
    """Multiply beta inside an elliptical region by ``scale``."""
    field = scene.field
    cx, cy = center or (scene.spec.lx, 6.2)
    rx, ry = radii
    xg, yg = np.meshgrid(field.xs, field.ys)
    mask = (((xg - cx) / rx) ** 2 + ((yg - cy) / ry) ** 2) <= 1.0
    new_beta = field.beta.copy()
    new_beta[mask] = new_beta[mask] * scale
    new_beta = np.clip(new_beta, 0.0, 2.0)

    params = copy.deepcopy(field.generator_params)
    params["revision"] = {
        "operation": label,
        "scale_in_region": scale,
        "region_center": [cx, cy],
        "region_radii": [rx, ry],
        "changed_nodes": int(np.sum(np.abs(new_beta - field.beta) > 1e-12)),
    }
    new_field = SmokeField(version="", seed=field.seed, xs=field.xs, ys=field.ys,
                          beta=new_beta, generator_params=params)
    new_version = new_field.version_id(revision=2)
    new_field.version = new_version
    versions = dict(scene.versions)
    versions["smoke_version"] = new_version
    versions["scene_version"] = "scene-v2-" + new_field.content_hash()[:8]
    new_scene = dataclasses.replace(scene, field=new_field, versions=versions)
    info = {
        "revision_type": "smoke_field",
        "operation": label,
        "old_smoke_version": scene.versions.get("smoke_version"),
        "new_smoke_version": new_version,
        "scale": scale,
        "region_center": [cx, cy],
        "region_radii": [rx, ry],
        "changed_nodes": int(params["revision"]["changed_nodes"]),
        "masked_nodes": int(mask.sum()),
        "mean_beta_before": float(field.beta.mean()),
        "mean_beta_after": float(new_beta.mean()),
    }
    return new_scene, info


def apply_power_revision(scene: Scene, light_id: str,
                         new_power_lm: float) -> tuple[Scene, dict[str, Any]]:
    from . import POWER_MAX_LM, POWER_MIN_LM

    if not (np.isfinite(new_power_lm)
            and POWER_MIN_LM <= float(new_power_lm) <= POWER_MAX_LM):
        from .errors import PowerError
        raise PowerError(
            f"修订功率 {new_power_lm} lm 越界，合法范围 [{POWER_MIN_LM}, {POWER_MAX_LM}] lm",
            details={"light_id": light_id, "value": new_power_lm})

    lights = copy.deepcopy(scene.lights)
    target = next((light for light in lights if light["light_id"] == light_id), None)
    if target is None:
        raise KeyError(f"light not found: {light_id}")
    old_power = float(target["power_lm"])
    target["power_lm"] = float(new_power_lm)
    fixture_id = target["fixture_patch_id"]
    area = float(target["fixture_area"])

    patches = list(scene.patches)
    for i, patch in enumerate(patches):
        if patch.patch_id == fixture_id:
            patches[i] = dataclasses.replace(
                patch, emission=float(new_power_lm / area))
            break

    versions = dict(scene.versions)
    new_scene = dataclasses.replace(scene, patches=patches, lights=lights,
                                     versions=versions)
    versions["light_config_version"] = new_scene.light_config_version()
    versions["scene_version"] = "scene-v2-" + versions["light_config_version"][-10:]
    info = {
        "revision_type": "light_power",
        "light_id": light_id,
        "old_light_config_version": scene.versions.get("light_config_version"),
        "new_light_config_version": versions["light_config_version"],
        "old_power_lm": old_power,
        "new_power_lm": float(new_power_lm),
        "delta_power_lm": float(new_power_lm - old_power),
        "fixture_patch_id": fixture_id,
        "fixture_area_m2": area,
    }
    return new_scene, info


def write_revised_scene(scene: Scene, directory: str | Path) -> Path:
    return write_scene(scene, directory)
