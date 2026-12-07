"""Image-space estimators: shadow direction and highlight centroid."""

import numpy as np


def shadow_direction(lum, mask):
    """Direction in which shadows fall, estimated as the unit vector from
    the bright-half centroid to the dark-half centroid (image coords,
    +x right, +y down).  A mild box smoothing suppresses albedo texture
    so the estimate tracks shading, not surface print."""
    m = mask.astype(np.float64)
    sm = _box_filter(lum * m, 3) / np.maximum(_box_filter(m, 3), 1e-9)
    sm[~mask] = 0.0
    vals = sm[mask]
    thr = np.median(vals)
    ys, xs = np.nonzero(mask)
    v = sm[mask]
    bright = v >= thr
    if not bright.any() or bright.all():
        return np.array([0.0, 0.0])
    cb = np.array([xs[bright].mean(), ys[bright].mean()])
    cd = np.array([xs[~bright].mean(), ys[~bright].mean()])
    d = cd - cb
    n = np.linalg.norm(d)
    return d / n if n > 1e-9 else np.array([0.0, 0.0])


def highlight_centroid(lum, mask, top_frac=0.02):
    """Robust highlight centroid: box-smooth the luminance (merging
    multi-lamp lobes and suppressing texture noise), then take the
    weighted centroid of pixels above `frac` of the smoothed maximum."""
    m = mask.astype(np.float64)
    num = _box_filter(lum * m, 7)
    den = _box_filter(m, 7)
    sm = num / np.maximum(den, 1e-9)
    sm[~mask] = 0.0
    peak = sm[mask].max()
    if peak <= 0:
        ys, xs = np.nonzero(mask)
        return np.array([xs.mean(), ys.mean()])
    region = mask & (sm >= 0.88 * peak)
    ys, xs = np.nonzero(region)
    w = sm[ys, xs]
    return np.array([(xs * w).sum() / w.sum(), (ys * w).sum() / w.sum()])


def _box_filter(img, r):
    """(2r+1)-wide box filter via an integral image, zero padding."""
    p = np.pad(img, ((r + 1, r), (r + 1, r)))
    ii = p.cumsum(0).cumsum(1)
    return (ii[2 * r + 1:, 2 * r + 1:] - ii[:-2 * r - 1, 2 * r + 1:]
            - ii[2 * r + 1:, :-2 * r - 1] + ii[:-2 * r - 1, :-2 * r - 1])


def luminance(rgb):
    return rgb.mean(axis=2)

