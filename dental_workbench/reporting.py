from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import MeshAnalysis, summary_statistics
from .geometry import CombinedMesh
from .model import DentalModel, MeshParameters


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    if isinstance(value, np.ndarray):
        return _clean(value.tolist())
    if isinstance(value, np.generic):
        return _clean(value.item())
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    return value


def write_json(path: str | Path, payload: Any) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(_clean(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        + "\n",
        encoding="utf-8",
    )
    return destination


def write_face_metrics_csv(
    path: str | Path, analysis: MeshAnalysis
) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "global_face_id",
                "patch_id",
                "face_id",
                "level",
                "chord_error",
                "min_gap",
                "max_curvature",
                "max_edge",
                "triggers",
            ],
        )
        writer.writeheader()
        for record in sorted(analysis.face_records, key=lambda item: item["global_face_id"]):
            row = dict(record)
            row["min_gap"] = "" if record["min_gap"] is None else f"{record['min_gap']:.12g}"
            row["triggers"] = "+".join(record["triggers"])
            row.pop("direction", None)
            writer.writerow(row)
    return destination


def write_vertex_metrics_csv(path: str | Path, analysis: MeshAnalysis) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "patch_id",
                "vertex_index",
                "global_vertex_index",
                "x",
                "y",
                "z",
                "gap",
                "classification",
                "direction_x",
                "direction_y",
                "direction_z",
            ],
        )
        writer.writeheader()
        for record in sorted(
            analysis.vertex_records,
            key=lambda item: (item["patch_id"], item["vertex_index"]),
        ):
            direction = record["direction"] or [None, None, None]
            point = record["point"]
            writer.writerow(
                {
                    "patch_id": record["patch_id"],
                    "vertex_index": record["vertex_index"],
                    "global_vertex_index": record["global_vertex_index"],
                    "x": f"{point[0]:.12g}",
                    "y": f"{point[1]:.12g}",
                    "z": f"{point[2]:.12g}",
                    "gap": "" if record["gap"] is None else f"{record['gap']:.12g}",
                    "classification": record["classification"],
                    "direction_x": "" if direction[0] is None else f"{direction[0]:.12g}",
                    "direction_y": "" if direction[1] is None else f"{direction[1]:.12g}",
                    "direction_z": "" if direction[2] is None else f"{direction[2]:.12g}",
                }
            )
    return destination


def write_obj(path: str | Path, mesh: CombinedMesh) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# deterministic dental crown mesh"]
    for point in mesh.vertices:
        lines.append(f"v {point[0]:.12g} {point[1]:.12g} {point[2]:.12g}")
    for face in mesh.faces:
        lines.append(f"f {int(face[0]) + 1} {int(face[1]) + 1} {int(face[2]) + 1}")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return destination


def _face_polygons(mesh: CombinedMesh) -> list[np.ndarray]:
    return [mesh.vertices[triangle][:, :2].copy() for triangle in mesh.faces]


def _empty_axis(axis, message: str) -> None:
    axis.set_xticks([])
    axis.set_yticks([])
    axis.text(0.5, 0.5, message, ha="center", va="center", transform=axis.transAxes)


def write_diagnostic_plots(
    output_dir: str | Path,
    model: DentalModel,
    analysis: MeshAnalysis,
    parameters: MeshParameters,
) -> dict[str, str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap, Normalize
    from matplotlib.collections import PolyCollection

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    mesh = analysis.combined
    polygons = _face_polygons(mesh)
    levels = np.asarray([record["level"] for record in analysis.face_records], dtype=int)
    curvature = np.asarray(
        [record["max_curvature"] for record in analysis.face_records], dtype=float
    )
    gaps = np.asarray(
        [
            np.nan if record["min_gap"] is None else record["min_gap"]
            for record in analysis.face_records
        ],
        dtype=float,
    )
    trigger_counts = {"curvature": 0, "gap": 0, "curvature+gap": 0, "none": 0}
    for record in analysis.face_records:
        trigger_set = set(record["triggers"])
        if trigger_set == {"curvature", "gap"}:
            trigger_counts["curvature+gap"] += 1
        elif "curvature" in trigger_set:
            trigger_counts["curvature"] += 1
        elif "gap" in trigger_set:
            trigger_counts["gap"] += 1
        else:
            trigger_counts["none"] += 1

    outputs: dict[str, str] = {}

    # Figure 1: principal-curvature colour map and its distribution.
    fig, (main, side) = plt.subplots(
        1, 2, figsize=(12.0, 6.3), gridspec_kw={"width_ratios": [3.2, 1.0]}
    )
    if len(curvature):
        vmin = float(np.min(curvature))
        vmax = float(np.max(curvature))
        if vmax <= vmin:
            vmax = vmin + 1.0
        norm = Normalize(vmin=vmin, vmax=vmax)
        collection = PolyCollection(
            polygons, array=curvature, cmap="turbo", norm=norm, edgecolors="none"
        )
        main.add_collection(collection)
        fig.colorbar(collection, ax=main, label="max |principal curvature| (1/mm)")
        side.hist(curvature, bins=32, color="#2a9d8f")
    else:
        _empty_axis(main, "no faces")
    main.set_xlim(-3.35, 3.35)
    main.set_ylim(-3.15, 3.15)
    main.set_aspect("equal")
    main.set_title("Principal-curvature diagnostic map")
    main.set_xlabel("x (mm)")
    main.set_ylabel("y (mm)")
    side.set_title(f"Curvature distribution\nmax={float(np.max(curvature)) if len(curvature) else 0:.4f}")
    side.set_xlabel("max |k| (1/mm)")
    side.set_ylabel("face count")
    fig.text(
        0.5,
        0.01,
        "Face values are listed in face_metrics.csv; colour scale is min/max of those values.",
        ha="center",
        fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    path = destination / "curvature_map.png"
    fig.savefig(path, dpi=150, metadata={"Software": "dental-workbench"})
    plt.close(fig)
    outputs["curvature_map"] = str(path)

    # Figure 2: discrete subdivision-level staircase.
    fig, (main, side) = plt.subplots(
        1, 2, figsize=(12.0, 6.3), gridspec_kw={"width_ratios": [3.2, 1.0]}
    )
    if len(levels):
        unique_levels = np.unique(levels)
        level_colors = [plt.get_cmap("viridis")(index / max(len(unique_levels) - 1, 1)) for index in range(len(unique_levels))]
        cmap = ListedColormap(level_colors)
        boundaries = np.arange(float(unique_levels[0]) - 0.5, float(unique_levels[-1]) + 1.0)
        norm = BoundaryNorm(boundaries, cmap.N)
        collection = PolyCollection(
            polygons, array=levels, cmap=cmap, norm=norm, edgecolors="#333333", linewidths=0.15
        )
        main.add_collection(collection)
        colorbar = fig.colorbar(collection, ax=main, ticks=unique_levels.tolist())
        colorbar.set_label("subdivision level")
        counts = [int(np.sum(levels == level)) for level in unique_levels]
        side.bar(unique_levels.astype(str), counts, color="#457b9d")
        side.set_xlabel("level")
        side.set_ylabel("face count")
    else:
        _empty_axis(main, "no faces")
    main.set_xlim(-3.35, 3.35)
    main.set_ylim(-3.15, 3.15)
    main.set_aspect("equal")
    main.set_title("Subdivision-level staircase")
    main.set_xlabel("x (mm)")
    main.set_ylabel("y (mm)")
    side.set_title("Level occupancy")
    fig.text(
        0.5,
        0.01,
        "Triggers: curvature={curvature}, gap={gap}, both={both}, none={none}.".format(
            curvature=trigger_counts["curvature"],
            gap=trigger_counts["gap"],
            both=trigger_counts["curvature+gap"],
            none=trigger_counts["none"],
        ),
        ha="center",
        fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    path = destination / "subdivision_level_map.png"
    fig.savefig(path, dpi=150, metadata={"Software": "dental-workbench"})
    plt.close(fig)
    outputs["subdivision_level_map"] = str(path)

    # Figure 3: contact-gap classes, with significant penetration in red.
    fig, (main, side) = plt.subplots(
        1, 2, figsize=(12.0, 6.3), gridspec_kw={"width_ratios": [3.2, 1.0]}
    )
    categories = np.zeros(len(analysis.face_records), dtype=int)
    for index, gap in enumerate(gaps):
        if not np.isfinite(gap):
            categories[index] = 0
        elif gap <= -parameters.numeric_noise_tolerance:
            categories[index] = 4
        elif gap < 0.0:
            categories[index] = 3
        elif gap <= parameters.numeric_noise_tolerance:
            categories[index] = 2
        else:
            categories[index] = 1
    gap_cmap = ListedColormap(["#d9d9d9", "#2ca02c", "#ffd92f", "#ff7f0e", "#d62728"])
    gap_norm = BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5, 4.5], gap_cmap.N)
    collection = PolyCollection(
        polygons, array=categories, cmap=gap_cmap, norm=gap_norm, edgecolors="none"
    )
    main.add_collection(collection)
    colorbar = fig.colorbar(collection, ax=main, ticks=[0, 1, 2, 3, 4])
    colorbar.ax.set_yticklabels(
        [
            "not applicable",
            "clear / positive",
            "near zero",
            "noise penetration (< tol)",
            "significant penetration",
        ]
    )
    labels = ["n/a", "clear", "near0", "noise", "significant"]
    counts = [int(np.sum(categories == index)) for index in range(5)]
    side.bar(labels, counts, color=["#d9d9d9", "#2ca02c", "#ffd92f", "#ff7f0e", "#d62728"])
    side.set_ylabel("face count")
    side.tick_params(axis="x", rotation=45)
    main.set_xlim(-3.35, 3.35)
    main.set_ylim(-3.15, 3.15)
    main.set_aspect("equal")
    main.set_title(
        "Contact clearance / penetration map\n"
        f"regions={len(analysis.clearance_regions)}, min gap="
        f"{float(np.nanmin(gaps)) if np.any(np.isfinite(gaps)) else 0.0:.4f} mm"
    )
    main.set_xlabel("x (mm)")
    main.set_ylabel("y (mm)")
    side.set_title("Clearance classes")
    fig.text(
        0.5,
        0.01,
        "Noise tolerance={:.6g} mm; significant penetrations are reported separately in violations.json.".format(
            parameters.numeric_noise_tolerance
        ),
        ha="center",
        fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    path = destination / "clearance_violations_map.png"
    fig.savefig(path, dpi=150, metadata={"Software": "dental-workbench"})
    plt.close(fig)
    outputs["clearance_violations_map"] = str(path)
    return outputs
