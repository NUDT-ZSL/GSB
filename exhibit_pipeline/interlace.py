from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class FieldAnalysis:
    declared_order: str
    detected_order: str
    field_order_matches: bool
    top_first_score: float
    bottom_first_score: float
    score_margin: float
    jitter_px: float
    jitter_threshold_px: float
    jitter_field_count: int
    total_fields: int
    scan_jitter_detected: bool
    evidence: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "declared_order": self.declared_order,
            "detected_order": self.detected_order,
            "field_order_matches": self.field_order_matches,
            "top_first_score": self.top_first_score,
            "bottom_first_score": self.bottom_first_score,
            "score_margin": self.score_margin,
            "jitter_px": self.jitter_px,
            "jitter_threshold_px": self.jitter_threshold_px,
            "jitter_field_count": self.jitter_field_count,
            "total_fields": self.total_fields,
            "scan_jitter_detected": self.scan_jitter_detected,
            "evidence": self.evidence,
        }


def _gray(fields: np.ndarray) -> np.ndarray:
    return (
        fields[..., 0].astype(np.float32) * 0.2126
        + fields[..., 1].astype(np.float32) * 0.7152
        + fields[..., 2].astype(np.float32) * 0.0722
    )


def _field_order_score(gray_fields: np.ndarray) -> float:
    """Lower is better: coefficient of variation of adjacent-field motion.

    A correct weave has a nearly constant temporal step.  A swapped weave
    alternates a one-field and a three-field step, which shows up as a larger
    dispersion of mean absolute differences.
    """
    if gray_fields.shape[0] < 4:
        return float("inf")
    mean_luma = gray_fields.reshape(gray_fields.shape[0], -1).mean(axis=1)
    keep = mean_luma < 245.0
    fields = gray_fields[keep]
    if fields.shape[0] < 4:
        return float("inf")
    diffs = np.abs(np.diff(fields, axis=0))
    diffs = diffs.mean(axis=tuple(range(1, diffs.ndim)))
    valid = diffs > 0.20
    if valid.sum() >= 4:
        diffs = diffs[valid]
    mean = float(diffs.mean())
    std = float(diffs.std())
    if mean <= 1e-6:
        return 0.0
    cv = std / mean
    # Alternation is additional direct evidence of a wrong weave.
    centered = diffs - mean
    denominator = float(np.dot(centered, centered))
    lag1 = float(np.dot(centered[:-1], centered[1:]) / denominator) if denominator > 1e-8 else 0.0
    return cv + max(0.0, -lag1) * 0.25


def _weave_fields(frames: np.ndarray, order: str) -> np.ndarray:
    top = frames[:, 0::2, :, :]
    bottom = frames[:, 1::2, :, :]
    if order == "top_first":
        sequence = np.stack((top, bottom), axis=1).reshape(-1, *top.shape[1:])
    elif order == "bottom_first":
        sequence = np.stack((bottom, top), axis=1).reshape(-1, *top.shape[1:])
    else:
        raise ValueError(f"unknown field order: {order}")
    return sequence


def _row_jitter_score(fields: np.ndarray) -> tuple[float, np.ndarray]:
    gray = _gray(fields) if fields.ndim == 4 else np.asarray(fields, dtype=np.float32)
    rgb = fields if fields.ndim == 4 else None
    scores = np.zeros(gray.shape[0], dtype=np.float32)
    for index, frame in enumerate(gray):
        if float(frame.mean()) > 245.0:
            continue
        if rgb is not None:
            source = rgb[index]
            registration = (
                (source[..., 0] > 190)
                & (source[..., 1] < 100)
                & (source[..., 2] > 185)
            )
            row_counts = registration.sum(axis=1)
            rows = row_counts > 0
            if rows.sum() >= max(4, frame.shape[0] // 2):
                positions = np.arange(source.shape[1], dtype=np.float32)[None, :]
                means = (registration.astype(np.float32) * positions).sum(axis=1) / np.maximum(row_counts, 1)
                selected = means[rows]
                median = float(np.median(selected))
                scores[index] = float(np.median(np.abs(selected - median)))
                continue
        gx = np.abs(np.diff(frame, axis=1))
        energy = gx.sum(axis=1)
        rows = energy > max(1e-3, float(np.median(energy)) * 0.20)
        if rows.sum() < max(4, frame.shape[0] // 10):
            continue
        positions = np.arange(gx.shape[1], dtype=np.float32)[None, :]
        row_energy = gx.sum(axis=1)
        centers = (gx * positions).sum(axis=1) / np.maximum(row_energy, 1e-6)
        selected = centers[rows]
        median = float(np.median(selected))
        scores[index] = float(np.median(np.abs(selected - median)))
    active = scores[scores > 0]
    if active.size == 0:
        return 0.0, scores
    return float(np.median(active)), scores


def analyze_interlaced(frames: np.ndarray, declared_order: str) -> tuple[FieldAnalysis, np.ndarray]:
    if frames.ndim != 4 or frames.shape[1] % 2:
        raise ValueError("interlaced frames must be N,H,W,C with even height")
    top_sequence = _weave_fields(frames, "top_first")
    bottom_sequence = _weave_fields(frames, "bottom_first")
    top_score = _field_order_score(_gray(top_sequence))
    bottom_score = _field_order_score(_gray(bottom_sequence))
    detected = "top_first" if top_score <= bottom_score else "bottom_first"
    margin = abs(bottom_score - top_score)
    column = frames[:, 0::2, :, :]
    jitter_px, per_field = _row_jitter_score(column)
    threshold = 0.65
    jitter_count = int((per_field > threshold).sum())
    jitter_detected = jitter_count >= max(2, frames.shape[0] // 8)
    analysis = FieldAnalysis(
        declared_order=declared_order,
        detected_order=detected,
        field_order_matches=declared_order == detected,
        top_first_score=round(top_score, 8),
        bottom_first_score=round(bottom_score, 8),
        score_margin=round(margin, 8),
        jitter_px=round(jitter_px, 6),
        jitter_threshold_px=threshold,
        jitter_field_count=jitter_count,
        total_fields=int(frames.shape[0] * 2),
        scan_jitter_detected=bool(jitter_detected),
        evidence={
            "metric": "adjacent_field_MAD_CV",
            "rule": "lower score wins; declared label below confidence margin is retained only when scores differ < 0.003",
            "jitter_metric": "median row-wise horizontal edge centroid MAD (px)",
            "jitter_frames": int((per_field > threshold).sum()),
            "flash_frames_excluded_from_order_score": int(
                (frames.reshape(frames.shape[0], -1).mean(axis=1) > 245.0).sum()
            ),
        },
    )
    if margin < 0.003:
        # Do not rewrite metadata when evidence is too close to call.
        analysis.detected_order = declared_order
        analysis.field_order_matches = True
        analysis.evidence["low_confidence"] = True
    sequence = _weave_fields(frames, analysis.detected_order)
    return analysis, sequence


def bob_deinterlace(field_sequence: np.ndarray, start_parity: int = 0) -> np.ndarray:
    """Line-double/bob a field sequence into progressive full-height frames.

    `start_parity=0` means the first field carries even/top lines; 1 means it
    carries odd/bottom lines.  Missing lines are generated from vertical
    neighbours of the same field, never from the other field.
    """
    count, field_h, width, channels = field_sequence.shape
    out = np.empty((count, field_h * 2, width, channels), dtype=np.uint8)
    for index in range(count):
        field = field_sequence[index]
        frame = np.empty((field_h * 2, width, channels), dtype=np.uint8)
        parity = (start_parity + index) % 2
        known_rows = np.arange(parity, field_h * 2, 2)
        frame[known_rows] = field
        if parity == 0:
            frame[1:-1:2] = ((frame[0:-2:2].astype(np.uint16) + frame[2::2].astype(np.uint16)) // 2).astype(np.uint8)
            frame[-1] = frame[-2]
        else:
            frame[0] = frame[1]
            frame[2:-1:2] = ((frame[1:-2:2].astype(np.uint16) + frame[3::2].astype(np.uint16)) // 2).astype(np.uint8)
        out[index] = frame
    return out


def deinterlace_by_parity(frames: np.ndarray, field_order: str) -> np.ndarray:
    top = frames[:, 0::2, :, :]
    bottom = frames[:, 1::2, :, :]
    if field_order == "top_first":
        top_p = bob_deinterlace(top, start_parity=0)
        bottom_p = bob_deinterlace(bottom, start_parity=1)
    elif field_order == "bottom_first":
        # The physical bottom field is earlier in this weave.
        top_p = bob_deinterlace(top, start_parity=0)
        bottom_p = bob_deinterlace(bottom, start_parity=1)
    else:
        raise ValueError(f"unknown order: {field_order}")
    if field_order == "top_first":
        result = np.empty((frames.shape[0] * 2, *frames.shape[1:]), dtype=np.uint8)
        result[0::2] = top_p
        result[1::2] = bottom_p
    else:
        result = np.empty((frames.shape[0] * 2, *frames.shape[1:]), dtype=np.uint8)
        result[0::2] = bottom_p
        result[1::2] = top_p
    return result

