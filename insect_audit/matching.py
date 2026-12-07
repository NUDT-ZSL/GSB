"""Class-constrained one-to-one box matching and baseline selection."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .config import AnalysisConfig
from .geometry import box_iou
from .models import Box, Dataset, MatchResult, PairMatch, Photo


def _hungarian_min_cost(cost: np.ndarray) -> list[int]:
    """Return zero-based column assignment for each row of a square cost matrix."""

    n = int(cost.shape[0])
    if n == 0:
        return []
    u = np.zeros(n + 1, dtype=float)
    v = np.zeros(n + 1, dtype=float)
    p = np.zeros(n + 1, dtype=int)
    way = np.zeros(n + 1, dtype=int)
    for row_index in range(1, n + 1):
        p[0] = row_index
        column_index = 0
        min_value = np.full(n + 1, np.inf, dtype=float)
        used = np.zeros(n + 1, dtype=bool)
        while True:
            used[column_index] = True
            active_row = p[column_index]
            delta = math.inf
            next_column = 0
            row_cost = cost[active_row - 1]
            for column in range(1, n + 1):
                if used[column]:
                    continue
                current = row_cost[column - 1] - u[active_row] - v[column]
                if current < min_value[column]:
                    min_value[column] = current
                    way[column] = column_index
                if min_value[column] < delta:
                    delta = min_value[column]
                    next_column = column
            for column in range(0, n + 1):
                if used[column]:
                    u[p[column]] += delta
                    v[column] -= delta
                else:
                    min_value[column] -= delta
            column_index = next_column
            if p[column_index] == 0:
                break
        while True:
            previous_column = way[column_index]
            p[column_index] = p[previous_column]
            column_index = previous_column
            if column_index == 0:
                break
    assignment = [-1] * n
    for column in range(1, n + 1):
        if p[column] != 0:
            assignment[p[column] - 1] = column - 1
    return assignment


def optimal_class_constrained_assignment(
    baseline_boxes: list[Box],
    peer_boxes: list[Box],
    min_iou: float = 0.10,
) -> tuple[list[tuple[int, int, float]], list[int], list[int]]:
    """Maximize total IoU over same-label, one-to-one box assignments.

    Different classes are never placed in the same cost sub-matrix, so they can
    never receive matching benefit. Zero/low IoU candidates are filtered after
    the exact assignment. Returned indices are zero-based.
    """

    unmatched_baseline = list(range(len(baseline_boxes)))
    unmatched_peer = list(range(len(peer_boxes)))
    matched: list[tuple[int, int, float]] = []
    labels = sorted({box.label for box in baseline_boxes} & {box.label for box in peer_boxes})
    for label in labels:
        baseline_indices = [
            index for index, box in enumerate(baseline_boxes) if box.label == label
        ]
        peer_indices = [index for index, box in enumerate(peer_boxes) if box.label == label]
        if not baseline_indices or not peer_indices:
            continue
        size = max(len(baseline_indices), len(peer_indices))
        cost = np.ones((size, size), dtype=float)
        ious = np.zeros((len(baseline_indices), len(peer_indices)), dtype=float)
        for local_baseline, baseline_index in enumerate(baseline_indices):
            for local_peer, peer_index in enumerate(peer_indices):
                value = box_iou(baseline_boxes[baseline_index], peer_boxes[peer_index])
                ious[local_baseline, local_peer] = value
                cost[local_baseline, local_peer] = 1.0 - value
        if len(baseline_indices) < size:
            cost[len(baseline_indices) :, :] = 1.0
        if len(peer_indices) < size:
            cost[:, len(peer_indices) :] = 1.0
        if len(baseline_indices) < size and len(peer_indices) < size:
            cost[len(baseline_indices) :, len(peer_indices) :] = 0.0
        assignment = _hungarian_min_cost(cost)
        for local_baseline, local_peer in enumerate(assignment):
            if local_baseline >= len(baseline_indices) or local_peer < 0:
                continue
            if local_peer >= len(peer_indices):
                continue
            value = float(ious[local_baseline, local_peer])
            if value + 1e-12 < min_iou:
                continue
            baseline_index = baseline_indices[local_baseline]
            peer_index = peer_indices[local_peer]
            matched.append((baseline_index, peer_index, value))
            unmatched_baseline.remove(baseline_index)
            unmatched_peer.remove(peer_index)
    matched.sort(key=lambda item: (baseline_boxes[item[0]].box_id, peer_boxes[item[1]].box_id))
    unmatched_baseline.sort(key=lambda index: baseline_boxes[index].box_id)
    unmatched_peer.sort(key=lambda index: peer_boxes[index].box_id)
    return matched, unmatched_baseline, unmatched_peer


def _historical_rank(dataset: Dataset, annotator_id: str, box_count: int) -> tuple[float, ...]:
    record = dataset.history.get(annotator_id)
    if record is None:
        return (0.0, 0, 0, box_count)
    return (
        record.consistency_rate or 0.0,
        record.accepted_as_baseline,
        record.reviewed_boxes,
        box_count,
    )


def select_baseline(
    dataset: Dataset,
    photo_id: str,
    annotator_ids: Iterable[str],
    config: AnalysisConfig,
) -> str:
    """Select one deterministic baseline annotator for a photo."""

    annotators = sorted(set(annotator_ids))
    if not annotators:
        raise ValueError("cannot select a baseline from an empty annotator set")
    counts = {
        annotator_id: sum(
            1
            for box in dataset.boxes_by_photo.get(photo_id, [])
            if box.annotator_id == annotator_id
        )
        for annotator_id in annotators
    }
    if config.baseline_policy == "lexical":
        return annotators[0]
    if config.baseline_policy == "most_boxes":
        return sorted(annotators, key=lambda item: (-counts[item], item))[0]
    ranks = {
        annotator_id: _historical_rank(dataset, annotator_id, counts[annotator_id])
        for annotator_id in annotators
    }
    return min(
        annotators,
        key=lambda item: (
            -ranks[item][0],
            -ranks[item][1],
            -ranks[item][2],
            -ranks[item][3],
            item,
        ),
    )


def match_pair(
    baseline_annotator: str,
    peer_annotator: str,
    baseline_boxes: list[Box],
    peer_boxes: list[Box],
    config: AnalysisConfig,
) -> PairMatch:
    """Match one baseline/peer pair with class-constrained exact assignment."""

    photo_id = baseline_boxes[0].photo_id if baseline_boxes else (
        peer_boxes[0].photo_id if peer_boxes else ""
    )
    matched_indices, unmatched_baseline_indices, unmatched_peer_indices = (
        optimal_class_constrained_assignment(
            baseline_boxes, peer_boxes, config.match_iou_threshold
        )
    )
    matches: list[MatchResult] = []
    for baseline_index, peer_index, iou in matched_indices:
        baseline_box = baseline_boxes[baseline_index]
        peer_box = peer_boxes[peer_index]
        matches.append(
            MatchResult(
                photo_id=photo_id,
                baseline_annotator=baseline_annotator,
                peer_annotator=peer_annotator,
                baseline_box=baseline_box,
                peer_box=peer_box,
                label=baseline_box.label,
                iou=iou,
                pair_id=f"{photo_id}|{baseline_annotator}|{peer_annotator}",
            )
        )
    baseline_unmatched = [baseline_boxes[index] for index in unmatched_baseline_indices]
    peer_unmatched = [peer_boxes[index] for index in unmatched_peer_indices]
    confusions: list[dict[str, Any]] = []
    # Confusions are geometric cross-class overlaps, independent of whether the
    # same-category matching step happened to pair either box with a third box.
    for baseline_box in baseline_boxes:
        for peer_box in peer_boxes:
            if baseline_box.label == peer_box.label:
                continue
            iou = box_iou(baseline_box, peer_box)
            if iou + 1e-12 < config.confusion_iou_threshold:
                continue
            confusions.append(
                {
                    "photo_id": photo_id,
                    "baseline_annotator": baseline_annotator,
                    "peer_annotator": peer_annotator,
                    "baseline_box_id": baseline_box.box_id,
                    "peer_box_id": peer_box.box_id,
                    "baseline_label": baseline_box.label,
                    "peer_label": peer_box.label,
                    "iou": round(iou, 9),
                }
            )
    confusions.sort(
        key=lambda item: (
            item["baseline_box_id"],
            item["peer_box_id"],
            item["baseline_label"],
            item["peer_label"],
        )
    )
    return PairMatch(
        photo_id=photo_id,
        baseline_annotator=baseline_annotator,
        peer_annotator=peer_annotator,
        matches=matches,
        baseline_unmatched=baseline_unmatched,
        peer_unmatched=peer_unmatched,
        confusion_candidates=confusions,
    )


def analyze_photo_matching(
    dataset: Dataset,
    photo: Photo,
    config: AnalysisConfig,
) -> tuple[str | None, list[PairMatch]]:
    """Choose a baseline and match every other annotator against it."""

    boxes = dataset.boxes_by_photo.get(photo.photo_id, [])
    annotator_ids = sorted(
        set(dataset.valid_annotators_by_photo.get(photo.photo_id, []))
        | {box.annotator_id for box in boxes}
    )
    if len(annotator_ids) < 2:
        return (annotator_ids[0] if annotator_ids else None), []
    baseline = select_baseline(dataset, photo.photo_id, annotator_ids, config)
    grouped: dict[str, list[Box]] = {}
    for box in boxes:
        grouped.setdefault(box.annotator_id, []).append(box)
    for annotator_boxes in grouped.values():
        annotator_boxes.sort(key=lambda box: (box.label, box.box_id))
    for annotator_id in annotator_ids:
        grouped.setdefault(annotator_id, [])
    pair_results: list[PairMatch] = []
    for peer in annotator_ids:
        if peer == baseline:
            continue
        pair_results.append(
            match_pair(
                baseline,
                peer,
                grouped[baseline],
                grouped[peer],
                config,
            )
        )
    pair_results.sort(key=lambda pair: pair.peer_annotator)
    return baseline, pair_results
