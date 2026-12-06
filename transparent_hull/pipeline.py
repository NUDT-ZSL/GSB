"""End-to-end inspection pipeline and result artifact writing."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .color_audit import audit_color
from .compositing import composite_scene, rgb_to_u8
from .comparison import compare_local_full
from .diagnostics import create_diagnostic_view
from .io import load_scene
from .modification import (
    local_recompose,
    make_modification_plan,
    serialize_fragment,
)
from .peeling import FragmentTable, PeelResult, peel_scene, prefix_fragment_table
from .pits import evaluate_pit_visibility
from .png import write_png


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=_json_default) + "\n",
        encoding="utf-8",
    )


def _json_default(value: Any):
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def _write_fragment_csv(path: Path, table: FragmentTable) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "pixel_index",
                "u",
                "v",
                "rank",
                "kind",
                "layer_id",
                "interface_id",
                "source",
                "triangle_index",
                "depth",
                "opacity",
                "sort_key",
            ]
        )
        for p in range(len(table.pixels)):
            v, u = divmod(p, table.width)
            for rank, frag in enumerate(table.pixels[p]):
                writer.writerow(
                    [
                        p,
                        u,
                        v,
                        rank,
                        frag.kind,
                        frag.layer_id,
                        frag.interface_id,
                        frag.source,
                        frag.triangle_index,
                        f"{frag.depth:.15g}",
                        f"{frag.opacity:.15g}",
                        frag.display_sort_key,
                    ]
                )


def _write_pixel_index(path: Path, table: FragmentTable) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "pixel_index",
                "u",
                "v",
                "fragment_count",
                "coating_layer_ids",
                "depth_min",
                "depth_max",
            ]
        )
        for p in range(len(table.pixels)):
            v, u = divmod(p, table.width)
            fragments = table.pixels[p]
            layers = "|".join(
                str(f.layer_id) for f in fragments if f.kind == "coating"
            )
            depth_min = f"{min(f.depth for f in fragments):.15g}" if fragments else ""
            depth_max = f"{max(f.depth for f in fragments):.15g}" if fragments else ""
            writer.writerow(
                [p, u, v, len(fragments), layers, depth_min, depth_max]
            )


def _ordering_ok(table: FragmentTable) -> bool:
    for pixel in table.pixels:
        depths = [f.depth for f in pixel]
        if any(depths[i] > depths[i + 1] for i in range(len(depths) - 1)):
            return False
    return True


def _overlay_limit(composite, table: FragmentTable, limit: int) -> tuple[np.ndarray, list[dict]]:
    h, w = table.height, table.width
    mask = np.zeros((h, w), dtype=bool)
    rows: list[dict] = []
    for p, (v, u) in enumerate(
        (v, u) for v in range(h) for u in range(w)
    ):
        semis = [
            f
            for f in table.pixels[p]
            if f.kind == "coating" and 0.0 < f.opacity < 1.0
        ]
        count = len(semis)
        if count > limit:
            mask[v, u] = True
            rows.append(
                {
                    "u": u,
                    "v": v,
                    "semi_transparent_layer_count": count,
                    "layer_ids": [int(f.layer_id) for f in semis],
                }
            )
    return mask, rows


def _write_overlay_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["u", "v", "semi_transparent_layer_count", "layer_ids"]
        )
        for row in rows:
            writer.writerow(
                [
                    row["u"],
                    row["v"],
                    row["semi_transparent_layer_count"],
                    "|".join(str(x) for x in row["layer_ids"]),
                ]
            )


def _write_affected_csv(path: Path, plan) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ys, xs = np.nonzero(plan.affected_mask)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["u", "v", "repeeled_layers", "dependency_layers"])
        for v, u in zip(ys, xs, strict=True):
            writer.writerow(
                [
                    int(u),
                    int(v),
                    "|".join(str(x) for x in plan.repeeled_layers),
                    "|".join(str(x) for x in plan.dependency_layers),
                ]
            )


def _write_color_pixels(path: Path, audit) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ys, xs = np.nonzero(audit.over_mask)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "u",
                "v",
                "total_delta_rgb_l2",
                "total_delta_r",
                "total_delta_g",
                "total_delta_b",
                "thickness_delta_r",
                "thickness_delta_g",
                "thickness_delta_b",
                "opacity_weighted_delta_r",
                "opacity_weighted_delta_g",
                "opacity_weighted_delta_b",
                "owner_layer_id",
                "owner_pit_id",
            ]
        )
        for v, u in zip(ys, xs, strict=True):
            total = audit.pixel_delta[v, u]
            thickness = audit.thickness_delta[v, u].sum(axis=0)
            opacity = audit.opacity_delta[v, u].sum(axis=0)
            owner_pit = int(audit.owner_pit[v, u])
            pit_id = (
                audit.pit_ids[owner_pit]
                if owner_pit >= 0
                else ""
            )
            writer.writerow(
                [
                    int(u),
                    int(v),
                    f"{float(np.linalg.norm(total)):.10f}",
                    f"{total[0]:.10f}",
                    f"{total[1]:.10f}",
                    f"{total[2]:.10f}",
                    f"{thickness[0]:.10f}",
                    f"{thickness[1]:.10f}",
                    f"{thickness[2]:.10f}",
                    f"{opacity[0]:.10f}",
                    f"{opacity[1]:.10f}",
                    f"{opacity[2]:.10f}",
                    int(audit.owner_layer[v, u]),
                    pit_id,
                ]
            )


def _prefix_checks(scene, baseline: PeelResult, threshold: float) -> dict:
    checks: dict[str, Any] = {}
    layer_ids = list(baseline.table.layer_ids)
    for k in sorted({min(2, len(layer_ids)), len(layer_ids)}):
        if k <= 0:
            continue
        prefix_ids = tuple(layer_ids[:k])
        prefix_table = prefix_fragment_table(baseline.table, prefix_ids)
        vis = evaluate_pit_visibility(
            scene, prefix_table, transmittance_threshold=threshold
        )
        checks[f"prefix_{k}_layers"] = {
            "layer_ids": list(prefix_ids),
            "ordering_ok": _ordering_ok(prefix_table),
            "stats": prefix_table.stats(),
            "pits": {
                pit_id: {
                    "fully_occluded": info["fully_occluded"],
                    "deepest_visible_layer_id": info["deepest_visible_layer_id"],
                    "full_visible_fraction": info["full_visible_fraction"],
                }
                for pit_id, info in vis.pit_summary.items()
            },
        }
    return checks


def run_pipeline(
    data_dir: str | Path,
    output_dir: str | Path,
    *,
    max_semi_transparent_layers: int = 2,
    modify_layer: int = 1,
    thickness_delta: float = 0.004,
    ior: float | None = None,
    transmittance_threshold: float = 0.05,
    color_tolerance: float = 0.020,
) -> dict:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    scene = load_scene(data_dir, validate=True)

    baseline = peel_scene(scene)
    baseline_composite = composite_scene(scene, baseline.table)
    pit_visibility = evaluate_pit_visibility(
        scene, baseline.table, transmittance_threshold=transmittance_threshold
    )
    color_audit = audit_color(
        scene, baseline_composite, pit_visibility.pit_id_map, tolerance=color_tolerance
    )
    overlay_mask, overlay_rows = _overlay_limit(
        baseline_composite, baseline.table, max_semi_transparent_layers
    )

    plan = make_modification_plan(
        scene,
        baseline,
        layer_id=modify_layer,
        thickness_delta=thickness_delta,
        ior=ior,
    )
    local = local_recompose(scene, baseline, baseline_composite, plan)
    full_after = peel_scene(plan.changed_scene)
    full_after_composite = composite_scene(plan.changed_scene, full_after.table)
    comparison = compare_local_full(
        local, full_after.table, full_after_composite, baseline_composite
    )
    prefix_checks = _prefix_checks(
        scene, baseline, transmittance_threshold
    )

    fragments_dir = out / "fragments"
    _write_fragment_csv(fragments_dir / "fragments.csv", baseline.table)
    _write_pixel_index(fragments_dir / "pixel_index.csv", baseline.table)
    _write_json(fragments_dir / "stats.json", baseline.table.stats())

    composite_dir = out / "composite"
    composite_dir.mkdir(parents=True, exist_ok=True)
    np.save(composite_dir / "composite.npy", baseline_composite.rgb)
    write_png(composite_dir / "composite.png", rgb_to_u8(baseline_composite.rgb))
    write_png(
        composite_dir / "nominal_reference_composite.png",
        rgb_to_u8(baseline_composite.nominal_rgb),
    )
    np.savez_compressed(
        composite_dir / "layer_contributions.npz",
        layer_ids=np.asarray(baseline_composite.layer_ids, dtype=np.int64),
        actual=baseline_composite.layer_contributions,
        nominal=baseline_composite.nominal_layer_contributions,
        thickness=baseline_composite.layer_thickness,
        prefix_transmittance=baseline_composite.layer_prefix_transmittance,
    )
    _write_overlay_csv(composite_dir / "over_limit_pixels.csv", overlay_rows)
    _write_json(
        composite_dir / "over_limit_summary.json",
        {
            "limit": int(max_semi_transparent_layers),
            "over_limit_pixel_count": int(overlay_mask.sum()),
            "rows_written": len(overlay_rows),
            "file": "over_limit_pixels.csv",
        },
    )

    pits_dir = out / "pits"
    _write_json(
        pits_dir / "visibility.json",
        {
            "method": "shared fragment-table occlusion/prefix transmittance",
            "transmittance_threshold": float(transmittance_threshold),
            "pits": pit_visibility.pit_summary,
        },
    )
    _write_json(
        pits_dir / "fully_occluded_regions.json",
        {"regions": list(pit_visibility.regions)},
    )
    masks: dict[str, np.ndarray] = {
        "full_transmittance": pit_visibility.full_transmittance,
        "pit_id_map": pit_visibility.pit_id_map,
    }
    for pi, pit_id in enumerate(pit_visibility.pit_ids):
        masks[f"{pit_id}:pit_mask"] = pit_visibility.pit_masks[pi]
        masks[f"{pit_id}:full_visible"] = pit_visibility.full_visible_mask[pi]
        for li, layer_id in enumerate(pit_visibility.layer_ids):
            masks[f"{pit_id}:L{layer_id}:covered"] = pit_visibility.covered_masks[pi, li]
            masks[f"{pit_id}:L{layer_id}:visible"] = pit_visibility.visible_masks[pi, li]
    pits_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(pits_dir / "visibility_masks.npz", **masks)

    audit_dir = out / "color_audit"
    _write_json(
        audit_dir / "layer_shifts.json",
        {
            "reference_source": scene.color_reference.source,
            "decomposition": {
                "thickness": "T*alpha_i*(C_ref(t_measured)-C_ref(t_nominal))",
                "opacity_weighting": "T*(alpha_i-alpha_shell_ref(t_measured))*C_ref(t_measured)",
                "tint_residual": "T*alpha_i*(C_rendered(t)-C_ref(t))",
            },
            "layers": {str(k): v for k, v in color_audit.layer_summary.items()},
            "over_summary": color_audit.over_summary,
        },
    )
    _write_color_pixels(audit_dir / "over_tolerance_pixels.csv", color_audit)
    np.savez_compressed(
        audit_dir / "color_deltas.npz",
        layer_ids=np.asarray(color_audit.layer_ids, dtype=np.int64),
        total=color_audit.total_delta,
        thickness=color_audit.thickness_delta,
        opacity_weighted=color_audit.opacity_delta,
        tint_residual=color_audit.tint_residual,
        pixel_delta=color_audit.pixel_delta,
        over_mask=color_audit.over_mask,
        owner_layer=color_audit.owner_layer,
    )

    local_dir = out / "local_recompose"
    local_dir.mkdir(parents=True, exist_ok=True)
    np.save(local_dir / "local_composite.npy", local.composite.rgb)
    write_png(
        local_dir / "local_composite.png", rgb_to_u8(local.composite.rgb)
    )
    _write_fragment_csv(local_dir / "local_fragments.csv", local.table)
    _write_affected_csv(local_dir / "affected_pixels.csv", plan)
    _write_json(
        local_dir / "affected_layers.json",
        {
            "modified_layer_id": plan.layer_id,
            "modified_attributes": {
                "thickness_delta_m": float(thickness_delta),
                "ior": ior,
                "geometry_changed": plan.geometry_changed,
                "ior_changed": plan.ior_changed,
            },
            "repeeled_layers": list(plan.repeeled_layers),
            "dependency_layers": list(plan.dependency_layers),
            "unaffected_layers": [
                layer.layer_id
                for layer in scene.layers
                if layer.layer_id not in plan.repeeled_layers
            ],
            "affected_pixel_count": plan.affected_pixel_count,
            "affected_pixel_file": "affected_pixels.csv",
            "policy": "only repeeled_layers are submitted to ray/mesh intersection",
        },
    )

    comparison_dir = out / "comparison"
    comparison_payload = {
        "consistent": comparison.consistent,
        "first_mismatch": comparison.first_mismatch,
        "affected_pixels_exact": comparison.affected_pixels_exact,
        "unaffected_pixels_exact": comparison.unaffected_pixels_exact,
        "local_vs_full_max_abs_channel_delta": (
            comparison.local_vs_full_max_abs_channel_delta
        ),
        "differ_pixel_count": comparison.differ_pixel_count,
        "affected_pixel_count": comparison.affected_pixel_count,
    }
    _write_json(comparison_dir / "comparison.json", comparison_payload)
    _write_json(
        comparison_dir / "first_fragment_difference.json",
        {
            "present": comparison.first_fragment_difference_for_mismatch
            is not None,
            "diff": comparison.first_fragment_difference_for_mismatch,
        },
    )
    _write_fragment_csv(
        comparison_dir / "full_after_modification_fragments.csv",
        full_after.table,
    )
    np.save(comparison_dir / "full_after_modification.npy", full_after_composite.rgb)
    write_png(
        comparison_dir / "full_after_modification.png",
        rgb_to_u8(full_after_composite.rgb),
    )

    diagnostics_dir = out / "diagnostics"
    create_diagnostic_view(
        scene,
        scene.camera,
        baseline.table,
        baseline_composite.rgb,
        pit_visibility,
        overlay_mask,
        output_dir=diagnostics_dir,
    )

    fully_occluded = [
        pit_id
        for pit_id, info in pit_visibility.pit_summary.items()
        if info["fully_occluded"]
    ]
    pit_expectations_match = all(
        pit.max_layer_visible_expectation is None
        or pit_visibility.pit_summary[pit.pit_id]["deepest_visible_layer_id"]
        == pit.max_layer_visible_expectation
        for pit in scene.pits
    )
    acceptance = {
        "fragment_depth_order_ok": _ordering_ok(baseline.table),
        "duplicate_sort_key_pixel_count": baseline.table.stats()[
            "duplicate_sort_key_pixel_count"
        ],
        "prefix_checks": prefix_checks,
        "fully_occluded_pits": fully_occluded,
        "pit_layer_expectations_match": pit_expectations_match,
        "local_full_exact": comparison.consistent,
        "unaffected_pixels_exact": comparison.unaffected_pixels_exact,
        "first_mismatch": comparison.first_mismatch,
        "color_reference_source": scene.color_reference.source,
        "color_over_tolerance_pixel_count": int(color_audit.over_mask.sum()),
        "over_limit_pixel_count": int(overlay_mask.sum()),
    }
    _write_json(out / "acceptance.json", acceptance)
    summary = {
        "scene": {
            "scene_id": scene.scene_id,
            "seed": scene.seed,
            "layer_count": len(scene.layers),
            "camera": {
                "width": scene.camera.width,
                "height": scene.camera.height,
                "position": [float(x) for x in scene.camera.position],
                "target": [float(x) for x in scene.camera.target],
            },
            "pit_count": len(scene.pits),
            "measurement_count": len(scene.measurements),
            "weld_image_shape": list(scene.weld_image.shape),
        },
        "parameters": {
            "max_semi_transparent_layers": int(max_semi_transparent_layers),
            "modify_layer": int(modify_layer),
            "thickness_delta_m": float(thickness_delta),
            "ior": ior,
            "transmittance_threshold": float(transmittance_threshold),
            "color_tolerance": float(color_tolerance),
        },
        "fragment_stats": baseline.table.stats(),
        "pit_visibility": {
            pit_id: {
                "fully_occluded": info["fully_occluded"],
                "deepest_visible_layer_id": info["deepest_visible_layer_id"],
                "full_visible_fraction": info["full_visible_fraction"],
            }
            for pit_id, info in pit_visibility.pit_summary.items()
        },
        "comparison": comparison_payload,
        "outputs": {
            "manifest": "manifest.json",
            "fragments": "fragments/fragments.csv",
            "fragment_stats": "fragments/stats.json",
            "composite": "composite/composite.png",
            "pit_visibility": "pits/visibility.json",
            "color_audit": "color_audit/layer_shifts.json",
            "local_composite": "local_recompose/local_composite.png",
            "comparison": "comparison/comparison.json",
            "diagnostic_view": "diagnostics/diagnostic_view.png",
        },
    }
    _write_json(out / "summary.json", summary)
    manifest = {
        "data_dir": str(Path(data_dir).resolve()),
        "output_dir": str(out.resolve()),
        "artifact_directories": [
            "fragments",
            "composite",
            "pits",
            "color_audit",
            "local_recompose",
            "comparison",
            "diagnostics",
        ],
        "artifacts": {
            "summary": "summary.json",
            "acceptance": "acceptance.json",
            "fragments": "fragments/fragments.csv",
            "composite_image": "composite/composite.png",
            "pit_visibility": "pits/visibility.json",
            "color_audit": "color_audit/layer_shifts.json",
            "local_composite": "local_recompose/local_composite.png",
            "comparison": "comparison/comparison.json",
            "diagnostic_view": "diagnostics/diagnostic_view.png",
        },
        "params": summary["parameters"],
    }
    _write_json(out / "manifest.json", manifest)
    return {
        "summary": summary,
        "acceptance": acceptance,
        "comparison": comparison_payload,
    }
