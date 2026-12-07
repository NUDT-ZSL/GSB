"""行内几何归一化与字符片段切分。"""

import numpy as np

from .errors import E_IMAGE_INVALID, E_LINEBOX_INVALID, InkjetQCError

NORM_HEIGHT = 32
BIN_THRESHOLD = 160


def _validate_line_box(line_box, width, height):
    if (
        not isinstance(line_box, (list, tuple))
        or len(line_box) != 4
        or not all(isinstance(v, (int, float, np.integer, np.floating)) for v in line_box)
    ):
        raise InkjetQCError(E_LINEBOX_INVALID, f"行框必须是 4 个坐标值，收到 {line_box!r}")
    x0, y0, x1, y1 = [float(v) for v in line_box]
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
        raise InkjetQCError(
            E_LINEBOX_INVALID, f"行框 {line_box} 超出图像范围 {width}x{height} 或坐标顺序错误"
        )
    return int(x0), int(y0), int(x1), int(y1)


def estimate_skew(crop):
    dark = crop < BIN_THRESHOLD
    ys, xs = np.nonzero(dark)
    if xs.size < 8:
        return 0.0
    x_centered = xs - xs.mean()
    slope = float(np.sum(x_centered * (ys - ys.mean())) / max(np.sum(x_centered ** 2), 1e-9))
    return float(np.arctan(np.clip(slope, -0.35, 0.35)))


def _baseline(crop, angle):
    dark = crop < BIN_THRESHOLD
    h, w = crop.shape
    col_ink = dark.sum(axis=0)
    active = col_ink > 0
    centers = np.full(w, np.nan)
    if active.any():
        ys = np.arange(h)[:, None]
        centers[active] = (dark * ys).sum(axis=0)[active] / col_ink[active]
    known_x = np.nonzero(~np.isnan(centers))[0]
    if known_x.size == 0:
        return np.full(w, h / 2.0), h / 2.0
    filled = np.interp(np.arange(w), known_x, centers[known_x])
    kernel = np.ones(15) / 15.0
    smooth = np.convolve(filled, kernel, mode="same")
    return smooth, float(np.nanmedian(filled))


def normalize_line(gray, line_box):
    if not isinstance(gray, np.ndarray) or gray.ndim != 2 or gray.dtype != np.uint8:
        raise InkjetQCError(E_IMAGE_INVALID, "输入必须是二维 uint8 灰度图像")
    height, width = gray.shape
    x0, y0, x1, y1 = _validate_line_box(line_box, width, height)
    crop = gray[y0:y1, x0:x1].astype(np.float64)
    angle = estimate_skew(crop)
    baseline, median_center = _baseline(crop, angle)
    crop_h, crop_w = crop.shape
    strip_w = crop_w
    strip = np.empty((NORM_HEIGHT, strip_w), dtype=np.uint8)
    xs = np.arange(strip_w)
    coarse_baseline = float(np.polyval(np.polyfit(xs, baseline, 2), xs).mean())
    for sy in range(NORM_HEIGHT):
        rel_y = (sy - (NORM_HEIGHT - 1) / 2.0) / ((NORM_HEIGHT - 1) / 2.0)
        source_y = np.rint(
            coarse_baseline + rel_y * crop_h * 0.52 - np.tan(angle) * (xs - crop_w / 2.0)
        ).astype(int)
        source_y = np.clip(source_y, 0, crop_h - 1)
        strip[sy, :] = crop[source_y, xs].astype(np.uint8)

    provenance = {
        "line_box": [x0, y0, x1, y1],
        "angle_rad": angle,
        "baseline_mean": round(float(np.mean(baseline)), 4),
        "baseline_range": round(float(np.max(baseline) - np.min(baseline)), 4),
        "median_center": round(median_center, 4),
        "curve_correction": "global_centering",
        "crop_origin": [x0, y0],
        "crop_size": [crop_w, crop_h],
        "norm_height": NORM_HEIGHT,
        "vertical_scale": round(crop_h * 0.52 * 2.0 / NORM_HEIGHT, 4),
    }

    def to_original(strip_x, strip_y):
        sx = float(np.clip(strip_x, 0, strip_w - 1))
        sy = float(np.clip(strip_y, 0, NORM_HEIGHT - 1))
        rel_y = (sy - (NORM_HEIGHT - 1) / 2.0) / ((NORM_HEIGHT - 1) / 2.0)
        ox = x0 + sx
        oy = y0 + coarse_baseline + rel_y * crop_h * 0.52 - np.tan(angle) * (sx - crop_w / 2.0)
        return [round(float(ox), 2), round(float(oy), 2)]

    return strip, provenance, to_original


def _run_bounds(ink_columns):
    runs = []
    start = None
    for index, value in enumerate(ink_columns):
        if value and start is None:
            start = index
        elif not value and start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, len(ink_columns) - 1))
    return runs


def _estimate_pitch(runs):
    if len(runs) < 2:
        return float(np.median([b - a + 1 for a, b in runs])) if runs else 12.0
    starts = np.array([a for a, _ in runs], dtype=float)
    ends = np.array([b for _, b in runs], dtype=float)
    deltas = np.diff(starts)
    gaps = starts[1:] - ends[:-1] - 1
    large_gap = gaps > np.maximum(4, 0.25 * deltas)
    if large_gap.any():
        anchor_delta = deltas[large_gap]
        anchor_delta = anchor_delta[(anchor_delta >= 8) & (anchor_delta <= 40)]
        if anchor_delta.size:
            return float(np.median(anchor_delta))
    hist_edges = np.arange(deltas.min(), deltas.max() + 2)
    hist, _ = np.histogram(deltas, bins=hist_edges)
    dominant = hist_edges[int(np.argmax(hist))]
    return float(np.median(deltas[(deltas >= dominant * 0.75) & (deltas <= dominant * 1.25)]))


def _merge_broken_runs(runs, strip_width):
    if not runs:
        return [], 0.0
    pitch = _estimate_pitch(runs)
    merged = [list(runs[0])]
    for start, end in runs[1:]:
        gap = start - merged[-1][1] - 1
        prev_width = merged[-1][1] - merged[-1][0] + 1
        combined_width = end - merged[-1][0] + 1
        if pitch > 0 and gap <= max(5, 0.4 * pitch) and combined_width <= 1.25 * pitch:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged], pitch


def _split_candidates(strip, start, end, pitch):
    dark = strip < BIN_THRESHOLD
    col_mass = dark[:, start : end + 1].sum(axis=0).astype(float)
    if col_mass.size < 4:
        return []
    smooth = np.convolve(col_mass, np.ones(3) / 3.0, mode="same")
    width = end - start + 1
    expected = max(int(round(width / max(pitch, 1.0))), 2)
    candidates = []
    for part in range(1, expected):
        nominal = int(round(part * pitch))
        lo = max(1, nominal - int(0.35 * pitch))
        hi = min(width - 1, nominal + int(0.35 * pitch))
        if hi <= lo:
            lo, hi = max(1, nominal - 2), min(width - 1, nominal + 2)
        local = lo + int(np.argmin(smooth[lo : hi + 1]))
        cut = start + local
        if start < cut < end and cut not in candidates:
            candidates.append(cut)
    if not candidates:
        nominal = max(1, min(width - 2, width // 2))
        candidates.append(start + nominal)
    return sorted(candidates)


def segment_strip(strip):
    if not isinstance(strip, np.ndarray) or strip.ndim != 2 or strip.dtype != np.uint8:
        raise InkjetQCError(E_IMAGE_INVALID, "归一化行图必须是二维 uint8 数组")
    dark = strip < BIN_THRESHOLD
    col_mass = dark.sum(axis=0)
    ink_columns = col_mass > 0
    ink_columns = _close_shallow_gaps(ink_columns)
    raw_runs = _run_bounds(ink_columns)
    runs, pitch = _merge_broken_runs(raw_runs, strip.shape[1])
    runs = _rejoin_touching_runs(runs, pitch)
    segments = []
    for seg_index, (start, end) in enumerate(runs):
        width = end - start + 1
        gap_to_prev = start - runs[seg_index - 1][1] - 1 if seg_index else None
        is_touch = pitch > 0 and width > 1.3 * pitch
        segment = {
            "segment_index": seg_index,
            "start": int(start),
            "end": int(end),
            "width": int(width),
            "type": "touch_candidate" if is_touch else "single",
            "merged_broken_gap": gap_to_prev is not None and gap_to_prev <= 3,
            "gap_to_previous": gap_to_prev,
            "candidate_splits": [],
        }
        if is_touch:
            segment["candidate_splits"] = _split_candidates(strip, start, end, pitch)
        segments.append(segment)
    return segments, {"pitch": round(float(pitch), 4), "raw_run_count": len(raw_runs), "segment_count": len(segments)}


def _close_shallow_gaps(ink_columns):
    closed = ink_columns.copy()
    index = 1
    while index < len(closed) - 1:
        if not closed[index] and closed[index - 1] and index + 1 < len(closed) and closed[index + 1]:
            closed[index] = True
            index += 2
        else:
            index += 1
    return closed


def _rejoin_touching_runs(runs, pitch):
    if len(runs) < 2 or pitch <= 0:
        return runs
    rejoined = [list(runs[0])]
    for start, end in runs[1:]:
        gap = start - rejoined[-1][1] - 1
        combined_width = end - rejoined[-1][0] + 1
        if gap <= 2 and 1.3 * pitch < combined_width <= 1.75 * pitch:
            rejoined[-1][1] = end
        else:
            rejoined.append([start, end])
    return [(a, b) for a, b in rejoined]
