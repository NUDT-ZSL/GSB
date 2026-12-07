"""字符片段特征与逐时间步字符概率矩阵（含显式空白列）。"""

import numpy as np

from .geometry import BIN_THRESHOLD
from .glyphs import ALPHABET, GLYPH_H, GLYPH_W, glyph_matrix

SLICES = 8
BLANK = len(ALPHABET)


def _ink_crop(region):
    dark = region < BIN_THRESHOLD
    rows = np.nonzero(dark.any(axis=1))[0]
    cols = np.nonzero(dark.any(axis=0))[0]
    if rows.size == 0 or cols.size == 0:
        return dark, dark
    y0 = max(int(rows.min()) - 1, 0)
    y1 = min(int(rows.max()) + 2, dark.shape[0])
    x0 = max(int(cols.min()) - 1, 0)
    x1 = min(int(cols.max()) + 2, dark.shape[1])
    return dark[y0:y1, x0:x1]


def slice_profile(region):
    dark = (region < BIN_THRESHOLD).astype(np.float64)
    h, w = dark.shape
    profile = []
    for index in range(SLICES):
        y0 = index * h // SLICES
        y1 = (index + 1) * h // SLICES
        profile.append(round(float(dark[y0:y1, :].sum() / max(w * (y1 - y0), 1)), 4))
    return profile


def _glyph_scores(region):
    dark = _ink_crop(region)
    if dark.size == 0 or dark.sum() < 3:
        return np.full(len(ALPHABET), -1e9, dtype=np.float64)
    h, w = dark.shape
    scores = np.full(len(ALPHABET), -1e9, dtype=np.float64)
    for idx, char in enumerate(ALPHABET):
        scores[idx] = _pixel_match(char, dark, h, w)
    _shape_priors(scores, dark, h, w)
    return scores


def _shape_priors(scores, dark, h, w):
    aspect = w / max(h, 1)
    row_fill = dark.sum(axis=1) / max(w, 1)
    active_rows = row_fill[row_fill > 0.2]
    flatness = float(active_rows.mean()) if active_rows.size else 0.0
    char_index = {char: idx for idx, char in enumerate(ALPHABET)}
    if aspect >= 2.2 and h <= 6:
        bar_score = 0.35 + 0.25 * min(flatness, 1.0)
        scores[char_index["-"]] = max(scores[char_index["-"]], bar_score)
    if aspect <= 0.62:
        scores[char_index["1"]] += 0.10
        scores[char_index["L"]] += 0.06
    col_fill = dark.sum(axis=0) / max(h, 1)
    two_dot = 0
    if aspect <= 0.55:
        active = col_fill[col_fill > 0.25]
        if active.size and float(active.mean()) < 0.45 and h >= 10:
            two_dot = 1
    if two_dot:
        scores[char_index[":"]] += 0.18


def _pixel_match(char, dark, h, w):
    base = glyph_matrix(char).astype(np.float64)
    scale_x = max(1, int(round(w / (GLYPH_W + 1))))
    scale_y = max(1, int(round(h / (GLYPH_H + 1))))
    rendered = np.repeat(np.repeat(base, scale_y, axis=0), scale_x, axis=1)
    th, tw = rendered.shape
    if th > h or tw > w:
        rendered = rendered[: min(th, h), : min(tw, w)]
        th, tw = rendered.shape
    best = -np.inf
    dark_centered = dark - dark.mean()
    dark_norm = np.sqrt(float(np.sum(dark_centered ** 2))) + 1e-9
    max_top = max(h - th, 0)
    max_left = max(w - tw, 0)
    step_top = max(1, (max_top + 1) // 3)
    step_left = max(1, (max_left + 1) // 3)
    for top in range(0, max_top + 1, step_top):
        for left in range(0, max_left + 1, step_left):
            canvas = np.zeros((h, w), dtype=np.float64)
            canvas[top : top + th, left : left + tw] = rendered
            canvas_centered = canvas - canvas.mean()
            canvas_norm = np.sqrt(float(np.sum(canvas_centered ** 2))) + 1e-9
            corr = float(np.sum(dark_centered * canvas_centered)) / (dark_norm * canvas_norm)
            intersection = float(np.sum(dark * canvas))
            union = float(np.sum(np.clip(dark + canvas, 0.0, 1.0))) + 1e-9
            soft_iou = intersection / union
            recall = intersection / (float(np.sum(canvas)) + 1e-9)
            best = max(best, 0.5 * corr + 0.35 * soft_iou + 0.15 * min(recall, 1.0))
    return best


def _softmax(scores, temperature=0.08):
    scaled = (scores - scores.max()) / temperature
    exp_scores = np.exp(scaled)
    return exp_scores / exp_scores.sum()


def build_matrix(strip, segments):
    height, width = strip.shape
    matrix = np.zeros((width, BLANK + 1), dtype=np.float64)
    timestep_intervals = []
    segment_features = []
    segment_columns = set()

    for segment in segments:
        start, end = segment["start"], segment["end"]
        region = strip[:, start : end + 1]
        scores = _glyph_scores(region)
        char_probs = _softmax(scores)
        order = np.argsort(scores)[::-1]
        feature = {
            "segment_index": segment["segment_index"],
            "start": start,
            "end": end,
            "slice_profile": slice_profile(region),
            "top_labels": [ALPHABET[int(i)] for i in order[:3]],
            "top_scores": [round(float(scores[i]), 4) for i in order[:3]],
            "char_probability": {ALPHABET[i]: round(float(char_probs[i]), 5) for i in range(BLANK)},
            "candidate_splits": segment["candidate_splits"],
            "type": segment["type"],
        }
        segment_features.append(feature)

        seg_width = end - start + 1
        center = (start + end) / 2.0
        sigma = max(seg_width / 3.0, 1.0)
        split_columns = set(cut for cut in segment["candidate_splits"] if start <= cut <= end)
        for col in range(start, end + 1):
            segment_columns.add(col)
            weight = float(np.exp(-0.5 * ((col - center) / sigma) ** 2))
            char_weight = 0.62 + 0.33 * weight
            matrix[col, :BLANK] = char_weight * char_probs
            matrix[col, BLANK] = 1.0 - char_weight

        if split_columns:
            first_cut = min(split_columns)
            right_region = strip[:, first_cut + 1 : end + 1]
            if right_region.shape[1] >= 2:
                feature["split_alternative_probability"] = {
                    ALPHABET[i]: round(float(prob), 5)
                    for i, prob in enumerate(_softmax(_glyph_scores(right_region)))
                }

    for col in range(width):
        column_dark = strip[:, col] < BIN_THRESHOLD
        if col not in segment_columns:
            if not column_dark.any():
                matrix[col, BLANK] = 0.95
                matrix[col, :BLANK] += 0.05 / BLANK
            else:
                matrix[col, BLANK] = 0.85
                matrix[col, :BLANK] += 0.15 / BLANK
        elif matrix[col].sum() <= 0:
            matrix[col, BLANK] = 0.4
            matrix[col, :BLANK] += 0.6 / BLANK
        matrix[col] /= matrix[col].sum()
        timestep_intervals.append(
            {"timestep": col, "strip_interval": [col, col], "blank_column": not bool(column_dark.any())}
        )

    return {
        "matrix": matrix,
        "labels": list(ALPHABET) + ["<blank>"],
        "blank_index": BLANK,
        "timestep_intervals": timestep_intervals,
        "segment_features": segment_features,
    }
