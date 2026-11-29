"""Deterministic artifact tree writer."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .analysis import ViewAnalysis, aggregate_analysis
from .io import to_uint8, write_json, write_npy, write_png
from .render import to_display
from .scene import Scene, scene_reference_path


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    return cleaned or "view"


def view_directory_names(scene: Scene) -> dict[str, str]:
    result: dict[str, str] = {}
    used: set[str] = set()
    for index, camera in enumerate(scene.cameras):
        base = safe_name(camera.id)
        candidate = base
        if candidate in used:
            candidate = f"{index:02d}_{base}"
        while candidate in used:
            candidate += "_"
        used.add(candidate)
        result[camera.id] = candidate
    return result


def save_view_render(
    directory: Path,
    display: np.ndarray,
    direct_linear: np.ndarray,
    indirect_linear: np.ndarray,
    final_linear: np.ndarray,
    source: np.ndarray,
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    write_npy(directory / "final.npy", display.astype(np.float32))
    write_npy(directory / "final_linear.npy", final_linear.astype(np.float32))
    write_npy(directory / "direct.npy", to_display(direct_linear).astype(np.float32))
    write_npy(directory / "indirect.npy", to_display(indirect_linear).astype(np.float32))
    write_npy(directory / "source.npy", source.astype(np.uint8))
    write_png(directory / "final.png", to_uint8(display))
    write_png(directory / "direct.png", to_uint8(to_display(direct_linear)))
    write_png(directory / "indirect.png", to_uint8(to_display(indirect_linear)))


def save_analysis_tree(
    directory: Path,
    analyses: dict[str, ViewAnalysis],
    view_names: dict[str, str],
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for view_id, analysis in analyses.items():
        view_dir = directory / view_names[view_id]
        view_dir.mkdir(parents=True, exist_ok=True)
        write_npy(view_dir / "signed_luma_error.npy", analysis.error_signed.astype(np.float32))
        write_npy(
            view_dir / "absolute_luma_error.npy",
            analysis.error_absolute.astype(np.float32),
        )
        write_png(view_dir / "heatmap.png", to_uint8(analysis.heatmap_rgb))
        write_json(
            view_dir / "region_metrics.json",
            {
                "view_id": view_id,
                "metrics": analysis.metrics,
                "regions": {
                    name: {
                        "pixel_count": int(mask.sum()),
                        "px": int(mask.sum()),
                    }
                    for name, mask in analysis.masks.items()
                },
            },
        )
        np.savez_compressed(
            view_dir / "region_masks.npz",
            **{name: mask for name, mask in analysis.masks.items()},
        )
    write_json(
        directory / "analysis.json",
        {
            "views": {
                view_id: analysis.metrics for view_id, analysis in analyses.items()
            },
            "aggregate": aggregate_analysis(analyses),
        },
    )


def save_render_tree(
    root: Path,
    state,
    analyses: dict[str, ViewAnalysis] | None = None,
    include_catalogs: bool = True,
    include_references: bool = True,
) -> dict:
    view_names = view_directory_names(state.scene)
    views_dir = root / "views"
    for camera in state.scene.cameras:
        rendered = state.views[camera.id]
        save_view_render(
            views_dir / view_names[camera.id],
            rendered.final_display,
            rendered.direct_linear,
            rendered.indirect_linear,
            rendered.final_linear,
            rendered.source,
        )
    if include_references:
        reference_dir = root / "reference"
        for camera in state.scene.cameras:
            path = scene_reference_path(state.scene, camera)
            if path is not None and path.exists():
                write_npy(
                    reference_dir / f"{view_names[camera.id]}.npy",
                    np.load(path, allow_pickle=False).astype(np.float32),
                )
        if not any(reference_dir.glob("*.npy")):
            reference_dir.mkdir(parents=True, exist_ok=True)
    if analyses is not None:
        save_analysis_tree(root / "analysis", analyses, view_names)
    if include_catalogs:
        write_json(root / "cache.json", state.cache.to_dict())
        write_json(root / "probes.json", state.probes.to_dict())
    report = {
        "scene_id": state.scene.scene_id,
        "seed": state.scene.seed,
        "resolution": list(state.scene.resolution),
        "views": {
            camera.id: state.views[camera.id].stats for camera in state.scene.cameras
        },
        "cache": {
            "entry_count": len(state.cache.entries),
            "radius": state.cache.radius,
            "normal_degrees": float(
                np.rad2deg(np.arccos(state.cache.normal_cosine))
            ),
        },
        "probes": {
            "dims": list(state.probes.dims),
            "spacing": state.probes.spacing,
            "valid_count": int(state.probes.valid.sum()),
            "invalid_count": int((~state.probes.valid).sum()),
        },
    }
    write_json(root / "render_report.json", report)
    write_json(
        root / "manifest.json",
        {
            "scene_id": state.scene.scene_id,
            "scene_path": str(state.scene.source_path) if state.scene.source_path else None,
            "views": [
                {
                    "id": camera.id,
                    "directory": view_names[camera.id],
                }
                for camera in state.scene.cameras
            ],
            "artifacts": {
                "preview": "views/<view>/final.png",
                "direct": "views/<view>/direct.png",
                "indirect": "views/<view>/indirect.png",
                "analysis": "analysis/analysis.json",
            },
            "composition_order": (
                "direct irradiance -> cache if hit else eight-probe interpolation "
                "-> indirect prefiltered by local diffuse -> direct + indirect"
            ),
        },
    )
    return view_names
