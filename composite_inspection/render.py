from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib import colormaps

from .boundaries import BoundaryCurve
from .displacement import DisplacementResult, PatternField
from .surface import BezierSurface


def _regular_layer_geometry(
    surface: BezierSurface,
    patterns: PatternField,
    config: dict[str, Any],
    layer: dict[str, Any],
    u_count: int = 33,
    v_count: int = 21,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    u = np.linspace(0.0, 1.0, u_count)
    v = np.linspace(0.0, 1.0, v_count)
    vv, uu = np.meshgrid(v, u, indexing="ij")
    uv = np.column_stack([uu.ravel(), vv.ravel()])
    base = surface.evaluate(uv)
    normals = surface.normals(uv)
    layer_id = str(layer["layer_id"])
    displacement = patterns.sample_uv(layer_id, uv)
    offsets = float(layer["nominal_normal_offset_mm"]) + displacement
    positions = base + normals * offsets[:, None]
    x = positions[:, 0].reshape(v_count, u_count)
    y = positions[:, 1].reshape(v_count, u_count)
    z = positions[:, 2].reshape(v_count, u_count)
    values = displacement.reshape(v_count, u_count)
    return x, y, z, values


def _damage_markers(findings: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, list[str]]:
    world = []
    closest = []
    labels = []
    for finding in findings:
        world.append(finding["marker_world_mm"])
        closest.append(finding["projection"]["closest_point_world_mm"])
        labels.append(finding["marker_id"])
    return np.asarray(world), np.asarray(closest), labels


def render_camera_views(
    output_dir: str | Path,
    config: dict[str, Any],
    surface: BezierSurface,
    patterns: PatternField,
    layers: DisplacementResult,
    boundaries: list[BoundaryCurve],
    damage_findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    rendering = config["rendering"]
    vmin = float(rendering["color_vmin_mm"])
    vmax = float(rendering["color_vmax_mm"])
    layer_data = [
        (layer, _regular_layer_geometry(surface, patterns, config, layer))
        for layer in config["stack"]["layers"]
    ]
    marker_world, marker_closest, marker_labels = _damage_markers(damage_findings)
    generated = []

    for camera in config["cameras"]:
        figure = plt.figure(figsize=(12.0, 9.0), dpi=150)
        axis = figure.add_subplot(111, projection="3d")
        for layer, (x, y, z, values) in layer_data:
            normalized = np.clip((values - vmin) / (vmax - vmin), 0.0, 1.0)
            face_values = 0.25 * (
                normalized[:-1, :-1] + normalized[1:, :-1] + normalized[:-1, 1:] + normalized[1:, 1:]
            )
            colors = colormaps["turbo"](face_values)
            colors[..., 3] = float(rendering.get("layer_surface_alpha", 0.2))
            axis.plot_surface(
                x,
                y,
                z,
                facecolors=colors,
                rstride=1,
                cstride=1,
                linewidth=0,
                antialiased=False,
                shade=True,
            )

        for curve in boundaries:
            if not curve.valid:
                continue
            uv = curve.points_uv
            base = surface.evaluate(uv)
            normal = surface.normals(uv)
            layer = next(item for item in config["stack"]["layers"] if str(item["layer_id"]) == curve.layer_id)
            offset = float(layer["nominal_normal_offset_mm"]) + patterns.sample_uv(curve.layer_id, uv)
            points = base + normal * offset[:, None]
            axis.plot(
                points[:, 0],
                points[:, 1],
                points[:, 2],
                color="#fff4d6",
                linewidth=float(rendering.get("boundary_line_width", 2.6)),
                alpha=0.95,
            )

        if len(marker_world):
            axis.scatter(
                marker_world[:, 0],
                marker_world[:, 1],
                marker_world[:, 2],
                s=float(rendering.get("damage_marker_size", 260)),
                c="#ff2f55",
                edgecolors="white",
                linewidths=1.2,
                depthshade=False,
            )
            axis.scatter(
                marker_closest[:, 0],
                marker_closest[:, 1],
                marker_closest[:, 2],
                s=float(rendering.get("damage_marker_size", 260)) * 0.45,
                c="#ffd23f",
                edgecolors="#7a3b00",
                linewidths=0.8,
                depthshade=False,
            )
            for world, closest, label in zip(marker_world, marker_closest, marker_labels):
                axis.plot(
                    [world[0], closest[0]],
                    [world[1], closest[1]],
                    [world[2], closest[2]],
                    color="#ffffff",
                    linewidth=1.0,
                    alpha=0.85,
                )
                axis.text(world[0], world[1], world[2], label, color="white", fontsize=9)

        target = np.asarray(camera["target_mm"], dtype=np.float64)
        axis.view_init(elev=float(camera["elevation_deg"]), azim=float(camera["azimuth_deg"]))
        axis.set_xlim(-72, 72)
        axis.set_ylim(-47, 47)
        axis.set_zlim(0, 18)
        axis.set_box_aspect((120, 80, 18))
        axis.set_xlabel("X (mm)")
        axis.set_ylabel("Y (mm)")
        axis.set_zlabel("normal offset (mm)")
        axis.set_title(f"{camera['camera_id']}: configured inspection view\nboundaries + ply displacement + damage")
        axis.grid(True, alpha=0.25)
        figure.tight_layout()
        filename = f"verification_{camera['camera_id'].lower()}.png"
        path = root / filename
        figure.savefig(path, facecolor="#101417", bbox_inches="tight")
        plt.close(figure)
        generated.append({"file": str(path), "camera_id": camera["camera_id"], "target_mm": target.tolist()})
    return generated


def render_parameter_bands(
    output_dir: str | Path,
    config: dict[str, Any],
    patterns: PatternField,
    boundaries: list[BoundaryCurve],
) -> dict[str, Any]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    rendering = config["rendering"]
    vmin = float(rendering["color_vmin_mm"])
    vmax = float(rendering["color_vmax_mm"])
    layers = config["stack"]["layers"]
    figure, axes = plt.subplots(2, 3, figsize=(15.0, 9.0), dpi=150)
    axes_flat = axes.ravel()
    x_min = float(config["flatten_mapping"]["flat_x_min_mm"])
    x_max = float(config["flatten_mapping"]["flat_x_max_mm"])
    y_min = float(config["flatten_mapping"]["flat_y_min_mm"])
    y_max = float(config["flatten_mapping"]["flat_y_max_mm"])
    for axis, layer in zip(axes_flat, layers):
        layer_id = str(layer["layer_id"])
        axis.imshow(
            patterns.grids[layer_id],
            extent=[x_min, x_max, y_min, y_max],
            origin="lower",
            aspect="auto",
            cmap="turbo",
            vmin=vmin,
            vmax=vmax,
        )
        for curve in boundaries:
            if not curve.valid or curve.layer_id != layer_id:
                continue
            flat = patterns.flatten_uv(curve.points_uv)
            axis.plot(flat[:, 0], flat[:, 1], color="white", linewidth=1.8)
            axis.plot(flat[:, 0], flat[:, 1], color="#2b1600", linewidth=0.7, alpha=0.85)
        axis.set_title(f"{layer_id} ply displacement band")
        axis.set_xlabel("flatten X (mm)")
        axis.set_ylabel("flatten Y (mm)")
    axes_flat[-1].axis("off")
    figure.suptitle("Parameter-domain ply boundaries on displacement color bands")
    figure.tight_layout()
    path = root / "parameter_layer_bands.png"
    figure.savefig(path, facecolor="#101417")
    plt.close(figure)
    return {"file": str(path), "layer_count": len(layers)}
