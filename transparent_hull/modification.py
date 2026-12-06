"""Single-layer modification with dependency-scoped local recomposition."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .compositing import CompositeResult, composite_scene
from .errors import SceneValidationError
from .geometry import camera_rays, mesh_hit_mask
from .models import Layer, Scene
from .peeling import Fragment, FragmentTable, PeelResult, _layer_fragments
from .validation import validate_scene


@dataclass(frozen=True)
class ModificationPlan:
    layer_id: int
    changed_scene: Scene
    geometry_changed: bool
    ior_changed: bool
    repeeled_layers: tuple[int, ...]
    dependency_layers: tuple[int, ...]
    affected_mask: np.ndarray
    affected_pixel_count: int


@dataclass(frozen=True)
class LocalRecomposeResult:
    plan: ModificationPlan
    table: FragmentTable
    composite: CompositeResult
    baseline_table: FragmentTable


def serialize_fragment(f: Fragment) -> dict:
    return {
        "depth": f.depth,
        "layer_id": f.layer_id,
        "opacity": f.opacity,
        "kind": f.kind,
        "interface_id": f.interface_id,
        "source": f.source,
        "triangle_index": f.triangle_index,
        "sort_key": f.display_sort_key,
    }


def make_modification_plan(
    scene: Scene,
    baseline: PeelResult,
    *,
    layer_id: int,
    thickness_delta: float = 0.0,
    ior: float | None = None,
) -> ModificationPlan:
    if thickness_delta == 0.0 and ior is None:
        raise ValueError("modification must change thickness or ior")
    old_layer = scene.layer_by_id(layer_id)
    geometry_changed = float(thickness_delta) != 0.0
    ior_changed = ior is not None and float(ior) != old_layer.ior
    new_mesh = old_layer.mesh
    if geometry_changed:
        offset = np.array([0.0, 0.0, -float(thickness_delta)], dtype=np.float64)
        new_mesh = old_layer.mesh.moved(offset)
    new_ior = old_layer.ior if ior is None else float(ior)
    new_nominal = old_layer.nominal_thickness + float(thickness_delta)
    if new_nominal <= 0.0:
        raise SceneValidationError(
            "E_ATTR",
            "modified nominal thickness must remain positive",
            layer_id=layer_id,
            interface_id=old_layer.mesh.interface_id,
            attribute="nominal_thickness",
            value=new_nominal,
        )
    new_layer = Layer(
        layer_id=old_layer.layer_id,
        name=old_layer.name,
        opacity=old_layer.opacity,
        ior=new_ior,
        nominal_thickness=new_nominal,
        base_rgb=old_layer.base_rgb.copy(),
        mesh=new_mesh,
    )
    changed_scene = scene.replace_layer(new_layer)
    validate_scene(changed_scene)
    rays, _ = camera_rays(scene.camera)
    old_mask = mesh_hit_mask(scene.camera, old_layer.mesh, rays)
    new_mask = mesh_hit_mask(scene.camera, new_layer.mesh, rays)
    affected_mask = old_mask | new_mask
    dependency_layers = [layer_id]
    if geometry_changed and layer_id > 0:
        dependency_layers.insert(0, layer_id - 1)
    return ModificationPlan(
        layer_id=layer_id,
        changed_scene=changed_scene,
        geometry_changed=geometry_changed,
        ior_changed=ior_changed,
        repeeled_layers=(layer_id,),
        dependency_layers=tuple(sorted(set(int(x) for x in dependency_layers))),
        affected_mask=affected_mask,
        affected_pixel_count=int(affected_mask.sum()),
    )


def local_recompose(
    scene: Scene,
    baseline: PeelResult,
    baseline_composite: CompositeResult,
    plan: ModificationPlan,
) -> LocalRecomposeResult:
    """Re-peel only the modified layer; merge unchanged cached fragments.

    All non-modified coating fragments and the terminal substrate fragment are
    copied verbatim from the baseline fragment table. No unaffected layer is
    submitted to the ray/mesh intersector again.
    """
    changed_scene = plan.changed_scene
    changed_layer = changed_scene.layer_by_id(plan.layer_id)
    rays = baseline.rays
    width = baseline.table.width
    height = baseline.table.height
    pixels: list[tuple[Fragment, ...]] = []
    for v in range(height):
        for u in range(width):
            cached = baseline.table.at(u, v)
            if not plan.affected_mask[v, u]:
                pixels.append(cached)
                continue
            kept = tuple(
                f
                for f in cached
                if f.kind == "substrate" or f.layer_id != plan.layer_id
            )
            refreshed = tuple(
                _layer_fragments(
                    changed_layer, changed_scene.camera.position, rays[v, u]
                )
            )
            merged = tuple(sorted(kept + refreshed, key=lambda f: f.sort_key))
            pixels.append(merged)
    table = FragmentTable(
        width=width,
        height=height,
        pixels=tuple(pixels),
        layer_ids=baseline.table.layer_ids,
    )
    comp = composite_scene(
        changed_scene,
        table,
        pixel_mask=plan.affected_mask,
        base=baseline_composite,
    )
    return LocalRecomposeResult(
        plan=plan,
        table=table,
        composite=comp,
        baseline_table=baseline.table,
    )
