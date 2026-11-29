from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .model import BLEND_MODES, ChapterProject, Layer


MODE_CODES = {mode: code for code, mode in enumerate(BLEND_MODES)}


@dataclass
class CompositeResult:
    rgba: np.ndarray
    premultiplied: np.ndarray
    contributions: np.ndarray | None
    weighted_source: np.ndarray | None
    layer_ids: list[str]
    layer_modes: list[str]
    layer_opacities: list[float]

    def summary(self) -> dict:
        alpha = self.premultiplied[:, :, 3]
        rgb = self.rgba[:, :, :3]
        return {
            "shape": [int(self.rgba.shape[1]), int(self.rgba.shape[0])],
            "layer_count": len(self.layer_ids),
            "alpha": {
                "min": round(float(alpha.min()), 8),
                "max": round(float(alpha.max()), 8),
                "mean": round(float(alpha.mean()), 8),
            },
            "rgb": {
                "min": round(float(rgb.min()), 8),
                "max": round(float(rgb.max()), 8),
                "mean": round(float(rgb.mean()), 8),
            },
            "ledger_captured": self.contributions is not None,
        }


def blend_rgb(
    mode: str, backdrop_straight: np.ndarray, source_straight: np.ndarray
) -> np.ndarray:
    if mode == "normal":
        blended = source_straight
    elif mode == "multiply":
        blended = backdrop_straight * source_straight
    elif mode == "screen":
        blended = (
            backdrop_straight
            + source_straight
            - backdrop_straight * source_straight
        )
    elif mode == "add":
        blended = backdrop_straight + source_straight
    else:
        raise ValueError(f"Unsupported blend mode: {mode}")
    return np.clip(blended, 0.0, 1.0)


def _composite_layers(
    layers: Iterable[Layer],
    height: int,
    width: int,
    capture_ledger: bool,
) -> CompositeResult:
    layers = list(layers)
    premultiplied = np.zeros((height, width, 4), dtype=np.float32)
    contributions = (
        np.zeros((len(layers), height, width, 4), dtype=np.float32)
        if capture_ledger
        else None
    )
    weighted_source = (
        np.zeros((len(layers), height, width, 4), dtype=np.float32)
        if capture_ledger
        else None
    )

    for index, layer in enumerate(layers):
        source = layer.pixels
        source_rgb = source[:, :, :3]
        source_alpha = np.clip(
            source[:, :, 3] * np.float32(layer.opacity), 0.0, 1.0
        )
        backdrop_alpha = premultiplied[:, :, 3]
        backdrop_rgb = np.zeros_like(source_rgb)
        np.divide(
            premultiplied[:, :, :3],
            backdrop_alpha[:, :, None],
            out=backdrop_rgb,
            where=backdrop_alpha[:, :, None] > 1.0e-8,
        )

        blended = blend_rgb(layer.blend_mode, backdrop_rgb, source_rgb)
        effective_source = (
            (1.0 - backdrop_alpha[:, :, None]) * source_rgb
            + backdrop_alpha[:, :, None] * blended
        )
        next_alpha = source_alpha + backdrop_alpha * (1.0 - source_alpha)
        next_premultiplied_rgb = np.clip(
            premultiplied[:, :, :3] * (1.0 - source_alpha[:, :, None])
            + effective_source * source_alpha[:, :, None],
            0.0,
            next_alpha[:, :, None],
        )
        next_rgba = np.zeros((height, width, 4), dtype=np.float32)
        next_rgba[:, :, 3] = next_alpha
        np.divide(
            next_premultiplied_rgb,
            next_alpha[:, :, None],
            out=next_rgba[:, :, :3],
            where=next_alpha[:, :, None] > 1.0e-8,
        )

        if capture_ledger and contributions is not None and weighted_source is not None:
            contributions[index, :, :, :3] = (
                next_premultiplied_rgb - premultiplied[:, :, :3]
            )
            contributions[index, :, :, 3] = next_alpha - backdrop_alpha
            weighted_source[index, :, :, :3] = (
                source_rgb * source_alpha[:, :, None]
            )
            weighted_source[index, :, :, 3] = source_alpha

        premultiplied = np.dstack([next_premultiplied_rgb, next_alpha]).astype(
            np.float32
        )

    rgba = np.zeros((height, width, 4), dtype=np.float32)
    rgba[:, :, 3] = premultiplied[:, :, 3]
    np.divide(
        premultiplied[:, :, :3],
        premultiplied[:, :, 3:4],
        out=rgba[:, :, :3],
        where=premultiplied[:, :, 3:4] > 1.0e-8,
    )
    return CompositeResult(
        rgba=rgba,
        premultiplied=premultiplied,
        contributions=contributions,
        weighted_source=weighted_source,
        layer_ids=[layer.layer_id for layer in layers],
        layer_modes=[layer.blend_mode for layer in layers],
        layer_opacities=[layer.opacity for layer in layers],
    )


def composite_premultiplied(
    project: ChapterProject, capture_ledger: bool = True
) -> CompositeResult:
    return _composite_layers(
        project.layers,
        height=project.height,
        width=project.width,
        capture_ledger=capture_ledger,
    )


def composite_layer_subset(
    project: ChapterProject,
    stop_before: int | None = None,
    capture_ledger: bool = False,
) -> CompositeResult:
    layers = project.layers if stop_before is None else project.layers[:stop_before]
    return _composite_layers(
        layers,
        height=project.height,
        width=project.width,
        capture_ledger=capture_ledger,
    )


def recompute_roi(
    project: ChapterProject, roi: tuple[int, int, int, int]
) -> CompositeResult:
    y0, y1, x0, x1 = roi
    cropped_layers = [
        Layer(
            layer_id=layer.layer_id,
            name=layer.name,
            category=layer.category,
            blend_mode=layer.blend_mode,
            opacity=layer.opacity,
            pixels=layer.pixels[y0:y1, x0:x1].copy(),
        )
        for layer in project.layers
    ]
    return _composite_layers(
        cropped_layers,
        height=y1 - y0,
        width=x1 - x0,
        capture_ledger=False,
    )


def composite_unpremultiplied_naive(project: ChapterProject) -> CompositeResult:
    """Deliberately straight-alpha reference pipeline used for spill detection.

    RGB is interpolated directly without first associating it with alpha.  This
    is a common asset-pipeline mistake: it looks correct for fully opaque
    canvases but leaks color whenever a translucent backdrop or edge is present.
    """
    height, width = project.height, project.width
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    alpha = np.zeros((height, width), dtype=np.float32)
    for layer in project.layers:
        source_rgb = layer.pixels[:, :, :3]
        source_alpha = np.clip(
            layer.pixels[:, :, 3] * np.float32(layer.opacity), 0.0, 1.0
        )
        blended = blend_rgb(layer.blend_mode, rgb, source_rgb)
        next_alpha = alpha + source_alpha * (1.0 - alpha)
        next_rgb = rgb * (1.0 - source_alpha[:, :, None]) + (
            blended * source_alpha[:, :, None]
        )
        first_layer = alpha <= 1.0e-8
        has_source = source_alpha > 1.0e-8
        next_rgb[first_layer & has_source] = source_rgb[first_layer & has_source]
        rgb = np.clip(next_rgb, 0.0, 1.0)
        alpha = np.clip(next_alpha, 0.0, 1.0)
    rgba = np.dstack([rgb, alpha]).astype(np.float32)
    premultiplied = np.dstack([rgb * alpha[:, :, None], alpha]).astype(np.float32)
    return CompositeResult(
        rgba=rgba,
        premultiplied=premultiplied,
        contributions=None,
        weighted_source=None,
        layer_ids=[layer.layer_id for layer in project.layers],
        layer_modes=[layer.blend_mode for layer in project.layers],
        layer_opacities=[layer.opacity for layer in project.layers],
    )


def reconstruct_from_ledger(
    contributions: np.ndarray, starting_state: np.ndarray | None = None
) -> np.ndarray:
    shape = contributions.shape[1:]
    if starting_state is None:
        reconstructed = np.zeros(shape, dtype=np.float64)
    else:
        reconstructed = starting_state.astype(np.float64)
    for index in range(contributions.shape[0]):
        reconstructed += contributions[index].astype(np.float64)
    return reconstructed

