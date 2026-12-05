from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Sequence

import numpy as np

from .io_utils import ensure_directory, write_csv, write_json

RAY_FIELDS = [
    "view_id", "azimuth_deg", "elevation_deg", "ray_i", "ray_j", "u", "v",
    "steps", "hit", "truncated", "t_hit", "x", "y", "z", "nx", "ny", "nz",
]


def _json_safe_report(result: Dict[str, Any]) -> Dict[str, Any]:
    normal_report = {
        key: value
        for key, value in result["normal_report"].items()
        if key not in ("per_voxel_angle", "per_voxel_reference_angle")
    }
    return {
        "config": result["cfg"],
        "sample": {
            "seed": result["sample_manifest"].get("seed"),
            "layer_height": result["sample_manifest"].get("layer_height"),
            "point_count": result["sample_manifest"].get("point_count"),
            "sparse_layer_intervals": result["sample_manifest"].get("sparse_layer_intervals"),
            "dangling_markers": result["sample_manifest"].get("dangling_markers"),
        },
        "sparse_layers": result["sparse_layers"],
        "flip_regions": result["flip_regions"],
        "normal_report": normal_report,
        "ray_summary": result["ray_summary"],
        "deviation": {
            "tolerance": result["deviation"]["tolerance"],
            "over_layer_ids": result["deviation"]["over_layer_ids"],
            "layer_summary": result["deviation"]["layer_summary"],
            "anomaly_count": len(result["deviation"]["anomaly_layers"]),
        },
        "structure_actions": result["actions_report"]["actions"],
        "marker_matches": result["actions_report"]["marker_matches"],
        "component_count": len(result["component_table"]),
    }


def write_run_outputs(output_dir: Path | str, result: Dict[str, Any], diagnostic_items: Sequence[Dict[str, Any]]) -> Path:
    output = ensure_directory(output_dir)
    mesh = result["mesh"]
    atlas_bundle = result["atlas_bundle"]

    np.savez_compressed(output / "result.npz", **mesh, atlas=atlas_bundle["atlas"])
    write_csv(output / "ray_trace.csv", result["ray_rows"], RAY_FIELDS)
    write_csv(output / "components.csv", result["component_table"])
    write_csv(output / "anomaly_layers.csv", result["deviation"]["anomaly_layers"])
    write_csv(output / "structure_actions.csv", result["actions_report"]["actions"])
    write_csv(output / "layer_atlas.csv", atlas_bundle["atlas_rows"])
    write_csv(output / "vertex_atlas_mapping.csv", atlas_bundle["vertex_mapping_rows"])
    write_json(output / "layer_report.json", _json_safe_report(result))
    write_json(output / "diagnostic_items.json", list(diagnostic_items))
    return output
