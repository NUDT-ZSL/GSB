"""Independent full-single, no-padding reference builder.

This module deliberately does not use the microbatch scheduler.  It walks every
request once, filters the effective prefix, and scores it with the same fixed
matcher contract.  The resulting NPZ is the independent comparison target.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

from .matcher import Matcher, softmax
from .schema import MatcherParams, RequestTable


def build_reference(
    table: RequestTable,
    params: MatcherParams,
    labels: List[str],
    *,
    segment_candidates: int = 4,
) -> Dict[str, np.ndarray]:
    matcher = Matcher(params)
    n = len(table)
    n_labels = matcher.n_labels
    probabilities = np.zeros((n, n_labels), dtype=np.float64)
    rankings = np.full((n, n_labels), -1, dtype=np.int64)
    logits = np.zeros((n, n_labels), dtype=np.float64)
    segment_totals = np.zeros((n, n_labels), dtype=np.float64)
    valid_lengths = table.valid_len.astype(np.int64, copy=True)
    segment_offsets = table.valid_offsets.copy()
    k = max(1, min(int(segment_candidates), n_labels))
    segment_values = np.zeros((int(segment_offsets[-1]), k), dtype=np.float64)
    segment_candidate_indices = np.full((n, k), -1, dtype=np.int64)

    for position in range(n):
        ids = table.valid_ids_for(position)
        length = int(ids.size)
        if length == 0:
            continue
        position_logits, contribution = matcher.score_single(ids)
        probability = softmax(position_logits)
        ranking = np.argsort(-probability, kind="stable")
        probabilities[position] = probability
        rankings[position] = ranking
        logits[position] = position_logits
        segment_totals[position] = contribution.sum(axis=0, dtype=np.float64)
        start = int(segment_offsets[position])
        end = int(segment_offsets[position + 1])
        selected = ranking[:k]
        segment_candidate_indices[position] = selected
        segment_values[start:end, :len(selected)] = contribution[:, selected]

    return {
        "request_seq": table.seq,
        "request_id": np.asarray(table.request_id, dtype=object),
        "valid_lengths": valid_lengths,
        "probabilities": probabilities,
        "rankings": rankings,
        "logits": logits,
        "segment_totals": segment_totals,
        "segment_offsets": segment_offsets,
        "segment_values": segment_values,
        "segment_candidate_indices": segment_candidate_indices,
        "label_names": np.asarray(labels, dtype=object),
    }


def write_reference(
    table: RequestTable,
    params: MatcherParams,
    labels: List[str],
    directory: str | Path,
    *,
    segment_candidates: int = 4,
) -> Dict[str, Any]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    arrays = build_reference(table, params, labels, segment_candidates=segment_candidates)
    np.savez(directory / "reference_outputs.npz", **arrays)
    report = {
        "format": "term-reference/v1",
        "n_requests": len(table),
        "n_labels": len(labels),
        "total_fragments": int(table.n_total_fragments),
        "valid_fragments": int(table.n_valid_fragments),
        "padding_fragments": int(table.n_total_fragments - table.n_valid_fragments),
        "empty_requests": int(np.sum(table.valid_len == 0)),
        "segment_candidates": int(max(1, min(segment_candidates, len(labels)))),
        "description": (
            "Full single-request, no reordering, no padding; mean-normalized "
            "fixed-weight additive matcher."
        ),
    }
    (directory / "reference_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report

