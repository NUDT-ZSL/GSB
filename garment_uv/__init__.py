"""Garment UV unwrapping, seam optimization and texture seam validation."""

from .distortion import DistortionResult, compute_distortion
from .errors import (
    ConstraintError,
    GarmentUVError,
    MeshDegenerateError,
    MeshIndexError,
    MeshManifoldError,
    RecordNotFoundError,
    SeamError,
    TextureError,
    TopologyError,
    VersionError,
)
from .generate import SAMPLE_NAMES, GeneratedSample, generate_all, generate_sample
from .mesh import (
    Mesh,
    UnwrapConstraints,
    create_mesh,
    load_mesh,
    mesh_fingerprint,
    write_mesh_json,
)
from .optimize import OptimizationResult, evaluate_cuts, optimize_seams
from .parametric import UnwrapResult, unwrap_mesh
from .pipeline import run_pipeline
from .storage import RECORD_VERSION, RecordStore
from .texture import Texture, map_texture_to_surface, seam_texture_report
from .topology import Component, analyze_mesh, split_components

read_mesh = load_mesh
unwrap = unwrap_mesh
generate_samples = generate_all
split_mesh = split_components

__all__ = [
    "Component",
    "ConstraintError",
    "DistortionResult",
    "GarmentUVError",
    "GeneratedSample",
    "Mesh",
    "MeshDegenerateError",
    "MeshIndexError",
    "MeshManifoldError",
    "OptimizationResult",
    "RECORD_VERSION",
    "RecordNotFoundError",
    "RecordStore",
    "SAMPLE_NAMES",
    "SeamError",
    "Texture",
    "TextureError",
    "TopologyError",
    "UnwrapConstraints",
    "UnwrapResult",
    "VersionError",
    "analyze_mesh",
    "compute_distortion",
    "create_mesh",
    "evaluate_cuts",
    "generate_all",
    "generate_samples",
    "generate_sample",
    "load_mesh",
    "map_texture_to_surface",
    "mesh_fingerprint",
    "optimize_seams",
    "read_mesh",
    "run_pipeline",
    "seam_texture_report",
    "split_components",
    "split_mesh",
    "unwrap",
    "unwrap_mesh",
    "write_mesh_json",
]
