"""Batch scheduling, narrow-microbatch scoring, and result serialization."""

from __future__ import annotations

import csv
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .errors import BatchInputError
from .matcher import Matcher, softmax
from .schema import MatcherParams, RequestTable


ORDER_ALIASES = {
    "source": "source",
    "arrival": "source",
    "submission": "source",
    "forward": "ascending",
    "ascending": "ascending",
    "length_ascending": "ascending",
    "length_asc": "ascending",
    "reverse": "descending",
    "descending": "descending",
    "length_descending": "descending",
    "length_desc": "descending",
    "shards": "shards",
    "sharded": "shards",
    "external": "shards",
    "external_shards": "shards",
    "fragments": "shards",
    "正序": "ascending",
    "逆序": "descending",
    "外部分片": "shards",
    "分片": "shards",
    "原序": "source",
}


def canonical_order(value: str) -> str:
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if key in ORDER_ALIASES:
        return ORDER_ALIASES[key]
    # Chinese labels do not lowercase into the same form, check raw.
    raw = str(value).strip()
    if raw in ORDER_ALIASES:
        return ORDER_ALIASES[raw]
    raise BatchInputError(
        f"unknown reorder scheme {value!r}; expected source, ascending/forward, "
        "descending/reverse, or shards/external"
    )


def load_shard_map(path: str | os.PathLike[str]) -> Dict[int, str]:
    path = Path(path)
    if not path.exists():
        raise BatchInputError(f"shard assignment file not found: {path}")
    suffix = path.suffix.lower()
    result: Dict[int, str] = {}
    if suffix == ".npz":
        data = np.load(path, allow_pickle=True)
        seq_key = next((k for k in ("request_seq", "seq") if k in data.files), None)
        shard_key = next((k for k in ("shard", "shard_id", "partition") if k in data.files), None)
        if seq_key is None or shard_key is None:
            raise BatchInputError("shard NPZ needs request_seq and shard/shard_id arrays")
        for seq, shard in zip(data[seq_key].tolist(), data[shard_key].tolist()):
            result[int(seq)] = str(shard)
        return result
    if suffix == ".json":
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            if "assignments" in value:
                value = value["assignments"]
            if isinstance(value, dict):
                for seq, shard in value.items():
                    result[int(seq)] = str(shard)
                return result
        if isinstance(value, list):
            for item in value:
                result[int(item.get("request_seq", item.get("seq")))] = str(
                    item.get("shard", item.get("shard_id", item.get("partition")))
                )
            return result
        raise BatchInputError("unsupported shard JSON layout")
    delimiter = "\t" if suffix in {".tsv", ".tab"} else None
    rows = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines(), delimiter=delimiter or ","))
    rows = [row for row in rows if row and any(cell.strip() for cell in row)]
    if not rows:
        return result
    start = 1 if rows[0][0].strip().lower() in {"request_seq", "seq", "request", "id"} else 0
    for row in rows[start:]:
        if len(row) < 2:
            raise BatchInputError(f"shard row needs request_seq and shard: {row!r}")
        result[int(row[0])] = row[1].strip()
    return result


@dataclass
class RunConfig:
    microbatch_size: int = 8
    order: str = "ascending"
    shards: int = 4
    shard_map: Optional[Dict[int, str]] = None
    candidate_limit: int = 0
    max_fragments: int = 256

    def validate(self) -> None:
        if self.microbatch_size <= 0:
            raise BatchInputError("microbatch size must be positive")
        if self.shards <= 0:
            raise BatchInputError("shard count must be positive")
        if self.candidate_limit < 0:
            raise BatchInputError("candidate limit must be non-negative")
        if self.max_fragments <= 0:
            raise BatchInputError("max fragments must be positive")


@dataclass
class RunResult:
    table: RequestTable
    params: MatcherParams
    labels: List[str]
    config: RunConfig
    probabilities: np.ndarray
    rankings: np.ndarray
    logits: np.ndarray
    segment_values: np.ndarray
    valid_offsets: np.ndarray
    status: List[str]
    excluded: np.ndarray
    duplicate_positions: Dict[int, List[int]]
    elapsed_seconds: float = 0.0
    peak_rss_mib: float = 0.0
    processing_order: Optional[np.ndarray] = None
    microbatch_spans: Optional[List[Tuple[int, int]]] = None

    @property
    def n_requests(self) -> int:
        return len(self.table)

    @property
    def request_seq(self) -> np.ndarray:
        return self.table.seq

    @property
    def request_id(self) -> List[str]:
        return self.table.request_id

    @property
    def valid_len(self) -> np.ndarray:
        return self.table.valid_len

    @property
    def pad_len(self) -> np.ndarray:
        return self.table.pad_len

    @property
    def total_len(self) -> np.ndarray:
        return self.table.total_len

    @property
    def n_labels(self) -> int:
        return len(self.labels)

    def candidates(self, position: int, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        if self.status[position] == "empty":
            return []
        ranking = self.rankings[position]
        if ranking.size == 0 or int(ranking[0]) < 0:
            return []
        limit = self.config.candidate_limit if limit is None else limit
        width = len(ranking) if limit == 0 else min(limit, len(ranking))
        result = []
        for rank in range(width):
            label_index = int(ranking[rank])
            if label_index < 0:
                break
            result.append({
                "rank": rank + 1,
                "label_index": label_index,
                "label": self.labels[label_index],
                "probability": float(self.probabilities[position, label_index]),
                "logit": float(self.logits[position, label_index]),
            })
        return result

    def top_label(self, position: int) -> Optional[str]:
        candidates = self.candidates(position, limit=1)
        return None if not candidates else candidates[0]["label"]

    def ranking_diff(self, other: "RunResult") -> int:
        if self.n_requests != other.n_requests:
            raise ValueError("cannot compare runs with different request counts")
        count = 0
        for i in range(self.n_requests):
            if self.status[i] == "empty" and other.status[i] == "empty":
                continue
            if not np.array_equal(self.rankings[i], other.rankings[i]):
                count += 1
        return count


def _order_indices(table: RequestTable, config: RunConfig) -> np.ndarray:
    n = len(table)
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    seq = table.seq
    valid_len = table.valid_len
    order = canonical_order(config.order)
    if order == "source":
        return np.arange(n, dtype=np.int64)

    def length_key(indices: np.ndarray, reverse: bool) -> np.ndarray:
        if reverse:
            return indices[np.lexsort((seq[indices], -valid_len[indices]))]
        return indices[np.lexsort((seq[indices], valid_len[indices]))]

    all_indices = np.arange(n, dtype=np.int64)
    if order == "ascending":
        return length_key(all_indices, reverse=False)
    if order == "descending":
        return length_key(all_indices, reverse=True)

    # External shards: group by explicit assignment when available, otherwise
    # use a deterministic request-sequence partition.  Within every shard the
    # same length ordering applies, so a shard boundary never changes scores.
    shard_of: Dict[int, str] = {}
    if config.shard_map is not None:
        for index, seq_value in enumerate(seq.tolist()):
            shard_of[index] = str(config.shard_map.get(int(seq_value), int(seq_value) % config.shards))
    else:
        for index, seq_value in enumerate(seq.tolist()):
            shard_of[index] = str(int(seq_value) % config.shards)
    shard_names = sorted(set(shard_of.values()))
    output: List[int] = []
    for shard in shard_names:
        indices = np.asarray([i for i in all_indices.tolist() if shard_of[i] == shard], dtype=np.int64)
        if indices.size:
            output.extend(length_key(indices, reverse=False).tolist())
    return np.asarray(output, dtype=np.int64)


def process_batch(
    table: RequestTable,
    params: MatcherParams,
    labels: List[str],
    config: RunConfig,
) -> RunResult:
    config.validate()
    matcher = Matcher(params)
    if len(labels) != matcher.n_labels:
        raise BatchInputError(
            f"label count {len(labels)} does not match matcher label count {matcher.n_labels}"
        )
    table_ids = table.valid_ids
    if table_ids.size:
        offset_positions = np.searchsorted(
            table.valid_offsets, np.arange(table_ids.size, dtype=np.int64), side="right"
        ) - 1

        def line_for_offset(offset: int) -> int:
            return int(table.arrival_line[int(offset_positions[offset])])

        matcher.validate_fragment_ids(table_ids, line_by_offset=line_for_offset)
    else:
        matcher.validate_fragment_ids(table_ids)

    n = len(table)
    n_labels = matcher.n_labels
    probabilities = np.zeros((n, n_labels), dtype=np.float64)
    rankings = np.full((n, n_labels), -1, dtype=np.int64)
    logits_all = np.zeros((n, n_labels), dtype=np.float64)
    valid_offsets = table.valid_offsets.copy()
    segment_values = np.zeros((int(valid_offsets[-1]), n_labels), dtype=np.float64)

    status: List[str] = []
    excluded = np.zeros(n, dtype=bool)
    for i in range(n):
        total = int(table.total_len[i])
        valid = int(table.valid_len[i])
        ratio = (valid / total) if total else 0.0
        if valid == 0:
            status.append("empty")
            excluded[i] = True
        elif ratio < 0.3:
            status.append("low_valid")
        else:
            status.append("ranked")

    ids_to_positions: Dict[str, List[int]] = {}
    for i, request_id in enumerate(table.request_id):
        ids_to_positions.setdefault(request_id, []).append(i)
    duplicate_positions = {
        index: positions
        for positions in ids_to_positions.values()
        for index in positions
        if len(positions) > 1
    }

    processing_order = _order_indices(table, config)
    pad_width = max(1, int(table.valid_len.max()) if n else 1)
    position_weights = params.weights_for(pad_width)
    spans: List[Tuple[int, int]] = []
    for batch_start in range(0, len(processing_order), config.microbatch_size):
        batch_indices = processing_order[batch_start:batch_start + config.microbatch_size]
        spans.append((batch_start, batch_start + len(batch_indices)))
        width = len(batch_indices)
        ids_pad = np.zeros((width, pad_width), dtype=np.int64)
        weights_pad = np.zeros((width, pad_width), dtype=np.float64)
        counts = np.zeros(width, dtype=np.float64)
        for local, position in enumerate(batch_indices.tolist()):
            length = int(table.valid_len[position])
            counts[local] = length
            if length:
                start = int(table.valid_offsets[position])
                end = int(table.valid_offsets[position + 1])
                ids_pad[local, :length] = table_ids[start:end]
                weights_pad[local, :length] = position_weights[:length]
        logits, contributions = matcher.score_padded(ids_pad, weights_pad, counts)
        for local, position in enumerate(batch_indices.tolist()):
            length = int(table.valid_len[position])
            if length == 0:
                continue
            position_logits = logits[local]
            probability = softmax(position_logits)
            probabilities[position] = probability
            rankings[position] = np.argsort(-probability, kind="stable")
            logits_all[position] = position_logits
            denom = float(params.normalize_denominator(np.asarray([length], dtype=np.float64))[0])
            start = int(valid_offsets[position])
            end = int(valid_offsets[position + 1])
            segment_values[start:end] = contributions[local, :length, :] / denom

    return RunResult(
        table=table,
        params=params,
        labels=list(labels),
        config=config,
        probabilities=probabilities,
        rankings=rankings,
        logits=logits_all,
        segment_values=segment_values,
        valid_offsets=valid_offsets,
        status=status,
        excluded=excluded,
        duplicate_positions=duplicate_positions,
        processing_order=processing_order,
        microbatch_spans=spans,
    )


def peak_rss_mib() -> float:
    # ru_maxrss is inherited through fork/exec high-water accounting in some
    # Linux launch paths, which makes a child report its parent's peak.  VmHWM
    # is reset by exec and therefore describes this business process only.
    try:
        with open("/proc/self/status", "r", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("VmHWM:"):
                    return float(line.split()[1]) / 1024.0
    except OSError:
        pass
    try:
        import resource

        value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # Linux reports KiB; macOS reports bytes.  This project targets Linux.
        return value / 1024.0
    except Exception:
        return 0.0


def write_outputs(result: RunResult, out_dir: str | os.PathLike[str]) -> Dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    table = result.table
    n = result.n_requests

    requests_path = out_dir / "requests.jsonl"
    candidates_path = out_dir / "candidates.csv"
    audit_path = out_dir / "request_audit.jsonl"
    contributions_path = out_dir / "contributions.npz"
    summary_path = out_dir / "summary.json"

    candidate_rows = 0
    with requests_path.open("w", encoding="utf-8") as requests_file, \
            candidates_path.open("w", encoding="utf-8", newline="") as candidates_file, \
            audit_path.open("w", encoding="utf-8") as audit_file:
        writer = csv.writer(candidates_file, delimiter="\t", lineterminator="\n")
        writer.writerow([
            "position", "request_seq", "request_id", "status", "rank",
            "label_index", "label", "probability", "logit",
        ])
        for position in range(n):
            row = table.row(position)
            candidates = result.candidates(position)
            duplicate = position in result.duplicate_positions
            record = {
                **row,
                "status": result.status[position],
                "excluded_from_ranking": bool(result.excluded[position]),
                "duplicate": duplicate,
                "duplicate_positions": result.duplicate_positions.get(position, []),
                "n_candidates": len(candidates),
                "candidates": candidates,
            }
            requests_file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            for candidate in candidates:
                writer.writerow([
                    position,
                    row["request_seq"],
                    row["request_id"],
                    record["status"],
                    candidate["rank"],
                    candidate["label_index"],
                    candidate["label"],
                    f"{candidate['probability']:.17g}",
                    f"{candidate['logit']:.17g}",
                ])
                candidate_rows += 1
            top = candidates[0] if candidates else None
            audit = {
                "position": position,
                "request_seq": row["request_seq"],
                "request_id": row["request_id"],
                "arrival_line": row["arrival_line"],
                "arrival_seq": row["arrival_seq"],
                "status": record["status"],
                "excluded_from_ranking": record["excluded_from_ranking"],
                "duplicate": duplicate,
                "duplicate_positions": record["duplicate_positions"],
                "valid_len": row["valid_len"],
                "pad_len": row["pad_len"],
                "total_len": row["total_len"],
                "valid_ratio": row["valid_ratio"],
                "n_candidates": len(candidates),
                "top_candidate": None if top is None else {
                    "rank": 1,
                    "label_index": top["label_index"],
                    "label": top["label"],
                    "probability": top["probability"],
                },
                "ranking": [
                    int(value) for value in result.rankings[position].tolist()
                    if int(value) >= 0
                ],
                "candidate_count": len(candidates),
            }
            audit_file.write(json.dumps(audit, ensure_ascii=False, separators=(",", ":")) + "\n")

    np.savez(
        contributions_path,
        request_seq=table.seq,
        request_id=np.asarray(table.request_id, dtype=object),
        valid_len=table.valid_len,
        pad_len=table.pad_len,
        total_len=table.total_len,
        valid_offsets=result.valid_offsets,
        segment_values=result.segment_values,
        probabilities=result.probabilities,
        rankings=result.rankings,
        status=np.asarray(result.status, dtype=object),
        excluded=result.excluded,
    )

    counts = {
        "requests": n,
        "ranked": int(sum(1 for value in result.status if value == "ranked")),
        "low_valid": int(sum(1 for value in result.status if value == "low_valid")),
        "empty": int(sum(1 for value in result.status if value == "empty")),
        "excluded_from_ranking": int(result.excluded.sum()),
        "duplicate_occurrences": int(sum(1 for value in result.duplicate_positions)),
        "candidate_rows": candidate_rows,
        "total_fragments": int(table.n_total_fragments),
        "valid_fragments": int(table.n_valid_fragments),
        "padding_fragments": int(table.n_total_fragments - table.n_valid_fragments),
    }
    summary = {
        "kernel": "termbatch",
        "version": "1.0.0",
        "n_requests": n,
        "n_labels": result.n_labels,
        "vocab_size": result.params.vocab_size,
        "microbatch_size": result.config.microbatch_size,
        "order": result.config.order,
        "shards": result.config.shards,
        "pad_width": int(max(1, table.valid_len.max()) if n else 1),
        "counts": counts,
        "elapsed_seconds": result.elapsed_seconds,
        "peak_rss_mib": result.peak_rss_mib,
        "files": {
            "requests": str(requests_path),
            "candidates": str(candidates_path),
            "audit": str(audit_path),
            "contributions": str(contributions_path),
        },
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def run_to_directory(
    table: RequestTable,
    params: MatcherParams,
    labels: List[str],
    config: RunConfig,
    out_dir: str | os.PathLike[str],
) -> Tuple[RunResult, Dict[str, Any]]:
    start = time.perf_counter()
    result = process_batch(table, params, labels, config)
    result.elapsed_seconds = time.perf_counter() - start
    result.peak_rss_mib = peak_rss_mib()
    write_start = time.perf_counter()
    summary = write_outputs(result, out_dir)
    write_elapsed = time.perf_counter() - write_start
    # The contract measures from reading all requests to writing all outputs.
    # The caller adds read time; here we retain both scoring and serialization.
    result.elapsed_seconds += write_elapsed
    result.peak_rss_mib = peak_rss_mib()
    summary["score_seconds"] = result.elapsed_seconds - write_elapsed
    summary["write_seconds"] = write_elapsed
    summary["elapsed_seconds"] = result.elapsed_seconds
    summary["peak_rss_mib"] = result.peak_rss_mib
    Path(out_dir, "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result, summary

