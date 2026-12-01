"""Static configuration: paths, fixed seed and declared tolerances."""
from __future__ import annotations

from pathlib import Path

SCHEMA_VERSION = "1.0"
SEED = 20261202

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
GRAPHS_DIR = DATA_DIR / "graphs"
REFERENCE_DIR = DATA_DIR / "reference"
OUTPUTS_DIR = REPO_ROOT / "outputs"

MAIN_GRAPH_NAME = "room_graph_seed.json"
BOUNDARY_GRAPH_NAME = "manual_log_boundary.json"
BOUNDARY_NAIVE_NAME = "manual_log_boundary_naive_fused.json"
FP_GRAPH_NAME = "manual_fp_accum.json"
INVALID_LOG_NAME = "invalid_log_domain.json"
INVALID_REF_NAME = "invalid_bad_reference.json"
INVALID_SHAPE_NAME = "invalid_zero_shape.json"
MATERIAL_VARIANT_NAME = "room_graph_material_changed.json"
MIC_VARIANT_NAME = "room_graph_mic_changed.json"

# Declared tolerance for the analytic-vs-central-difference ledger check.
DEFAULT_CHECK_TOL = {
    "rtol": 1e-6,
    "atol": 1e-9,
    "fd_step": 1e-6,
    "step_rule": "relative_h_times_max_one_abs_value",
}

# Tolerance for fused-vs-original consistency outside covered nodes.
EQUIV_TOL = {"rtol": 1e-9, "atol": 1e-12}

# Central-difference step sweep used by finite-precision attribution.
FD_SWEEP_STEPS = [1e-2, 1e-4, 1e-6]

# A log input whose absolute value is at/below this is treated as a boundary
# (domain-edge) intermediate even when a floor keeps the graph finite.
LOG_BOUNDARY_ABS = 1e-6


class ErrorCode:
    """Business error codes emitted with operator/node identifiers."""

    SCHEMA = "ACG-E-SCHEMA"
    REF_CLOSURE = "ACG-E-REF-CLOSURE"
    SHAPE_POSITIVE = "ACG-E-SHAPE-POSITIVE"
    SHAPE_MISMATCH = "ACG-E-SHAPE-MISMATCH"
    UNKNOWN_OP = "ACG-E-UNKNOWN-OP"
    LOG_DOMAIN = "ACG-E-LOG-DOMAIN"
    VALUE_DOMAIN = "ACG-E-VALUE-DOMAIN"
    EMPTY_GRAPH = "ACG-E-EMPTY-GRAPH"
