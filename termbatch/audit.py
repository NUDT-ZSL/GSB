"""On-demand request audit without persisting per-fragment rows for every query."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .errors import BatchInputError
from .matcher import Matcher, softmax
from .schema import MatcherParams, RequestTable


def audit_request(
    table: RequestTable,
    params: MatcherParams,
    labels: List[str],
    output_dir: str | Path,
    *,
    request_seq: Optional[int] = None,
    request_id: Optional[str] = None,
    candidate_index: Optional[int] = None,
) -> List[Dict[str, Any]]:
    if request_seq is None and request_id is None:
        raise BatchInputError("audit requires --request-seq or --request-id")
    positions: List[int] = []
    if request_seq is not None:
        matches = np.flatnonzero(table.seq == int(request_seq))
        if matches.size == 0:
            raise BatchInputError(f"request_seq {request_seq} not present in this batch")
        positions.extend(int(value) for value in matches.tolist())
    if request_id is not None:
        matches = [i for i, value in enumerate(table.request_id) if value == request_id]
        if not matches:
            raise BatchInputError(f"request_id {request_id!r} not present in this batch")
        if positions:
            positions = [i for i in positions if i in matches]
        else:
            positions = matches

    output_dir = Path(output_dir)
    data = np.load(output_dir / "contributions.npz", allow_pickle=True)
    saved_seq = np.asarray(data["request_seq"], dtype=np.int64)
    saved_offsets = np.asarray(data["valid_offsets"], dtype=np.int64)
    saved_segments = np.asarray(data["segment_values"], dtype=np.float64)
    saved_probabilities = np.asarray(data["probabilities"], dtype=np.float64)
    saved_rankings = np.asarray(data["rankings"], dtype=np.int64)
    saved_status = [str(value) for value in data["status"].tolist()]
    matcher = Matcher(params)
    records: List[Dict[str, Any]] = []
    for position in positions:
        row = table.row(position)
        ids = table.valid_ids_for(position)
        if int(row["request_seq"]) != int(saved_seq[position]):
            raise BatchInputError(
                f"saved output request_seq {int(saved_seq[position])} does not match "
                f"input request_seq {row['request_seq']} at position {position}"
            )
        if len(ids) == 0:
            records.append({
                **row,
                "status": saved_status[position],
                "candidates": [],
                "ranking": [],
                "segments": [],
                "padding_contribution_total": 0.0,
                "saved_output_consistent": True,
            })
            continue
        position_logits, contribution = matcher.score_single(ids)
        probability = softmax(position_logits)
        ranking = np.argsort(-probability, kind="stable")
        chosen = int(ranking[0] if candidate_index is None else candidate_index)
        if chosen < 0 or chosen >= len(labels):
            raise BatchInputError(f"candidate index {chosen} outside [0,{len(labels)})")
        start = int(saved_offsets[position])
        end = int(saved_offsets[position + 1])
        saved_values = saved_segments[start:end, chosen]
        computed_values = contribution[:, chosen]
        segment_error = np.abs(saved_values - computed_values)
        saved_rank = saved_rankings[position]
        saved_rank = saved_rank[saved_rank >= 0]
        candidates = []
        for rank, label_index in enumerate(saved_rank.tolist(), start=1):
            candidates.append({
                "rank": rank,
                "label_index": int(label_index),
                "label": labels[int(label_index)],
                "probability": float(saved_probabilities[position, int(label_index)]),
            })
        record = {
            **row,
            "status": saved_status[position],
            "candidate_index": chosen,
            "candidate_label": labels[chosen],
            "candidate_probability": float(saved_probabilities[position, chosen]),
            "ranking": [int(value) for value in saved_rank.tolist()],
            "candidates": candidates,
            "segments": [
                {
                    "segment_index": segment_index,
                    "fragment_id": int(ids[segment_index]),
                    "contribution": float(computed_values[segment_index]),
                }
                for segment_index in range(len(ids))
            ],
            "padding_contribution_total": 0.0,
            "saved_output_consistent": bool(
                segment_error.size == 0 or float(segment_error.max()) <= 1e-12
            ),
            "saved_output_max_segment_difference": float(segment_error.max()) if segment_error.size else 0.0,
        }
        records.append(record)
    return records


def write_audit(records: List[Dict[str, Any]], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(records) == 1:
        path.write_text(json.dumps(records[0], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        with path.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

