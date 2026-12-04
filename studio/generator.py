"""Deterministic local sample generator.

Every random decision derives from a fixed :class:`numpy.random.Generator`
seeded from a constant, so regeneration is bit-for-bit reproducible.  The
generator embeds the exact ground-truth alpha and transmission maps used to
render each capture; the processing pipeline never reads those while
estimating, and the acceptance suite uses them to score inversion accuracy.

Two shooting versions are emitted per product: ``v1`` injects the realistic
defects described in the brief (outer halo, alpha non-monotonic dip, local
background bleed) while ``v2`` is the clean re-shoot with identical geometry,
which gives the version-comparison feature something meaningful to measure.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .imageio import save_gray, save_mask, save_rgb

HEIGHT = 192
WIDTH = 160

# Anchors are deliberately separated from every shooting / catalog background
# so the linear un-mixing system stays well conditioned.
GLASS_TINT = np.array([0.62, 0.78, 0.74])
PLASTIC_TINT = np.array([0.86, 0.70, 0.45])
GLASS_TINT_2 = np.array([0.70, 0.72, 0.88])

CATALOG_BACKGROUNDS = [
    [0.96, 0.96, 0.94],   # catalog warm white
    [0.12, 0.14, 0.18],   # catalog charcoal
    [0.20, 0.45, 0.62],   # catalog blue
]

SOLID_BG = np.array([0.82, 0.80, 0.76])
GRAD_A = np.array([0.70, 0.83, 0.86])
GRAD_B = np.array([0.90, 0.75, 0.80])


@dataclass
class ProductSpec:
    product: str
    shape: str            # "ellipse" | "rounded_rect"
    tint: np.ndarray
    background_type: str
    seed: int


PRODUCTS = [
    ProductSpec("glass_cup", "ellipse", GLASS_TINT, "solid", 101),
    ProductSpec("plastic_box", "rounded_rect", PLASTIC_TINT, "gradient", 202),
    ProductSpec("glass_cup_blue", "ellipse", GLASS_TINT_2, "gradient", 303),
]


def _background_plate(kind: str) -> np.ndarray:
    plate = np.zeros((HEIGHT, WIDTH, 3), dtype=np.float64)
    if kind == "solid":
        plate[:] = SOLID_BG
        return plate
    ys = np.linspace(0.0, 1.0, HEIGHT)[:, None]
    xs = np.linspace(0.0, 1.0, WIDTH)[None, :]
    t = (0.6 * xs + 0.4 * ys)[..., None]
    return np.clip(GRAD_A[None, None, :] * (1.0 - t) + GRAD_B[None, None, :] * t, 0, 1)


def _shape_mask(shape: str, rng: np.random.Generator) -> np.ndarray:
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    cx = WIDTH * (0.5 + 0.04 * (rng.random() - 0.5))
    cy = HEIGHT * (0.5 + 0.04 * (rng.random() - 0.5))
    rx = WIDTH * (0.34 + 0.03 * (rng.random() - 0.5))
    ry = HEIGHT * (0.40 + 0.03 * (rng.random() - 0.5))
    if shape == "ellipse":
        d = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
        return d <= 1.0
    # rounded rectangle via superellipse exponent ~4
    d = (np.abs(xx - cx) / rx) ** 4 + (np.abs(yy - cy) / ry) ** 4
    return d <= 1.0


def _interior_distance(mask: np.ndarray) -> np.ndarray:
    """Approximate normalized interior distance in [0,1] without scipy.

    Repeated 4-neighbour erosion depth gives a monotonic distance proxy; it is
    only used to shape smooth alpha / transmission fields, never for metrics.
    """
    depth = np.zeros(mask.shape, dtype=np.int32)
    frontier = mask.copy()
    current = mask.copy()
    step = 0
    while current.any():
        step += 1
        up = np.zeros_like(current)
        up[1:, :] = current[:-1, :]
        down = np.zeros_like(current)
        down[:-1, :] = current[1:, :]
        left = np.zeros_like(current)
        left[:, 1:] = current[:, :-1]
        right = np.zeros_like(current)
        right[:, :-1] = current[:, 1:]
        eroded = up & down & left & right
        newly = current & ~eroded
        depth[newly & frontier] = step
        frontier &= ~newly
        current = eroded
    if depth.max() == 0:
        return depth.astype(np.float64)
    return depth / depth.max()


def _smooth_distance(mask: np.ndarray, passes: int = 3) -> np.ndarray:
    """Erosion-depth distance proxy smoothed to remove integer stair-steps."""
    dist = _interior_distance(mask).astype(np.float64)
    for _ in range(passes):
        padded = np.pad(dist, 1, mode="edge")
        accumulated = np.zeros_like(dist)
        count = np.zeros_like(dist)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                neighbour = padded[1 + dy:1 + dy + dist.shape[0],
                                   1 + dx:1 + dx + dist.shape[1]]
                valid = neighbour > 0
                accumulated += neighbour
                count += valid
        smoothed = np.divide(accumulated, count, out=np.zeros_like(dist),
                             where=count > 0)
        dist = np.where(mask, smoothed, 0.0)
    return np.clip(dist, 0.0, 1.0)


def _ground_truth_fields(spec: ProductSpec, mask: np.ndarray,
                         rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    dist = _smooth_distance(mask)
    # Smooth edge ramp: alpha rises from ~0.12 at the silhouette to a product
    # dependent interior plateau through a soft power curve.
    plateau = 0.55 if spec.shape == "ellipse" else 0.82
    base = 0.12 + (plateau - 0.12) * np.clip(dist, 0, 1) ** 0.8
    wobble = 1.0 + 0.05 * np.sin(np.linspace(0, 6 * np.pi, WIDTH))[None, :]
    alpha = np.clip(base * wobble, 0.05, 0.98)
    # Opaque sticker region blended in over a soft band so the alpha field has
    # no geometric discontinuity that could masquerade as a trench defect.
    core_blend = np.clip((dist - 0.78) / 0.12, 0.0, 1.0)
    alpha = alpha * (1.0 - core_blend) + 1.0 * core_blend
    alpha[~mask] = 0.0

    # Transmission color: tint with mild per-pixel variation, darker where the
    # glass is thicker (low distance), brighter in the thin interior.
    shade = (0.82 + 0.16 * dist)[..., None]
    noise = 1.0 + 0.03 * rng.standard_normal((HEIGHT, WIDTH, 1))
    transmission = np.clip(spec.tint[None, None, :] * shade * noise, 0, 1)
    transmission[~mask] = 0.0
    return alpha, transmission


def _inject_defects(mask: np.ndarray, alpha: np.ndarray, capture: np.ndarray,
                    background: np.ndarray, transmission: np.ndarray,
                    rng: np.random.Generator
                    ) -> tuple[np.ndarray, np.ndarray]:
    """Mutate capture with halo / dip / bleed defects.

    Returns (residual_truth, dip_mask).  ``residual_truth`` marks every pixel
    whose observed color still carries shooting-background contribution that
    the clean alpha/transmission model cannot explain, including the outer
    halo ring just outside the silhouette.
    """
    residual = np.zeros(mask.shape, dtype=np.float64)
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]

    # --- outer halo: brightened shooting-background ring outside the mask ---
    up = np.zeros_like(mask); up[1:, :] = mask[:-1, :]
    down = np.zeros_like(mask); down[:-1, :] = mask[1:, :]
    left = np.zeros_like(mask); left[:, 1:] = mask[:, :-1]
    right = np.zeros_like(mask); right[:, :-1] = mask[:, 1:]
    ring = (up | down | left | right) & ~mask
    halo_strength = 0.30
    capture[ring] = capture[ring] * (1.0 - halo_strength) + np.array([1.0, 1.0, 0.96]) * halo_strength
    residual[ring] = halo_strength

    # --- edge trench: a narrow non-monotonic band inside the edge ramp.
    # Lowering alpha along the contour exposes more shooting background, which
    # (a) breaks inward alpha monotonicity and (b) shifts the observed color
    # toward the background plate relative to neighboring rim pixels.  Seeds
    # stay single-pixel so the inward neighbour retains its higher alpha.
    inner_band = mask & (_interior_distance(mask) < 0.20)
    band_ys, band_xs = np.where(inner_band)
    if band_ys.size:
        pick = rng.choice(band_ys.size, size=max(10, band_ys.size // 8), replace=False)
        dip = np.zeros(mask.shape, dtype=bool)
        dip[band_ys[pick], band_xs[pick]] = True
        alpha[dip] = np.clip(alpha[dip] - 0.25, 0.03, 0.97)
        # Re-render only the trench pixels from the lowered alpha so their
        # observed color genuinely carries extra shooting background.
        capture[dip] = (
            transmission[dip] * alpha[dip, None] + background[dip] * (1.0 - alpha[dip, None])
        )
        residual[dip] = np.maximum(residual[dip], 0.25)

    # --- bright halo flare: a second, stronger and spatially separate halo
    # segment just outside the contour.  Both halo segments are directly
    # observable because, outside the silhouette, a clean image must equal the
    # background plate; the stronger segment models the visible "light edge"
    # a photographer cannot distinguish from a real product rim by eye.
    ring_ys, ring_xs = np.where(ring)
    if ring_ys.size:
        order = np.argsort(np.arctan2(ring_ys - ring_ys.mean(), ring_xs - ring_xs.mean()))
        segment = order[: max(6, order.size // 4)]
        flare = np.zeros(mask.shape, dtype=bool)
        flare[ring_ys[segment], ring_xs[segment]] = True
        flare_strength = 0.45
        capture[flare] = (
            capture[flare] * (1.0 - flare_strength)
            + np.array([1.0, 1.0, 0.95]) * flare_strength
        )
        residual[flare] = np.maximum(residual[flare], flare_strength)
    return residual, alpha


def generate_product(spec: ProductSpec, out_root: str | Path, bit_depth: int = 8) -> dict:
    """Render both versions of one product and write its sample tree."""
    out_root = Path(out_root)
    geom_rng = np.random.default_rng(spec.seed)
    mask = _shape_mask(spec.shape, geom_rng)
    field_rng = np.random.default_rng(spec.seed + 1)
    alpha, transmission = _ground_truth_fields(spec, mask, field_rng)
    background = _background_plate(spec.background_type)

    written: dict[str, list[str]] = {}
    for version, defective in (("v1", True), ("v2", False)):
        sample_id = f"{spec.product}_{version}"
        sample_dir = out_root / sample_id
        sample_dir.mkdir(parents=True, exist_ok=True)
        rng = np.random.default_rng(spec.seed + (7 if defective else 13))
        a = alpha.copy()
        capture = transmission * a[..., None] + background * (1.0 - a[..., None])
        residual = np.zeros(mask.shape, dtype=np.float64)
        if defective:
            residual, a = _inject_defects(mask, a, capture, background, transmission, rng)
        capture = np.clip(capture, 0.0, 1.0)

        save_rgb(sample_dir / "capture.png", capture, bit_depth)
        save_rgb(sample_dir / "background.png", background, bit_depth)
        save_mask(sample_dir / "mask.png", mask)
        save_rgb(sample_dir / "truth" / "alpha.png", np.repeat(a[..., None], 3, axis=2), 16)
        save_rgb(sample_dir / "truth" / "transmission.png", transmission, bit_depth)
        save_rgb(sample_dir / "truth" / "residual.png",
                 np.repeat(residual[..., None], 3, axis=2), 16)
        label = {
            "sample_id": sample_id,
            "product": spec.product,
            "version": version,
            "background_type": spec.background_type,
            "bit_depth": bit_depth,
            "tint_anchors": [spec.tint.tolist()],
            "catalog_backgrounds": CATALOG_BACKGROUNDS,
            "defect_hints": ["outer_halo", "alpha_dip", "background_bleed"] if defective else [],
        }
        with open(sample_dir / "label.json", "w", encoding="utf-8") as fh:
            json.dump(label, fh, indent=2, sort_keys=True)
        written[sample_id] = sorted(p.name for p in sample_dir.iterdir() if p.is_file())
    return written


def generate_all(out_root: str | Path, bit_depth: int = 8) -> list[str]:
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    ids: list[str] = []
    for spec in PRODUCTS:
        generate_product(spec, out_root, bit_depth)
        ids.append(f"{spec.product}_v1")
        ids.append(f"{spec.product}_v2")
    return sorted(ids)
