"""Parametric deterministic road-scene renderer.

The same renderer is used by the deterministic sample generator and by the
latent decoder in the completion pipeline, so a decoded frame reconstructed
from recovered render parameters follows exactly the same drawing rules as the
synthetic inspection video.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ROAD_BASE_COLOR = (102, 104, 108)


def _dedicated_rng(seed: int, salt: int) -> np.random.Generator:
    return np.random.default_rng((int(seed) * 1_000_003 + int(salt)) & 0x7FFFFFFF)


def build_background(
    seed: int,
    height: int,
    width: int,
    mottle_blobs: int = 96,
    grain_sigma: float = 4.2,
    tree_shadow: bool = True,
    pothole: bool = True,
) -> np.ndarray:
    """Build the static road surface: base color, mottled patches, grain, shadow."""
    rng = _dedicated_rng(seed, 101)
    image = np.zeros((height, width, 3), dtype=np.float64)
    image[:] = ROAD_BASE_COLOR

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)

    # Broad, soft mottled wear patches (deterministic blob field).
    field = np.zeros((height, width), dtype=np.float64)
    for _ in range(mottle_blobs):
        center_y = rng.uniform(-height * 0.1, height * 1.1)
        center_x = rng.uniform(-width * 0.1, width * 1.1)
        radius = rng.uniform(5.0, 30.0)
        amplitude = rng.uniform(-26.0, 26.0)
        dist2 = (yy - center_y) ** 2 + (xx - center_x) ** 2
        field += amplitude * np.exp(-dist2 / (2.0 * radius * radius))
    image += field[..., None]

    # Fine deterministic grain, fixed for every frame of the clip.
    grain = rng.normal(0.0, grain_sigma, size=(height, width, 3))
    image += grain

    # Aggregate speckles: small high-contrast mineral dots on the pavement.
    speckle_count = int(height * width / 22)
    speck_y = rng.integers(0, height, size=speckle_count)
    speck_x = rng.integers(0, width, size=speckle_count)
    speck_offset = rng.uniform(-34.0, 34.0, size=(speckle_count, 1))
    image[speck_y, speck_x, :] += speck_offset
    speck_y2 = np.clip(speck_y + 1, 0, height - 1)
    image[speck_y2, speck_x, :] += speck_offset * 0.6

    # A static pothole-like dark irregular patch with a faint worn rim.
    if pothole:
        pot_y = rng.uniform(height * 0.62, height * 0.80)
        pot_x = rng.uniform(width * 0.30, width * 0.55)
        pot_r = rng.uniform(9.0, 15.0)
        irregular = 1.0 + 0.22 * np.sin(yy * 0.9 + rng.uniform(0, 6)) * np.cos(xx * 0.7)
        pot_dist = np.sqrt((yy - pot_y) ** 2 + (xx - pot_x) ** 2) / (pot_r * irregular)
        pit_mask = np.clip(1.0 - pot_dist, 0.0, 1.0)
        rim_mask = np.clip(1.0 - np.abs(pot_dist - 1.12) / 0.18, 0.0, 1.0)
        image *= 1.0 - 0.55 * pit_mask[..., None]
        image += rim_mask[..., None] * np.array([26.0, 24.0, 20.0])

    # Tree-shadow cluster: several overlapping soft dark blobs in one area.
    if tree_shadow:
        shadow_alpha = np.zeros((height, width), dtype=np.float64)
        cluster_y = rng.uniform(height * 0.05, height * 0.30)
        cluster_x = rng.uniform(width * 0.62, width * 0.92)
        for _ in range(7):
            center_y = cluster_y + rng.uniform(-26.0, 26.0)
            center_x = cluster_x + rng.uniform(-34.0, 34.0)
            radius = rng.uniform(16.0, 42.0)
            alpha = rng.uniform(0.10, 0.24)
            dist2 = (yy - center_y) ** 2 + (xx - center_x) ** 2
            shadow_alpha += alpha * np.exp(-dist2 / (2.0 * radius * radius))
        shadow_alpha = np.clip(shadow_alpha, 0.0, 0.42)
        image *= 1.0 - shadow_alpha[..., None]

    return np.clip(np.round(image), 0, 255).astype(np.uint8)


def _shade(color: np.ndarray, factor: float, add: int = 0) -> np.ndarray:
    return np.clip(np.round(color.astype(np.float64) * factor + add), 0, 255).astype(np.uint8)


def draw_block(
    frame: np.ndarray,
    top_left_x: float,
    top_left_y: float,
    width: int,
    height: int,
    color: tuple[int, int, int] | np.ndarray,
) -> np.ndarray:
    """Draw a moving foreground block with border and an interior marker."""
    image = frame
    frame_h, frame_w = image.shape[:2]
    x0 = int(round(float(top_left_x)))
    y0 = int(round(float(top_left_y)))
    x1 = min(x0 + int(width), frame_w)
    y1 = min(y0 + int(height), frame_h)
    x0c = max(x0, 0)
    y0c = max(y0, 0)
    if x1 <= x0c or y1 <= y0c:
        return image

    base = np.asarray(color, dtype=np.uint8).reshape(3)
    border = _shade(base, 0.42)
    marker = _shade(base, 0.55, add=108)

    image[y0c:y1, x0c:x1] = base
    thickness = 2
    if y1 - y0c >= 2 * thickness and x1 - x0c >= 2 * thickness:
        image[y0c:y0c + thickness, x0c:x1] = border
        image[y1 - thickness:y1, x0c:x1] = border
        image[y0c:y1, x0c:x0c + thickness] = border
        image[y0c:y1, x1 - thickness:x1] = border
        marker_w = max(4, width // 5)
        marker_h = max(3, height // 4)
        mx = x0c + max(3, width // 6)
        my = y0c + max(3, height // 5)
        image[my:my + marker_h, mx:mx + marker_w] = marker
        stripe_y = y1 - max(4, height // 4)
        image[stripe_y:stripe_y + 2, x0c + 4:x1 - 4] = border
    return image


@dataclass
class MovingBlock:
    """A deterministic foreground block with optional piecewise motion."""

    color: tuple[int, int, int]
    width: int
    height: int
    x0: float
    y0: float
    vx: float
    vy: float
    turn_frame: int | None = None
    vx2: float = 0.0
    vy2: float = 0.0

    def position_at(self, frame_index: int) -> tuple[float, float]:
        t = int(frame_index)
        if self.turn_frame is None or t <= self.turn_frame:
            return self.x0 + self.vx * t, self.y0 + self.vy * t
        anchor_x = self.x0 + self.vx * self.turn_frame
        anchor_y = self.y0 + self.vy * self.turn_frame
        delta = t - self.turn_frame
        return anchor_x + self.vx2 * delta, anchor_y + self.vy2 * delta

    def motion_vector_at(self, frame_index: int) -> tuple[float, float]:
        """Displacement from frame ``t`` to frame ``t+1`` (true per-frame vector)."""
        x_now, y_now = self.position_at(frame_index)
        x_next, y_next = self.position_at(frame_index + 1)
        return x_next - x_now, y_next - y_now


def render_frame(background: np.ndarray, block: MovingBlock | None, frame_index: int) -> np.ndarray:
    frame = background.copy()
    if block is not None:
        x, y = block.position_at(frame_index)
        draw_block(frame, x, y, block.width, block.height, block.color)
    return frame
