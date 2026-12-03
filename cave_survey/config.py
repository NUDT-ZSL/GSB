"""Global configuration for the deterministic cave-survey tool."""

from __future__ import annotations

import os
from dataclasses import dataclass, asdict

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA_DIR = os.path.join(REPO_ROOT, "data", "generated")
DEFAULT_RUN_DIR = os.path.join(REPO_ROOT, "outputs", "runs")
DEFAULT_DB_PATH = os.path.join(REPO_ROOT, "cave_survey.db")
DEFAULT_REPORT_DIR = os.path.join(REPO_ROOT, "outputs")

# Structure / cell tags stored per face and per boundary source.
TAG_MAIN = 0
TAG_RECESS = 1
TAG_ROCK = 2
TAG_BRANCH = 3
TAG_SATELLITE = 4

TAG_NAMES = {
    TAG_MAIN: "main_passage",
    TAG_RECESS: "recess",
    TAG_ROCK: "protruding_rock",
    TAG_BRANCH: "branch_entrance",
    TAG_SATELLITE: "satellite_rock",
}

# Boundary source codes used in the boundary-source buffer / web overlay.
SRC_NONE = 0
SRC_RECESS = 1
SRC_ROCK = 2
SRC_BRANCH = 3

SOURCE_NAMES = {
    SRC_RECESS: "凹腔轮廓",
    SRC_ROCK: "突岩投影边缘",
    SRC_BRANCH: "支洞入口",
}
SOURCE_KEYS = {
    SRC_RECESS: "recess",
    SRC_ROCK: "rock",
    SRC_BRANCH: "branch",
}

# Degenerate-pixel reason codes.
DEGEN_OK = 0
DEGEN_NO_COVERAGE = 1
DEGEN_ZERO_DERIV_NORMAL = 2
DEGEN_NEEDLE_TRI = 3

DEGEN_REASONS = {
    DEGEN_OK: "ok",
    DEGEN_NO_COVERAGE: "pixel has no triangle coverage",
    DEGEN_ZERO_DERIV_NORMAL: "zero-length screen-space derivative when recovering normal",
    DEGEN_NEEDLE_TRI: "covering triangle is a needle (near-zero area)",
}


@dataclass(frozen=True)
class Config:
    seed: int = 20261203

    # AO sampling.
    samples: int = 128          # deterministic low-discrepancy hemisphere directions
    radius: float = 1.6         # sampling radius in metres
    steps: int = 16             # march steps per direction within radius
    contact_radius: float = 0.5  # close-range radius for contact-shadow mask
    contact_threshold: float = 0.10  # min short-range blocked fraction for contact mask
    depth_bias: float = 0.025   # metres, depth-comparison bias
    normal_bias: float = 0.02   # metres, origin offset along surface normal

    # Noise / denoise.
    filter_radius: int = 2      # bilateral window radius in pixels
    sigma_space: float = 1.4    # spatial Gaussian sigma (pixels)
    sigma_range: float = 0.10   # AO-value range sigma (edge preservation)

    # Boundary detection.
    grad_threshold: float = 0.16  # AO-gradient magnitude (per pixel) threshold
    min_boundary_len: int = 10    # minimum connected boundary length in pixels
    anchor_match_tol_px: float = 6.0

    # Acceptance tolerances.
    truth_tol: float = 0.12
    boundary_anchor_tol_px: float = 5.0
    incremental_equal: bool = True

    # Generator resolution (kept here so byte-identical runs share settings).
    n_rings: int = 81
    n_section: int = 48
    n_points: int = 14000

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_CONFIG = Config()
