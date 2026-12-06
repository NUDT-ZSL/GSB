"""Reusable end-to-end generation pipeline and run-directory contract."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from .condition import build_condition
from .generation import generate_surface, vertex_records
from .io_utils import write_json
from .shape import load_mesh
from .texture import export_texture
from .validation import build_violation_report


def _file_sha256(path: str | Path) -> str:
    p = Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_generation_run(
    formula_path: str | Path,
    curve_path: str | Path,
    mesh_path: str | Path,
    params_path: str | Path,
    seed: int,
    steps: int,
    out_dir: str | Path,
    texture_size: int = 160,
    candidate_id: str | None = None,
    truth_paths: dict[str, str] | None = None,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    formula_path = Path(formula_path)
    curve_path = Path(curve_path)
    mesh_path = Path(mesh_path)
    params_path = Path(params_path)

    condition = build_condition(formula_path.resolve(), curve_path.resolve())
    mesh = load_mesh(mesh_path)
    from .io_utils import load_json

    params_payload = load_json(params_path)
    result = generate_surface(condition, mesh, params_payload, seed, steps)
    condition["decoded_palette_interval"] = result["palette_interval"]
    condition["palette_interval"] = result["palette_interval"]
    violations = build_violation_report(
        mesh, result["colors"], result["shape_field"], params_payload
    )
    texture = export_texture(
        mesh,
        result["colors"],
        out_dir / "texture.png",
        out_dir / "texture_map.json",
        out_dir / "texture_samples.jsonl",
        max_size=texture_size,
    )

    write_json(out_dir / "condition.json", condition)
    write_json(out_dir / "shape_constraints.json", result["shape_field"])
    write_json(out_dir / "violations.json", violations)
    write_json(
        out_dir / "colors.json",
        {
            "schema": "glaze-colors/v1",
            "vertex_count": mesh.vertex_count,
            "rgb": result["colors"].tolist(),
            "vertices": [
                {"vertex": index, "rgb": color.tolist()}
                for index, color in enumerate(result["colors"])
            ],
        },
    )
    write_json(
        out_dir / "vertices.json",
        {
            "schema": "glaze-vertex-output/v1",
            "vertices": vertex_records(result, mesh),
        },
    )
    write_json(
        out_dir / "generation_log.json",
        {
            "schema": "glaze-generation-log/v1",
            "seed": result["seed"],
            "steps": result["steps"],
            "noise_derivation": "sha256(seed|step|vertex|channel)->[-1,1]",
            "steps_log": result["logs"],
            "final_color_mean_rgb01": result["logs"][-1]["color_mean_rgb01"],
            "final_roughness_mean": result["logs"][-1]["roughness_mean"],
        },
    )

    manifest = {
        "schema": "glaze-run-manifest/v1",
        "candidate_id": candidate_id,
        "seed": int(seed),
        "steps": int(steps),
        "inputs": {
            "formula": str(formula_path.resolve()),
            "curve": str(curve_path.resolve()),
            "mesh": str(mesh_path.resolve()),
            "params": str(params_path.resolve()),
        },
        "input_sha256": {
            "formula": _file_sha256(formula_path),
            "curve": _file_sha256(curve_path),
            "mesh": _file_sha256(mesh_path),
            "params": _file_sha256(params_path),
        },
        "files": {
            "condition": "condition.json",
            "shape_constraints": "shape_constraints.json",
            "colors": "colors.json",
            "vertices": "vertices.json",
            "generation_log": "generation_log.json",
            "violations": "violations.json",
            "texture": "texture.png",
            "texture_map": "texture_map.json",
            "texture_samples": "texture_samples.jsonl",
        },
        "texture": {
            "size": texture["size"],
            "covered_pixel_count": texture["covered_pixel_count"],
            "covered_fraction": texture["covered_fraction"],
        },
        "palette_interval": result["palette_interval"],
        "condition_base_palette_interval": condition["base_palette_interval"],
        "condition_vector_length": len(condition["vector"]),
        "shape_summary": result["shape_field"]["summary"],
        "violation_summary": violations["summary"],
        "dependency_summary": result["dependency"]["summary"],
        "truth": truth_paths or {},
    }
    write_json(out_dir / "run_manifest.json", manifest)
    return {
        "run_dir": str(out_dir),
        "manifest": str(out_dir / "run_manifest.json"),
        "candidate_id": candidate_id,
        "seed": int(seed),
        "steps": int(steps),
        "vertex_count": mesh.vertex_count,
        "face_count": mesh.face_count,
        "texture_size": texture["size"],
        "palette_interval": result["palette_interval"],
        "shape_violations": result["shape_field"]["summary"]["violating_vertex_count"],
        "violation_summary": violations["summary"],
        "generation_log": result["logs"],
        "result": result,
        "violations": violations,
        "mesh": mesh,
        "params_payload": params_payload,
        "condition": condition,
    }


def write_colors_payload(colors: np.ndarray, vertex_count: int) -> dict[str, Any]:
    return {
        "schema": "glaze-colors/v1",
        "vertex_count": vertex_count,
        "rgb": colors.tolist(),
        "vertices": [
            {"vertex": index, "rgb": color.tolist()}
            for index, color in enumerate(colors)
        ],
    }

