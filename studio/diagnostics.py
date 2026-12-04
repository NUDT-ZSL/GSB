"""Diagnostic views shared by the visual report and numeric report.

Every rendered panel is keyed by the same ``sample_id`` as the JSON metrics.
Views are assembled purely with NumPy and Pillow: heat-maps are computed as
arrays, and boundary / defect overlays are drawn by direct pixel writes so no
extra plotting dependency is required.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .compositing import CompositeResult
from .edge_analysis import EdgeReport
from .imageio import save_rgb
from .inversion import InversionResult
from .model import SampleModel


def _heat(values: np.ndarray, gain: float = 4.0) -> np.ndarray:
    """Blue -> cyan -> yellow -> red heat-map of a [0,1] scalar field."""
    v = np.clip(values * gain, 0.0, 1.0)
    r = np.clip(1.5 - np.abs(v - 0.9) * 4.0, 0, 1)
    g = np.clip(1.5 - np.abs(v - 0.6) * 4.0, 0, 1)
    b = np.clip(1.5 - np.abs(v - 0.25) * 4.0, 0, 1)
    return np.dstack([r, g, b])


def _boundary(mask: np.ndarray) -> np.ndarray:
    up = np.zeros_like(mask); up[1:, :] = mask[:-1, :]
    down = np.zeros_like(mask); down[:-1, :] = mask[1:, :]
    left = np.zeros_like(mask); left[:, 1:] = mask[:, :-1]
    right = np.zeros_like(mask); right[:, :-1] = mask[:, 1:]
    inner = mask & ~(up & down & left & right)
    outer = (~mask) & (up | down | left | right)
    return inner | outer


def _overlay_boundary(rgb: np.ndarray, mask: np.ndarray, color=(1.0, 1.0, 1.0)) -> np.ndarray:
    out = rgb.copy()
    out[_boundary(mask)] = np.array(color)
    return out


def _tile(title: str, rgb: np.ndarray, title_h: int = 16) -> np.ndarray:
    h, w = rgb.shape[:2]
    canvas = np.zeros((h + title_h, w, 3), dtype=np.float64)
    canvas[title_h:] = np.clip(rgb, 0, 1)
    img = Image.fromarray((canvas * 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, w, title_h - 1], fill=(32, 32, 32))
    draw.text((3, 3), title, fill=(235, 235, 235))
    return np.asarray(img).astype(np.float64) / 255.0


def _row(tiles: list[np.ndarray], gap: int = 6) -> np.ndarray:
    height = max(t.shape[0] for t in tiles)
    width = sum(t.shape[1] for t in tiles) + gap * (len(tiles) - 1)
    row = np.zeros((height, width, 3))
    x = 0
    for tile in tiles:
        row[: tile.shape[0], x : x + tile.shape[1]] = tile
        x += tile.shape[1] + gap
    return row


def _label_color_map(labels: np.ndarray) -> np.ndarray:
    palette = {
        0: (0.05, 0.05, 0.08),
        1: (0.95, 0.35, 0.25),   # strong transmission -> red
        2: (0.95, 0.80, 0.30),   # medium -> amber
        3: (0.30, 0.65, 0.95),   # weak -> blue
    }
    out = np.zeros(labels.shape + (3,))
    for code, color in palette.items():
        out[labels == code] = color
    return out


def render_alpha_panel(model: SampleModel, result: InversionResult,
                       edge: EdgeReport, out_path: str | Path) -> None:
    alpha_rgb = np.repeat(result.alpha[..., None], 3, axis=2)
    transition = result.band_masks["edge_transition"] | result.band_masks["transparent"]
    transition_view = np.repeat(transition.astype(float)[..., None], 3, axis=2)
    residual_view = _heat(edge.residual_map)
    residual_view[edge.monotonic_mask] = (0.4, 1.0, 0.4)
    tiles = [
        _tile("capture + silhouette", _overlay_boundary(model.capture, model.mask)),
        _tile("estimated alpha", alpha_rgb),
        _tile("transition bands", transition_view),
        _tile("transmission grade", _label_color_map(result.transmission_labels)),
        _tile("residual / monotonicity", residual_view),
    ]
    save_rgb(out_path, _row(tiles))


def render_composite_panel(model: SampleModel, result: InversionResult,
                           composites: list[CompositeResult], edge: EdgeReport,
                           out_path: str | Path) -> None:
    tiles = [_tile("original capture", model.capture)]
    for comp in composites:
        view = comp.composite.copy()
        view[comp.over_limit_mask] = (1.0, 0.0, 1.0)
        view = _overlay_boundary(view, model.mask, color=(1.0, 1.0, 1.0))
        # mark residual halo blocks directly on the composite edge
        view[edge.residual_mask & ~model.mask] = (1.0, 0.55, 0.0)
        tag = f"bg{comp.index} dE95={comp.stats['p95']:.3f}"
        tiles.append(_tile(tag, view))
    heat = _heat(_max_across(composites, "delta_e"))
    tiles.append(_tile("max delta-E heat", heat))
    save_rgb(out_path, _row(tiles))


def _max_across(composites: list[CompositeResult], attr: str) -> np.ndarray:
    return np.maximum.reduce([getattr(c, attr) for c in composites])
