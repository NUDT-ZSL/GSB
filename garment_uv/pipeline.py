"""End-to-end garment unwrap, optimization and texture validation pipeline."""

from __future__ import annotations

from typing import Any

import numpy as np

from .distortion import DistortionResult, compute_distortion
from .errors import TopologyError
from .mesh import Mesh, UnwrapConstraints
from .optimize import optimize_seams
from .parametric import UnwrapResult, unwrap_mesh
from .texture import Texture, map_texture_to_surface, seam_texture_report
from .topology import analyze_mesh


def _unwrap_summary(
    mesh: Mesh,
    unwrap: UnwrapResult,
    distortion: DistortionResult,
) -> dict:
    return {
        "unwrap": unwrap.to_dict(),
        "distortion": distortion.to_dict(include_faces=True),
        "seam_length": float(
            sum(
                np.linalg.norm(mesh.vertices[a] - mesh.vertices[b])
                for a, b in unwrap.cut_edges
            )
        ),
        "has_orientation_mix": any(
            component.mixed_orientation for component in unwrap.components
        ),
    }


def run_pipeline(
    mesh: Mesh,
    texture: np.ndarray | Texture,
    *,
    constraints: UnwrapConstraints | None = None,
    optimize: bool = True,
    include_texture_samples: bool = False,
) -> dict[str, Any]:
    constraints = constraints or mesh.constraints
    texture_object = (
        texture
        if isinstance(texture, Texture)
        else Texture.from_array(np.asarray(texture), wrap=constraints.texture_wrap)
    )
    analysis = analyze_mesh(mesh, mesh.seams)

    initial_payload: dict[str, Any]
    try:
        initial_unwrap = unwrap_mesh(mesh, mesh.seams, constraints)
        initial_distortion = compute_distortion(mesh, initial_unwrap, constraints)
        initial_payload = _unwrap_summary(
            mesh, initial_unwrap, initial_distortion
        )
    except TopologyError as exc:
        initial_payload = {
            "error": exc.to_dict(),
            "has_orientation_mix": None,
        }

    if optimize:
        optimization = optimize_seams(mesh, constraints)
        final_unwrap = optimization.final_unwrap
        final_distortion = optimization.final_distortion
        optimization_payload = optimization.to_dict(include_uv=False)
    else:
        final_unwrap = unwrap_mesh(mesh, mesh.seams, constraints)
        final_distortion = compute_distortion(mesh, final_unwrap, constraints)
        optimization_payload = {
            "enabled": False,
            "final_cuts": [list(e) for e in sorted(final_unwrap.cut_edges)],
            "final_seam_length": float(
                sum(
                    np.linalg.norm(mesh.vertices[a] - mesh.vertices[b])
                    for a, b in final_unwrap.cut_edges
                )
            ),
        }

    final_analysis = analyze_mesh(mesh, final_unwrap.cut_edges)
    texture_report = seam_texture_report(
        mesh,
        final_unwrap,
        texture_object,
        constraints,
    )
    surface_mapping = map_texture_to_surface(
        mesh,
        final_unwrap,
        texture_object,
        include_samples=include_texture_samples,
    )
    return {
        "ok": True,
        "mesh_fingerprint": mesh.fingerprint(),
        "constraints": constraints.to_dict(),
        "initial": initial_payload,
        "analysis": analysis,
        "optimization": optimization_payload,
        "final": {
            "analysis": final_analysis,
            **_unwrap_summary(mesh, final_unwrap, final_distortion),
        },
        "texture": {
            "seam_report": texture_report,
            "surface_mapping": surface_mapping,
        },
    }
