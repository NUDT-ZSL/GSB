"""Character cutting along the fitted baseline normal frame.

Stage 3 (business requirement 3).  Line pixels are mapped into arc-length
``s`` (along the fitted quadratic) and signed normal ``d`` coordinates.  The
1-D projection histogram along ``s`` is smoothed; near-zero runs are character
gaps and their centers become cut boundaries.  Each surviving segment yields a
four-point quad built from its own pixel extents, so a box never covers a
neighbour's strokes.
"""
from __future__ import annotations

import numpy as np

from .geometry import Curve, curve_from_parabola


def segment_line(line, text_label, cfg):
    cids = list(line.member_ids)
    mask = np.isin(text_label, cids)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return []
    if getattr(line, "seg_segments", None):
        controls = []
        pad = 20.0
        for piece_fit in line.seg_segments:
            pa, pb, pc = piece_fit["coeffs"]
            px0, px1 = piece_fit["x_range"]
            _curve, control = curve_from_parabola(
                pa, pb, pc, px0 - pad, px1 + pad)
            controls.append(np.asarray(control, dtype=float).reshape(3, 2))
        curve = Curve(controls)
    else:
        # Expand the fitted centroid curve beyond its centroid x-range so that
        # pixels of the first/last glyph (which overhang their centroid) project
        # to valid arc coordinates instead of collapsing onto an endpoint.
        a, b, c = line.fit["coeffs"]
        fit_x0, fit_x1 = line.fit["x_range"]
        pad = float(cfg.get("segment_curve_pad_px", 28.0))
        curve, _ = curve_from_parabola(a, b, c, fit_x0 - pad, fit_x1 + pad)
    s, d, _ = curve.nearest(np.column_stack([xs, ys]))

    s_round = np.rint(s).astype(np.int64)
    s_min = int(s_round.min())
    s_max_bin = int(s_round.max())
    nbins = s_max_bin - s_min + 1
    bin_idx = s_round - s_min
    hist = np.bincount(bin_idx, minlength=nbins).astype(float)
    smooth = np.convolve(hist, np.ones(3, dtype=float) / 3.0, mode="same")

    positive = smooth[smooth > 0]
    if len(positive):
        gap_threshold = max(
            1.5,
            float(cfg.get("char_gap_count_ratio", 0.12)) * float(np.median(positive)),
        )
    else:
        gap_threshold = 1.5
    low = (hist <= 1.0) | (smooth <= gap_threshold)
    min_gap_arc = float(cfg.get("min_gap_width_px", 3.0))

    gap_centers = []
    i = 0
    while i < nbins:
        if not low[i]:
            i += 1
            continue
        j = i
        while j + 1 < nbins and low[j + 1]:
            j += 1
        run_bins = j - i + 1
        touches_border = i == 0 or j == nbins - 1
        zero_core = int(np.count_nonzero(hist[i : j + 1] == 0))
        if not touches_border and (run_bins >= min_gap_arc or zero_core >= 2):
            gap_centers.append(s_min + (i + j) / 2.0)
        i = j + 1

    boundaries = np.asarray(gap_centers, dtype=float)
    segment_id = np.digitize(s, boundaries) if len(boundaries) else np.zeros(len(s), dtype=int)
    n_segments = int(segment_id.max()) + 1 if len(s) else 0

    min_width = float(cfg.get("min_char_width", 7.0))
    min_pixels = int(cfg.get("min_char_pixels", 16))
    chars = []
    for seg in range(n_segments):
        sel = segment_id == seg
        count = int(sel.sum())
        if count < min_pixels:
            continue
        s_sel = s[sel]
        d_sel = d[sel]
        s_lo = float(s_sel.min())
        s_hi = float(s_sel.max())
        d_lo = float(d_sel.min())
        d_hi = float(d_sel.max())
        width = s_hi - s_lo
        height = d_hi - d_lo
        if width < min_width:
            continue

        p_lo, _, up_lo = curve.frame_at_arc(s_lo)
        p_hi, _, up_hi = curve.frame_at_arc(s_hi)
        quad = np.array([
            p_lo + up_lo * d_hi,
            p_hi + up_hi * d_hi,
            p_hi + up_hi * d_lo,
            p_lo + up_lo * d_lo,
        ], dtype=float)
        center = quad.mean(axis=0)

        seg_pixel_y = ys[sel]
        seg_pixel_x = xs[sel]
        labels_in = text_label[seg_pixel_y, seg_pixel_x]
        char_cids = sorted(int(v) for v in np.unique(labels_in) if v > 0)

        left_bound = float(boundaries[seg - 1]) if seg - 1 >= 0 and len(boundaries) else s_min
        right_bound = float(boundaries[seg]) if seg < len(boundaries) else float(s_max_arc(s))
        chars.append({
            "line_index": line.line_index,
            "line_id": line.line_id,
            "index_in_line": len(chars),
            "quad": [[float(v[0]), float(v[1])] for v in quad],
            "center": [float(center[0]), float(center[1])],
            "width_px": float(width),
            "height_px": float(height),
            "arc_center": float(0.5 * (s_lo + s_hi)),
            "arc_range": [round(s_lo, 3), round(s_hi, 3)],
            "segment_boundaries": [round(left_bound, 3), round(right_bound, 3)],
            "pixel_count": count,
            "component_ids": char_cids,
            "gap_valley_threshold": round(gap_threshold, 3),
        })
    return chars


def s_max_arc(s):
    return float(np.max(s)) + 1.0


def segment_all(lines, text_label, cfg):
    flat = []
    for line in lines:
        line.chars = segment_line(line, text_label, cfg)
        for char in line.chars:
            char["char_index"] = len(flat)
            char["char_id"] = f"char_{len(flat) + 1:04d}"
            flat.append(char)
    return flat


def reindex_chars(lines):
    flat = []
    for line in lines:
        for index_in_line, char in enumerate(line.chars):
            char["index_in_line"] = index_in_line
            char["char_index"] = len(flat)
            char["char_id"] = f"char_{len(flat) + 1:04d}"
            flat.append(char)
    return flat
