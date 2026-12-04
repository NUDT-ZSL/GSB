from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .lod import build_all_lod_hierarchies, reference_arrays_for_hierarchy
from .paths import resolve_project_path, write_json_atomic
from .sample import CompositeSample, generate_composite_sample, sample_raw_arrays


def generate_and_save_sample(config: dict[str, Any]) -> tuple[CompositeSample, list[Any], Path]:
    sample = generate_composite_sample(config)
    lod_hierarchies = build_all_lod_hierarchies(sample, config)
    arrays = sample_raw_arrays(sample)
    for hierarchy in lod_hierarchies:
        arrays.update(reference_arrays_for_hierarchy(hierarchy))

    sample_path = resolve_project_path(config["sample_file"])
    sample_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(sample_path, **arrays)

    summary = {
        "schema": "composite-laminate-sample-summary/v1",
        "seed": sample.seed,
        "sample_file": config["sample_file"],
        "layer_count": len(sample.layers),
        "marker_count": len(sample.markers),
        "markers": [marker.to_record() for marker in sample.markers],
        "layers": [
            {
                "layer_id": layer.layer_id,
                "name": layer.name,
                "vertex_count": int(layer.vertices.shape[0]),
                "triangle_count": int(layer.triangles.shape[0]),
                "grid_size": layer.grid_size,
                "panel_size": layer.panel_size,
                "center": [float(v) for v in layer.center],
                "color": [int(v) for v in layer.color],
                "lod_levels": lod_hierarchies[layer.layer_id].records(
                    len(layer.vertices), len(layer.triangles)
                ),
            }
            for layer in sample.layers
        ],
    }
    summary_path = sample_path.parent / "sample_reference_summary.json"
    write_json_atomic(summary_path, summary)
    return sample, lod_hierarchies, sample_path
