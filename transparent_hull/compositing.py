"""Front-to-back opacity-weighted compositing driven by the fragment table."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .models import Layer, Scene
from .peeling import FragmentTable


@dataclass(frozen=True)
class CompositeResult:
    rgb: np.ndarray
    nominal_rgb: np.ndarray
    layer_contributions: np.ndarray
    nominal_layer_contributions: np.ndarray
    layer_thickness: np.ndarray
    layer_actual_tint: np.ndarray
    layer_nominal_tint: np.ndarray
    layer_presence: np.ndarray
    layer_prefix_transmittance: np.ndarray
    substrate_rgb: np.ndarray
    background_rgb: np.ndarray
    layer_ids: tuple[int, ...]


def _substrate_color(scene: Scene, u: int, v: int) -> np.ndarray:
    depth = float(scene.pit_depth[v, u])
    if depth <= 1e-6:
        return np.array([0.53, 0.59, 0.64], dtype=np.float64)
    frac = min(depth / max(max(p.depth_max_m for p in scene.pits), 1e-9), 1.0)
    hull = np.array([0.53, 0.59, 0.64], dtype=np.float64)
    rust = np.array([0.25, 0.095, 0.035], dtype=np.float64)
    return np.clip(hull * (1.0 - frac) + rust * frac, 0.0, 1.0)


def composite_scene(
    scene: Scene,
    table: FragmentTable,
    *,
    pixel_mask: np.ndarray | None = None,
    base: CompositeResult | None = None,
) -> CompositeResult:
    """Composite the supplied fragment table in strict its depth order.

    The actual tint uses the measured in-scene segment thickness. The nominal
    tint uses each layer's declared nominal thickness and is kept separate for
    independent color-reference auditing.
    """
    h, w = scene.camera.height, scene.camera.width
    layer_ids = tuple(layer.layer_id for layer in scene.layers)
    layer_index = {layer_id: i for i, layer_id in enumerate(layer_ids)}
    layers = {layer.layer_id: layer for layer in scene.layers}

    if base is not None:
        rgb = base.rgb.copy()
        nominal_rgb = base.nominal_rgb.copy()
        contrib = base.layer_contributions.copy()
        nominal_contrib = base.nominal_layer_contributions.copy()
        thickness = base.layer_thickness.copy()
        actual_tint = base.layer_actual_tint.copy()
        nominal_tint = base.layer_nominal_tint.copy()
        presence = base.layer_presence.copy()
        prefix_t = base.layer_prefix_transmittance.copy()
        substrate = base.substrate_rgb.copy()
    else:
        rgb = np.zeros((h, w, 3), dtype=np.float64)
        nominal_rgb = np.zeros((h, w, 3), dtype=np.float64)
        contrib = np.zeros((h, w, len(layer_ids), 3), dtype=np.float64)
        nominal_contrib = np.zeros_like(contrib)
        thickness = np.full((h, w, len(layer_ids)), np.nan, dtype=np.float64)
        actual_tint = np.zeros_like(contrib)
        nominal_tint = np.zeros_like(contrib)
        presence = np.zeros((h, w, len(layer_ids)), dtype=bool)
        prefix_t = np.ones((h, w, len(layer_ids)), dtype=np.float64)
        substrate = np.zeros((h, w, 3), dtype=np.float64)

    background = np.asarray(scene.camera.background_rgb, dtype=np.float64)
    if pixel_mask is None:
        target_pixels = ((v, u) for v in range(h) for u in range(w))
    else:
        mask = np.asarray(pixel_mask, dtype=bool)
        if mask.shape != (h, w):
            raise ValueError("pixel_mask must match camera dimensions")
        target_pixels = ((int(v), int(u)) for v, u in np.argwhere(mask))
    for v, u in target_pixels:
        contrib[v, u] = 0.0
        nominal_contrib[v, u] = 0.0
        thickness[v, u] = np.nan
        actual_tint[v, u] = 0.0
        nominal_tint[v, u] = 0.0
        presence[v, u] = False
        prefix_t[v, u] = 1.0
        substrate[v, u] = 0.0
        trans_actual = 1.0
        trans_nominal = 1.0
        out_actual = background[v, u].copy()
        out_nominal = background[v, u].copy()
        pixel_frags = table.at(u, v)
        for idx, frag in enumerate(pixel_frags):
            if frag.kind == "substrate":
                color = _substrate_color(scene, u, v)
                substrate[v, u] = color
                out_actual += trans_actual * color
                out_nominal += trans_nominal * color
                trans_actual = 0.0
                trans_nominal = 0.0
                break

            layer: Layer = layers[frag.layer_id]
            li = layer_index[frag.layer_id]
            next_depth = (
                pixel_frags[idx + 1].depth
                if idx + 1 < len(pixel_frags)
                else frag.depth
            )
            measured_thickness = max(0.0, float(next_depth - frag.depth))
            thickness[v, u, li] = measured_thickness
            presence[v, u, li] = True
            prefix_t[v, u, li] = trans_actual
            t_actual = scene.color_reference.tinted_color(
                measured_thickness, layer.ior, layer.base_rgb
            )
            t_nominal = scene.color_reference.tinted_color(
                layer.nominal_thickness, layer.ior, layer.base_rgb
            )
            actual_tint[v, u, li] = t_actual
            nominal_tint[v, u, li] = t_nominal
            ca = trans_actual * frag.opacity * t_actual
            cn = trans_nominal * frag.opacity * t_nominal
            contrib[v, u, li] = ca
            nominal_contrib[v, u, li] = cn
            out_actual += ca
            out_nominal += cn
            trans_actual *= 1.0 - frag.opacity
            trans_nominal *= 1.0 - frag.opacity
        rgb[v, u] = np.clip(out_actual, 0.0, 1.0)
        nominal_rgb[v, u] = np.clip(out_nominal, 0.0, 1.0)

    return CompositeResult(
        rgb=rgb,
        nominal_rgb=nominal_rgb,
        layer_contributions=contrib,
        nominal_layer_contributions=nominal_contrib,
        layer_thickness=thickness,
        layer_actual_tint=actual_tint,
        layer_nominal_tint=nominal_tint,
        layer_presence=presence,
        layer_prefix_transmittance=prefix_t,
        substrate_rgb=substrate,
        background_rgb=background,
        layer_ids=layer_ids,
    )


def rgb_to_u8(rgb: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(np.asarray(rgb, dtype=np.float64) * 255.0), 0, 255).astype(
        np.uint8
    )
