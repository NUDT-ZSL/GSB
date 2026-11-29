"""Project-wide constants and deterministic scene parameters."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LayerSpec:
    layer_id: int
    name: str
    min_psnr: float
    min_ssim: float


WIDTH = 160
HEIGHT = 120
N_FRAMES = 30
FPS = 5
BLOCK_SIZE = 8
SEED = 20261130

SHOTS = (
    {"shot_id": 0, "start_frame": 0, "end_frame": 9},
    {"shot_id": 1, "start_frame": 10, "end_frame": 19},
    {"shot_id": 2, "start_frame": 20, "end_frame": 29},
)

LAYERS = (
    LayerSpec(0, "metal_interconnect", 34.0, 0.90),
    LayerSpec(1, "dielectric", 42.0, 0.97),
    LayerSpec(2, "passivation", 35.0, 0.92),
)

QSTEP_CANDIDATES = (2, 4, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64)
MASK_JUMP_RELATIVE_THRESHOLD = 0.045
MASK_JUMP_MIN_PIXELS = 80
BUDGET_DEMAND_FRACTION = 0.91

BACKGROUND_RGB = (7, 11, 18)

BASE_PALETTES = {
    0: [
        {"name": "interconnect", "rgb": [151, 83, 45]},
        {"name": "trace", "rgb": [238, 177, 91]},
        {"name": "via", "rgb": [250, 226, 157]},
        {"name": "barrier", "rgb": [90, 126, 139]},
    ],
    1: [
        {"name": "ild", "rgb": [37, 70, 99]},
        {"name": "field", "rgb": [48, 91, 123]},
        {"name": "liner", "rgb": [27, 53, 75]},
    ],
    2: [
        {"name": "passivation", "rgb": [29, 91, 72]},
        {"name": "rim", "rgb": [63, 136, 105]},
        {"name": "opening", "rgb": [196, 216, 104]},
    ],
}

# Layer-specific alpha weights, initially one value per shot.
BASE_BLEND_ALPHAS = {
    0: [0.94, 0.94, 0.94],
    1: [0.85, 0.85, 0.85],
    2: [0.88, 0.88, 0.88],
}

REVISION_PALETTE_UPDATES = (
    {
        "layer_id": 0,
        "frame_start": 16,
        "frame_end": 23,
        "palette_version": 2,
        "palette": [
            {"name": "interconnect", "rgb": [171, 78, 49]},
            {"name": "trace", "rgb": [255, 209, 111]},
            {"name": "via", "rgb": [255, 239, 180]},
            {"name": "barrier", "rgb": [101, 145, 157]},
        ],
    },
    {
        "layer_id": 2,
        "frame_start": 26,
        "frame_end": 29,
        "palette_version": 2,
        "palette": [
            {"name": "passivation", "rgb": [32, 102, 79]},
            {"name": "rim", "rgb": [80, 160, 119]},
            {"name": "opening", "rgb": [213, 230, 122]},
        ],
    },
)

REVISION_BLEND_UPDATES = (
    {
        "layer_id": 1,
        "frame_start": 10,
        "frame_end": 19,
        "blend_version": 2,
        "alpha": 0.72,
    },
)
