"""Pixel-wise alpha estimation and foreground transmission un-mixing.

Image formation (straight alpha, linear channel mixing) is::

    C = alpha * F + (1 - alpha) * B

with ``C`` the capture, ``B`` the known shooting background plate and
``F`` the foreground transmission color.  For glass / translucent plastic the
foreground chromaticity is anchored by a nearly constant product tint ``D``
with only smooth per-pixel shading, so ``F = s * D`` with scalar ``s >= 0``.
Substitution gives the per-pixel linear model::

    C - B = s * alpha * D - alpha * B
          = x * D + y * B,   x = s*alpha, y = -alpha

which is a 3x2 least-squares system in (x, y).  It yields both the continuous
alpha (``-y``) and the transmission color (``F = (x / -y) * D``) from the
single capture plus the known background.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import E_STATE, StudioError
from .model import SampleModel

ALPHA_FLOOR = 0.02

# Alpha transition bands (requirement 2): boundaries on the alpha axis.
BAND_CORE = (0.95, 1.0001)
BAND_TRANSLUCENT = (0.50, 0.95)
BAND_TRANSITION = (0.20, 0.50)
BAND_TRANSPARENT = (0.0, 0.20)
ALPHA_BANDS = {
    "core_opaque": BAND_CORE,
    "translucent": BAND_TRANSLUCENT,
    "edge_transition": BAND_TRANSITION,
    "transparent": BAND_TRANSPARENT,
}

# Transmission-strength grades (requirement 3): strong transmission means the
# background dominates, i.e. low alpha; weak transmission means high coverage.
TRANSMISSION_STRONG_MAX = 0.35
TRANSMISSION_WEAK_MIN = 0.70

# Layer membership boundary (requirement 4).
LAYER_ALPHA_MAX = 0.50


@dataclass
class InversionResult:
    alpha: np.ndarray                 # HxW float [0,1]
    transmission: np.ndarray          # HxWx3 float [0,1], foreground color F
    band_masks: dict[str, np.ndarray]
    band_counts: dict[str, int]
    transmission_labels: np.ndarray   # HxW int: 0 none,1 strong,2 medium,3 weak
    fit_residual: np.ndarray          # HxW per-pixel LS residual (model error)
    tint: np.ndarray                  # anchor chromaticity actually used


def _erode(mask: np.ndarray, iterations: int = 6) -> np.ndarray:
    cur = mask.copy()
    for _ in range(iterations):
        up = np.zeros_like(cur); up[1:, :] = cur[:-1, :]
        down = np.zeros_like(cur); down[:-1, :] = cur[1:, :]
        left = np.zeros_like(cur); left[:, 1:] = cur[:, :-1]
        right = np.zeros_like(cur); right[:, :-1] = cur[:, 1:]
        cur = up & down & left & right
    return cur


def resolve_tint(model: SampleModel) -> np.ndarray:
    """Resolve the foreground anchor chromaticity.

    The catalog-declared anchor is the calibrated product tint and is trusted
    verbatim.  A data-driven fallback (only used when no anchor is declared)
    estimates the tint from genuinely near-opaque pixels whose capture is
    clearly separated from the background plate, so low-coverage glass regions
    cannot drag the anchor toward the shooting background.
    """
    anchor = np.asarray(model.label.tint_anchors, dtype=np.float64).mean(axis=0)
    has_declared = bool(np.asarray(model.label.tint_anchors).size)
    core = _erode(model.mask, iterations=4)
    if not has_declared and core.sum() >= 16:
        observed = model.capture[core]
        bg = model.background[core]
        separation = np.linalg.norm(observed - bg, axis=1)
        opaque = separation > np.quantile(separation, 0.85)
        if opaque.sum() >= 16:
            data_anchor = np.median(observed[opaque], axis=0)
            if np.linalg.norm(data_anchor - bg.mean(axis=0)) > 0.10:
                anchor = data_anchor
    norm = np.linalg.norm(anchor)
    if norm < 1e-6:
        raise StudioError(E_STATE, "degenerate tint anchor")
    return anchor / norm


def invert(model: SampleModel) -> InversionResult:
    tint = resolve_tint(model)
    h, w = model.mask.shape
    alpha = np.zeros((h, w), dtype=np.float64)
    transmission = np.zeros((h, w, 3), dtype=np.float64)
    fit_residual = np.zeros((h, w), dtype=np.float64)

    inside = model.mask
    c = model.capture[inside]
    b = model.background[inside]
    delta = c - b
    # Build design matrix columns D and B and solve normal equations.
    d = np.repeat(tint[None, :], c.shape[0], axis=0)
    dd = np.einsum("ij,ij->i", d, d)
    bb = np.einsum("ij,ij->i", b, b)
    db = np.einsum("ij,ij->i", d, b)
    cd = np.einsum("ij,ij->i", delta, d)
    cb = np.einsum("ij,ij->i", delta, b)
    det = dd * bb - db * db
    valid = det > 1e-8
    x = np.zeros(c.shape[0])
    y = np.zeros(c.shape[0])
    x[valid] = (cd[valid] * bb[valid] - cb[valid] * db[valid]) / det[valid]
    y[valid] = (dd[valid] * cb[valid] - db[valid] * cd[valid]) / det[valid]

    est_alpha = np.clip(-y, ALPHA_FLOOR, 1.0)
    # Shading scalar s = x / alpha; guard the rare degenerate pixels.
    safe_alpha = np.where(est_alpha > 1e-4, est_alpha, 1e-4)
    s = np.clip(x / safe_alpha, 0.0, 1.0 / np.maximum(tint, 1e-3).min())
    f = np.clip(s[:, None] * d, 0.0, 1.0)

    # Per-pixel reconstruction residual of the 3-channel linear model.
    recon = x[:, None] * d + y[:, None] * b + b
    fit_resid = np.linalg.norm(model.capture[inside] - recon, axis=1)

    alpha[inside] = np.where(valid, est_alpha, ALPHA_FLOOR)
    transmission[inside] = np.where(valid[:, None], f, 0.0)
    fit_residual[inside] = np.where(valid, fit_resid, 0.0)
    alpha[~inside] = 0.0

    band_masks, band_counts = {}, {}
    for name, (lo, hi) in ALPHA_BANDS.items():
        m = inside & (alpha >= lo) & (alpha < hi)
        band_masks[name] = m
        band_counts[name] = int(m.sum())

    labels = np.zeros((h, w), dtype=np.int8)
    strong = inside & (alpha < TRANSMISSION_STRONG_MAX)
    weak = inside & (alpha > TRANSMISSION_WEAK_MIN)
    medium = inside & ~strong & ~weak
    labels[strong] = 1
    labels[medium] = 2
    labels[weak] = 3

    return InversionResult(
        alpha=alpha,
        transmission=transmission,
        band_masks=band_masks,
        band_counts=band_counts,
        transmission_labels=labels,
        fit_residual=fit_residual,
        tint=tint,
    )


def layer_membership(result: InversionResult, inside: np.ndarray) -> dict[str, np.ndarray]:
    """Split the foreground into transparent and translucent layer masks.

    Transparent layer: low-coverage pixels that should let the catalog
    background show through.  Translucent layer: higher-coverage pixels that
    retain a substantial product tint.  The two masks are disjoint and their
    union equals the silhouette.
    """
    transparent = inside & (result.alpha < LAYER_ALPHA_MAX)
    translucent = inside & (result.alpha >= LAYER_ALPHA_MAX)
    return {"transparent": transparent, "translucent": translucent}
