"""Corrosion-pit visibility derived only from the peeled fragment table."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .models import Scene
from .peeling import FragmentTable


@dataclass(frozen=True)
class PitVisibility:
    pit_ids: tuple[str, ...]
    layer_ids: tuple[int, ...]
    pit_masks: np.ndarray
    visible_masks: np.ndarray
    covered_masks: np.ndarray
    full_visible_mask: np.ndarray
    full_transmittance: np.ndarray
    visibility_by_pit_layer: dict[str, dict[int, dict]]
    pit_summary: dict[str, dict]
    regions: tuple[dict, ...]
    pit_id_map: np.ndarray


def _pixel_prefix_visibility(
    table: FragmentTable,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    h, w = table.height, table.width
    layer_index = {layer_id: i for i, layer_id in enumerate(table.layer_ids)}
    prefix = np.ones((h, w, len(layer_index)), dtype=np.float64)
    presence = np.zeros((h, w, len(layer_index)), dtype=bool)
    full_t = np.ones((h, w), dtype=np.float64)
    substrate_present = np.zeros((h, w), dtype=bool)
    for p, (v, u) in enumerate(
        (v, u) for v in range(h) for u in range(w)
    ):
        trans = 1.0
        for frag in table.pixels[p]:
            if frag.kind == "substrate":
                full_t[v, u] = trans
                substrate_present[v, u] = True
                break
            li = layer_index[frag.layer_id]
            presence[v, u, li] = True
            trans *= 1.0 - frag.opacity
            prefix[v, u, li] = trans
        else:
            full_t[v, u] = trans
    return prefix, presence, full_t, substrate_present


def _pit_mask(scene: Scene, pit) -> np.ndarray:
    yy, xx = np.mgrid[0 : scene.camera.height, 0 : scene.camera.width]
    r2 = (xx - pit.center_u) ** 2 + (yy - pit.center_v) ** 2
    return (r2 <= pit.radius_px**2) & (scene.pit_depth > 1e-6)


def evaluate_pit_visibility(
    scene: Scene, table: FragmentTable, *, transmittance_threshold: float = 0.05
) -> PitVisibility:
    h, w = scene.camera.height, scene.camera.width
    prefix, presence, full_t, substrate_present = _pixel_prefix_visibility(table)
    pit_masks = np.zeros((len(scene.pits), h, w), dtype=bool)
    visible = np.zeros((len(scene.pits), len(table.layer_ids), h, w), dtype=bool)
    covered = np.zeros_like(visible)
    full_visible = np.zeros((len(scene.pits), h, w), dtype=bool)
    pit_id_map = np.full((h, w), -1, dtype=np.int64)
    summary: dict[str, dict] = {}
    by_layer: dict[str, dict[int, dict]] = {}
    regions: list[dict] = []

    for pi, pit in enumerate(scene.pits):
        mask = _pit_mask(scene, pit)
        pit_masks[pi] = mask
        pit_id_map[mask] = pi
        pit_count = int(mask.sum())
        layer_info: dict[int, dict] = {}
        for li, layer_id in enumerate(table.layer_ids):
            cm = mask & presence[:, :, li] & substrate_present
            vm = cm & (prefix[:, :, li] > transmittance_threshold)
            covered[pi, li] = cm
            visible[pi, li] = vm
            count = int(vm.sum())
            layer_info[layer_id] = {
                "pit_pixel_count": pit_count,
                "covered_pixel_count": int(cm.sum()),
                "covered_fraction": (
                    float(cm.sum() / pit_count) if pit_count else 0.0
                ),
                "visible_pixel_count": count,
                "visible_fraction": float(count / pit_count) if pit_count else 0.0,
                "visible_fraction_covered": (
                    float(count / int(cm.sum())) if int(cm.sum()) else 0.0
                ),
                "visible": bool(count > 0),
            }
        fm = mask & substrate_present & (full_t > transmittance_threshold)
        full_visible[pi] = fm

        visible_layers = [lid for lid, info in layer_info.items() if info["visible"]]
        deepest = max(visible_layers) if visible_layers else -1
        fully_occluded = int(fm.sum()) == 0
        first_zero_layer = next(
            (lid for lid in table.layer_ids if layer_info[lid]["visible_pixel_count"] == 0),
            None,
        )
        ys, xs = np.nonzero(mask)
        bbox = None
        if xs.size:
            bbox = {
                "u_min": int(xs.min()),
                "v_min": int(ys.min()),
                "u_max": int(xs.max()),
                "v_max": int(ys.max()),
            }
        summary[pit.pit_id] = {
            "pit_id": pit.pit_id,
            "center_u": float(pit.center_u),
            "center_v": float(pit.center_v),
            "radius_px": float(pit.radius_px),
            "depth_max_m": float(pit.depth_max_m),
            "pit_pixel_count": pit_count,
            "full_visible_pixel_count": int(fm.sum()),
            "full_visible_fraction": (
                float(fm.sum() / pit_count) if pit_count else 0.0
            ),
            "fully_occluded": bool(fully_occluded),
            "deepest_visible_layer_id": int(deepest),
            "first_layer_with_zero_visibility": (
                int(first_zero_layer) if first_zero_layer is not None else None
            ),
            "per_layer": {str(k): v for k, v in layer_info.items()},
        }
        by_layer[pit.pit_id] = layer_info
        if fully_occluded:
            regions.append(
                {
                    "pit_id": pit.pit_id,
                    "mask_pixel_count": pit_count,
                    "fraction_of_pit": 1.0 if pit_count else 0.0,
                    "bbox": bbox,
                    "occlusion_start_layer": (
                        int(first_zero_layer) if first_zero_layer is not None else None
                    ),
                    "reason": "terminal substrate transmittance <= threshold",
                }
            )

    return PitVisibility(
        pit_ids=tuple(p.pit_id for p in scene.pits),
        layer_ids=tuple(table.layer_ids),
        pit_masks=pit_masks,
        visible_masks=visible,
        covered_masks=covered,
        full_visible_mask=full_visible,
        full_transmittance=full_t,
        visibility_by_pit_layer=by_layer,
        pit_summary=summary,
        regions=tuple(regions),
        pit_id_map=pit_id_map,
    )
