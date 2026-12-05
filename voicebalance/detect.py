"""Residual level-jump detection after gains have been applied."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .config import Config
from .score import Score


EPS = 1e-30


def _slice_level_db(samples: np.ndarray) -> float | None:
    if samples.size == 0:
        return None
    power = float(np.mean(np.square(samples, dtype=np.float64)))
    return 10.0 * math.log10(max(power, EPS))


def _position_record(
    config: Config,
    samples: np.ndarray,
    position: int,
    *,
    kind: str,
    voice_id: int,
    bar_index: int,
    adjacent_bar_index: int | None = None,
    weak_id: str | None = None,
) -> dict[str, Any]:
    detection = config.detection
    half = max(1, detection.window_length // 2)
    n = int(samples.shape[0])
    position = int(position)
    before = samples[max(0, position - half) : max(0, position)]
    after = samples[position : min(n, position + half)]
    before_db = _slice_level_db(before)
    after_db = _slice_level_db(after)
    level_jump_db = (
        None
        if before_db is None or after_db is None
        else float(after_db - before_db)
    )
    if position > 0 and position < n:
        sample_jump = float(abs(float(samples[position]) - float(samples[position - 1])))
    else:
        sample_jump = 0.0

    reasons: list[str] = []
    if level_jump_db is not None and abs(level_jump_db) >= detection.level_threshold_db:
        reasons.append("window_level_delta")
    if sample_jump >= detection.sample_jump_threshold:
        reasons.append("adjacent_sample_delta")

    if not reasons:
        return {}
    return {
        "kind": kind,
        "position": position,
        "voice_id": voice_id,
        "bar_index": bar_index,
        "adjacent_bar_index": adjacent_bar_index,
        "weak_id": weak_id,
        "level_before_db": before_db,
        "level_after_db": after_db,
        "level_jump_db": level_jump_db,
        "abs_level_jump_db": (
            None if level_jump_db is None else abs(level_jump_db)
        ),
        "sample_jump": sample_jump,
        "level_threshold_db": detection.level_threshold_db,
        "sample_jump_threshold": detection.sample_jump_threshold,
        "reasons": reasons,
        "detection_window": detection.window_length,
    }


def detect_for_cell(
    config: Config,
    score: Score,
    gained_float: dict[int, np.ndarray],
    voice_id: int,
    bar_index: int,
) -> list[dict[str, Any]]:
    """Detect jumps whose result key is ``(voice_id, bar_index)``.

    A bar's key owns the boundary at its right edge.  Thus a gain change at
    bar ``b`` affects result keys ``b-1`` (left boundary) and ``b`` (right
    boundary); the incremental engine uses exactly that dependency set.
    """

    samples = gained_float[voice_id]
    bar = config.bar_by_index(bar_index)
    entries: list[dict[str, Any]] = []

    bar_position = next(
        index for index, candidate in enumerate(config.bars) if candidate.index == bar.index
    )
    next_bar = (
        config.bars[bar_position + 1]
        if bar_position + 1 < len(config.bars)
        else None
    )
    if next_bar is not None and bar.end_sample < samples.shape[0]:
        entry = _position_record(
            config,
            samples,
            bar.end_sample,
            kind="bar_boundary",
            voice_id=voice_id,
            bar_index=bar.index,
            adjacent_bar_index=next_bar.index,
        )
        if entry:
            entries.append(entry)

    for weak in score.weak_for(voice_id, bar.index):
        for position, kind in (
            (weak.start_sample, "weak_start"),
            (weak.end_sample, "weak_end"),
        ):
            if position < samples.shape[0]:
                entry = _position_record(
                    config,
                    samples,
                    position,
                    kind=kind,
                    voice_id=voice_id,
                    bar_index=bar.index,
                    weak_id=weak.id,
                )
                if entry:
                    entries.append(entry)
        if config.detection.weak_internal_scan:
            hop = max(1, config.detection.hop_length)
            positions = range(weak.start_sample + hop, weak.end_sample, hop)
            for position in positions:
                if position >= samples.shape[0]:
                    break
                entry = _position_record(
                    config,
                    samples,
                    position,
                    kind="weak_internal",
                    voice_id=voice_id,
                    bar_index=bar.index,
                    weak_id=weak.id,
                )
                if entry:
                    entries.append(entry)
    return entries


def detect_all(
    config: Config,
    score: Score,
    gained_float: dict[int, np.ndarray],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for voice_id in sorted(config.voice_ids):
        for bar in sorted(config.bars, key=lambda item: item.index):
            entries.extend(
                detect_for_cell(config, score, gained_float, voice_id, bar.index)
            )
    entries.sort(
        key=lambda row: (
            int(row["position"]),
            int(row["voice_id"]),
            str(row["kind"]),
            "" if row["weak_id"] is None else str(row["weak_id"]),
        )
    )
    summary = {
        "total": len(entries),
        "bar_boundary": sum(1 for row in entries if row["kind"] == "bar_boundary"),
        "weak_start": sum(1 for row in entries if row["kind"] == "weak_start"),
        "weak_end": sum(1 for row in entries if row["kind"] == "weak_end"),
        "weak_internal": sum(
            1 for row in entries if row["kind"] == "weak_internal"
        ),
        "level_threshold_db": config.detection.level_threshold_db,
        "sample_jump_threshold": config.detection.sample_jump_threshold,
        "window_length": config.detection.window_length,
        "hop_length": config.detection.hop_length,
        "candidate_policy": "bar_seams_and_weak_segment_boundaries_and_interior",
    }
    return entries, summary


def detection_cells_for_change(
    config: Config,
    voice_id: int,
    bar_indices: Iterable[int],
) -> set[tuple[int, int]]:
    """Return result cells whose jump set depends on changed bar gains."""

    cells: set[tuple[int, int]] = set()
    ordered = [bar.index for bar in sorted(config.bars, key=lambda item: item.start_sample)]
    for bar_index in bar_indices:
        cells.add((voice_id, bar_index))
        position = ordered.index(bar_index)
        if position > 0:
            cells.add((voice_id, ordered[position - 1]))
    return cells
