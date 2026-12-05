"""Generate the deterministic synthetic preview, gain truth and seam description.

The fixture is designed so the three injected seam causes have separable
signatures:

* ``vignette_residual``: an extra exponential boundary-side shading field that is
  absent from the nominal vignette gain truth.
* ``curve_inconsistency``: adjacent blocks use different gamma/shape curves.
* ``attenuation_mismatch``: adjacent blocks share gamma but use different
  attenuation parameters in the analytic curve family.

Two deliberately invalid block records are included to exercise geometry
validation and the legal-geometry list.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import DEFAULT_SEED
from .io_utils import save_npy, write_json

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = REPO_ROOT / "data"

WIDTH = 1280
HEIGHT = 640
BLOCK_WIDTH = 160

SCENE_OFFSET = 0.55
SCENE_X_SLOPE = 0.018
SCENE_Y_SLOPE = 0.012
VIGNETTE_STRENGTH = 0.28
NOISE_SIGMA = 0.0015


def _curve(gamma: float, attenuation: float) -> dict[str, float | str]:
    return {
        "family": "gamma_attenuation_v1",
        "gamma": gamma,
        "attenuation": attenuation,
        "offset": 0.0,
    }


def strip_block_specs() -> list[dict[str, Any]]:
    """Eight vertical camera/stitch strips with a deliberate curve-state path."""
    curve_states = [
        (1.00, 0.10),  # B01: baseline
        (1.18, 0.10),  # B02: gamma change on E01
        (1.18, 0.32),  # B03: attenuation change on E02
        (1.18, 0.32),  # B04: same curve as B03; E03 has residual
        (0.88, 0.32),  # B05: gamma change on E04
        (0.88, 0.05),  # B06: attenuation change on E05
        (0.88, 0.05),  # B07: same curve as B06; E06 has residual
        (1.12, 0.05),  # B08: gamma change on E07
    ]
    specs: list[dict[str, Any]] = []
    for index, (gamma, attenuation) in enumerate(curve_states):
        block_id = f"B{index + 1:02d}"
        x0 = index * BLOCK_WIDTH
        specs.append({
            "block_id": block_id,
            "rect": [x0, 0, x0 + BLOCK_WIDTH, HEIGHT],
            "closed": True,
            "pixel_space": "half_open",
            "parameter_version": 1,
            "camera_index": index + 1,
            "curve": _curve(gamma, attenuation),
        })
    return specs


def invalid_block_specs() -> list[dict[str, Any]]:
    return [
        {
            "block_id": "B-BAD-OOB",
            "rect": [1200, 0, 1400, HEIGHT],
            "closed": True,
            "pixel_space": "half_open",
            "parameter_version": 1,
            "note": "Deliberately exceeds the 1280 px frame width.",
            "curve": _curve(1.0, 0.1),
        },
        {
            "block_id": "B-BAD-OPEN",
            "rect": [0, 0, 120, 300],
            "closed": False,
            "pixel_space": "half_open",
            "parameter_version": 1,
            "note": "Deliberately marked as an unclosed block boundary.",
            "curve": _curve(1.0, 0.1),
        },
    ]


def boundary_specs() -> list[dict[str, Any]]:
    residual_band = {
        "kind": "exponential_boundary_side_residual",
        "target_block": "",
        "peak_amplitude": 0.09,
        "decay_px": 18.0,
    }
    return [
        {
            "boundary_id": "E01-B01-B02",
            "block_a": "B01", "block_b": "B02",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 160},
            "start": [160, 0], "end": [160, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "curve_inconsistency",
            "injection": {"description": "Gamma 1.00 versus 1.18; attenuation equal."},
        },
        {
            "boundary_id": "E02-B02-B03",
            "block_a": "B02", "block_b": "B03",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 320},
            "start": [320, 0], "end": [320, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "attenuation_mismatch",
            "injection": {"description": "Same gamma 1.18; attenuation 0.10 versus 0.32."},
        },
        {
            "boundary_id": "E03-B03-B04",
            "block_a": "B03", "block_b": "B04",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 480},
            "start": [480, 0], "end": [480, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "vignette_residual",
            "injection": {**residual_band, "target_block": "B04"},
        },
        {
            "boundary_id": "E04-B04-B05",
            "block_a": "B04", "block_b": "B05",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 640},
            "start": [640, 0], "end": [640, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "curve_inconsistency",
            "injection": {"description": "Gamma 1.18 versus 0.88; attenuation equal 0.32."},
        },
        {
            "boundary_id": "E05-B05-B06",
            "block_a": "B05", "block_b": "B06",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 800},
            "start": [800, 0], "end": [800, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "attenuation_mismatch",
            "injection": {"description": "Same gamma 0.88; attenuation 0.32 versus 0.05."},
        },
        {
            "boundary_id": "E06-B06-B07",
            "block_a": "B06", "block_b": "B07",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 960},
            "start": [960, 0], "end": [960, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "vignette_residual",
            "injection": {**residual_band, "target_block": "B07"},
        },
        {
            "boundary_id": "E07-B07-B08",
            "block_a": "B07", "block_b": "B08",
            "orientation": "vertical",
            "line": {"axis": "x", "coordinate": 1120},
            "start": [1120, 0], "end": [1120, HEIGHT],
            "edge_a": "right", "edge_b": "left",
            "length_px": HEIGHT,
            "sample_width_px": 4,
            "threshold": 0.025,
            "injected_cause": "curve_inconsistency",
            "injection": {"description": "Gamma 0.88 versus 1.12; attenuation equal 0.05."},
        },
    ]


def build_description(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "title": "虚拟拍摄棚多机位拼接诊断合成夹具",
        "seed": int(seed),
        "generation": {
            "method": "deterministic_numpy_pillow_fixture",
            "noise_sigma": NOISE_SIGMA,
            "scene_model": "global_diagonal_linear_gradient",
        },
        "frame": {
            "path": "preview.png",
            "width": WIDTH,
            "height": HEIGHT,
            "channels": 3,
            "bit_depth": 8,
            "color_space": "RGB_gray_preview",
        },
        "gain_field": {
            "path": "vignette_gain.npy",
            "format": "numpy.ndarray.float64",
            "shape": [HEIGHT, WIDTH],
            "domain": {"x_min": 0, "x_max": WIDTH, "y_min": 0, "y_max": HEIGHT},
            "role": "illumination_multiplier",
            "formula": "raw_linear = scene_luminance * vignette_gain; corrected = raw / gain",
            "center_gain": 1.0,
            "corner_gain_approx": 1.0 - VIGNETTE_STRENGTH,
        },
        "reference": {
            "center_roi": [560, 240, 720, 400],
            "correction_tolerance": 0.015,
            "seam_threshold_default": 0.025,
            "residual_flat_delta_threshold": 0.010,
            "curve_negligible_delta_threshold": 0.008,
            "curve_param_epsilon": 0.015,
            "analytic_review_tolerance": 0.006,
        },
        "background_model": {
            "kind": "linear_gradient",
            "luminance_offset": SCENE_OFFSET,
            "x_slope": SCENE_X_SLOPE,
            "y_slope": SCENE_Y_SLOPE,
            "coordinate_convention": "pixel_center_normalized_by_full_dimension",
        },
        "blocks": strip_block_specs() + invalid_block_specs(),
        "boundaries": boundary_specs(),
        "ground_truth_note": (
            "boundaries[].injected_cause is injected evaluation truth only; "
            "the production classifier must infer causes from pixels, gain and curves."
        ),
    }


def build_fixture_arrays(description: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    seed = int(description["seed"])
    rng = np.random.default_rng(seed)

    x_centers = np.arange(WIDTH, dtype=np.float64) + 0.5
    y_centers = np.arange(HEIGHT, dtype=np.float64) + 0.5
    x_grid, y_grid = np.meshgrid(x_centers, y_centers)
    x_norm = x_grid / WIDTH
    y_norm = y_grid / HEIGHT
    background = description["background_model"]
    scene = (
        float(background["luminance_offset"])
        + float(background["x_slope"]) * (x_norm - 0.5)
        + float(background["y_slope"]) * (y_norm - 0.5)
    )

    radius_x = (x_grid - WIDTH / 2.0) / (WIDTH / 2.0)
    radius_y = (y_grid - HEIGHT / 2.0) / (HEIGHT / 2.0)
    normalized_radius_squared = (radius_x * radius_x + radius_y * radius_y) / 2.0
    gain = 1.0 - VIGNETTE_STRENGTH * normalized_radius_squared
    gain = np.clip(gain, 0.68, 1.0)

    raw_linear = scene * gain
    raw_linear += rng.normal(0.0, NOISE_SIGMA, size=(HEIGHT, WIDTH))

    for boundary in description["boundaries"]:
        injection = boundary.get("injection", {})
        if boundary["injected_cause"] != "vignette_residual":
            continue
        target_id = injection.get("target_block")
        target = next(
            block for block in description["blocks"]
            if block["block_id"] == target_id and block.get("closed", True) is True
        )
        x0, y0, x1, y1 = target["rect"]
        coordinate = int(boundary["line"]["coordinate"])
        amplitude = float(injection["peak_amplitude"])
        decay = float(injection["decay_px"])
        if boundary["block_b"] == target_id:
            target_columns = np.arange(x0, x1, dtype=np.float64)
            distance = np.maximum(target_columns - coordinate, 0.0)
        elif boundary["block_a"] == target_id:
            target_columns = np.arange(x0, x1, dtype=np.float64)
            distance = np.maximum(coordinate - 1.0 - target_columns, 0.0)
        else:  # pragma: no cover - fixture is constrained
            raise RuntimeError(f"residual target {target_id} is not on boundary")
        residual_profile = (1.0 - amplitude * np.exp(-distance / decay))[None, :]
        raw_linear[y0:y1, x0:x1] *= residual_profile

    raw_u8 = np.clip(np.rint(raw_linear * 255.0), 0, 255).astype(np.uint8)
    preview_rgb = np.repeat(raw_u8[:, :, None], 3, axis=2)
    return preview_rgb, gain.astype(np.float64)


def generate_fixture(data_dir: str | Path = DEFAULT_DATA_DIR,
                    seed: int = DEFAULT_SEED) -> dict[str, Path]:
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    description = build_description(seed)
    preview_rgb, gain = build_fixture_arrays(description)

    preview_path = data_path / "preview.png"
    gain_path = data_path / "vignette_gain.npy"
    description_path = data_path / "block_boundaries.json"

    Image.fromarray(preview_rgb, mode="RGB").save(preview_path, format="PNG", optimize=True)
    save_npy(gain_path, gain)
    write_json(description_path, description)
    return {
        "preview": preview_path,
        "gain": gain_path,
        "description": description_path,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    paths = generate_fixture(args.data_dir, args.seed)
    for label, path in paths.items():
        print(f"generated {label}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
