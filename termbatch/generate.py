"""Deterministic fixture, matcher parameter, and reference generation."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .reference import write_reference
from .schema import MatcherParams, RequestTable, _assemble


LABELS = [
    "机械工程",
    "电气工程",
    "计算机科学",
    "材料科学",
    "建筑工程",
    "化学工程",
    "生物医学",
    "环境工程",
    "能源动力",
    "交通运输",
    "航空航天",
    "农业工程",
]


def make_params(*, vocab_size: int = 512, n_labels: int = 12, dim: int = 24, seed: int = 20261211) -> MatcherParams:
    rng = np.random.default_rng(seed)
    fragment_embedding = rng.normal(0.0, 1.0 / np.sqrt(dim), size=(vocab_size, dim))
    label_embedding = rng.normal(0.0, 1.0 / np.sqrt(dim), size=(n_labels, dim))
    score_table = fragment_embedding @ label_embedding.T
    bias = rng.normal(0.0, 0.15, size=n_labels)
    position_weights = np.ones(256, dtype=np.float64)
    return MatcherParams(
        score_table=score_table,
        bias=bias,
        temperature=1.0,
        normalization="mean",
        position_weights=position_weights,
        label_names=list(LABELS[:n_labels]),
        meta={"seed": seed, "dim": dim, "format": "term-matcher/v1"},
    )


def write_params(params: MatcherParams, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        path,
        score_table=params.score_table,
        label_bias=params.bias,
        temperature=np.asarray([params.temperature]),
        normalization=np.asarray([params.normalization]),
        position_weights=params.position_weights,
        label_names=np.asarray(params.label_names, dtype=object),
    )


def write_labels(labels: List[str], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["label_index\tlabel"]
    lines.extend(f"{index}\t{label}" for index, label in enumerate(labels))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _request_shape(seq: int, *, max_fragments: int) -> tuple[int, int]:
    rng = np.random.default_rng([20261211, seq])
    bucket = seq % 50
    if bucket == 0:
        return 0, 0
    if bucket == 1:
        return 1, int(rng.integers(0, 17))
    if 2 <= bucket <= 7:
        valid = int(rng.integers(2, 13))
        pad = min(max_fragments - valid, 3 * valid + int(rng.integers(0, 4)))
        return valid, pad
    if 8 <= bucket <= 14:
        valid = int(rng.integers(2, 81))
        return valid, 0
    if seq % 211 == 0:
        return max_fragments, 0
    if seq % 197 == 0:
        valid = int(rng.integers(180, max_fragments + 1))
        pad = min(max_fragments - valid, int(rng.integers(0, 12)))
        return valid, pad
    if seq % 173 == 0:
        valid = int(rng.integers(2, 21))
        pad = min(max_fragments - valid, int(rng.integers(valid, 3 * valid + 1)))
        return valid, pad
    valid = int(rng.integers(4, 121))
    room = max_fragments - valid
    pad = int(rng.integers(0, min(valid, room) + 1))
    return valid, pad


def make_request_rows(
    n_requests: int,
    *,
    vocab_size: int = 512,
    max_fragments: int = 256,
    master_seed: int = 20261211,
    duplicate_mod: int = 137,
    duplicate_rem: int = 7,
    duplicate_start: int = 16,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for seq in range(n_requests):
        rng = np.random.default_rng([master_seed, 91, seq])
        valid, pad = _request_shape(seq, max_fragments=max_fragments)
        total = valid + pad
        fragments = rng.integers(0, vocab_size, size=total, dtype=np.int64).tolist()
        mask = [1] * valid + [0] * pad
        rows.append({
            "submission_position": seq,
            "request_seq": seq,
            "request_id": f"TQ-{seq:05d}",
            "fragments": fragments,
            "valid_len": valid,
            "pad_len": pad,
            "total_len": total,
            "mask": mask,
            "arrival_seq": seq,
        })

    # Every 137th request is a literal duplicate of an earlier submission.
    # The content and request_id are copied, but the duplicate keeps its own
    # request_seq and is scored independently.
    for seq in range(duplicate_start, n_requests):
        if seq % duplicate_mod == duplicate_rem:
            source = seq - 7
            if source >= 0 and rows[source]["request_id"] != rows[seq]["request_id"]:
                rows[seq]["request_id"] = rows[source]["request_id"]
                rows[seq]["fragments"] = list(rows[source]["fragments"])
                rows[seq]["valid_len"] = rows[source]["valid_len"]
                rows[seq]["pad_len"] = rows[source]["pad_len"]
                rows[seq]["total_len"] = rows[source]["total_len"]
                rows[seq]["mask"] = list(rows[source]["mask"])
    return rows


def _row_to_parts(row: Dict[str, Any], line: int) -> Dict[str, Any]:
    return {
        "seq": int(row["request_seq"]),
        "request_id": str(row["request_id"]),
        "fragments": list(row["fragments"]),
        "valid_len": int(row["valid_len"]),
        "pad_len": int(row["pad_len"]),
        "total_len": int(row["total_len"]),
        "mask": np.asarray(row["mask"], dtype=bool),
        "arrival_seq": int(row["arrival_seq"]),
        "arrival_line": line,
    }


def build_table(rows: List[Dict[str, Any]], *, source: str = "generated") -> RequestTable:
    parsed = []
    for index, row in enumerate(rows):
        parts = _row_to_parts(row, index + 1)
        if len(parts["fragments"]) != parts["total_len"]:
            raise ValueError("generated row has inconsistent total_len")
        if len(parts["mask"]) != parts["total_len"]:
            raise ValueError("generated row has inconsistent mask length")
        if int(parts["mask"][: parts["valid_len"]].sum()) != parts["valid_len"]:
            raise ValueError("generated row has invalid mask prefix")
        parsed.append(parts)
    parsed.sort(key=lambda item: item["seq"])
    return _assemble(parsed, source=source, token_map={})


def write_requests_tsv(
    rows: List[Dict[str, Any]],
    path: str | Path,
    *,
    arrival_permutation: Optional[np.ndarray] = None,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = len(rows)
    permutation = np.arange(n, dtype=np.int64) if arrival_permutation is None else np.asarray(arrival_permutation, dtype=np.int64)
    lines = ["arrival_seq\trequest_seq\trequest_id\tfragments\tvalid_len\tpad_len\tmask"]
    for arrival, index in enumerate(permutation.tolist()):
        row = rows[int(index)]
        fragments = " ".join(str(int(value)) for value in row["fragments"])
        mask = "".join("1" if int(value) else "0" for value in row["mask"])
        lines.append(
            f"{arrival}\t{int(row['request_seq'])}\t{row['request_id']}\t{fragments}\t"
            f"{int(row['valid_len'])}\t{int(row['pad_len'])}\t{mask}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_shards_tsv(
    rows: List[Dict[str, Any]],
    path: str | Path,
    *,
    n_shards: int = 8,
    arrival_permutation: Optional[np.ndarray] = None,
) -> None:
    """Write an external, non-trivial request_seq -> shard assignment."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = len(rows)
    permutation = np.arange(n, dtype=np.int64) if arrival_permutation is None else np.asarray(arrival_permutation, dtype=np.int64)
    lines = ["request_seq\tshard"]
    for arrival_rank, index in enumerate(permutation.tolist()):
        row = rows[int(index)]
        lines.append(f"{int(row['request_seq'])}\text-{arrival_rank % n_shards:02d}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_dataset(
    directory: str | Path,
    *,
    n_requests: int,
    vocab_size: int = 512,
    max_fragments: int = 256,
    seed: int = 20261211,
    shuffle_seed: Optional[int] = None,
    duplicate_mod: int = 137,
    duplicate_rem: int = 7,
    duplicate_start: int = 16,
) -> Dict[str, Any]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    params = make_params(vocab_size=vocab_size, n_labels=len(LABELS), seed=seed)
    labels = list(params.label_names or LABELS)
    rows = make_request_rows(
        n_requests, vocab_size=vocab_size, max_fragments=max_fragments, master_seed=seed,
        duplicate_mod=duplicate_mod, duplicate_rem=duplicate_rem,
        duplicate_start=duplicate_start,
    )
    shuffle_rng = np.random.default_rng(seed if shuffle_seed is None else shuffle_seed)
    permutation = shuffle_rng.permutation(n_requests)
    write_requests_tsv(rows, directory / "requests.tsv", arrival_permutation=permutation)
    write_shards_tsv(rows, directory / "shards.tsv", n_shards=8, arrival_permutation=permutation)
    write_params(params, directory / "matcher_params.npz")
    write_labels(labels, directory / "labels.tsv")
    table = build_table(rows, source=str(directory / "requests.tsv"))
    report = write_reference(table, params, labels, directory / "reference", segment_candidates=4)
    config = {
        "format": "term-batch/v1",
        "n_requests": n_requests,
        "max_fragments": max_fragments,
        "vocab_size": vocab_size,
        "n_labels": len(labels),
        "microbatch_widths": [1, 8, 32],
        "reorder_schemes": ["source", "ascending", "descending", "shards"],
        "shards": 4,
        "external_shard_file": "shards.tsv",
        "external_shard_count": 8,
        "candidate_limit": 0,
        "reference": report,
        "total_fragments": int(table.n_total_fragments),
        "valid_fragments": int(table.n_valid_fragments),
        "empty_requests": int(np.sum(table.valid_len == 0)),
        "single_fragment_requests": int(np.sum(table.valid_len == 1)),
        "low_valid_requests": int(np.sum(
            (table.valid_len > 0) & (table.pad_len > 0)
            & ((table.valid_len / np.maximum(table.total_len, 1)) < 0.3)
        )),
        "duplicate_id_occurrences": int(sum(
            count for count in Counter(table.request_id).values() if count > 1
        )),
    }
    (directory / "batch_config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return config


def generate_all(root: str | Path = "data") -> Dict[str, Any]:
    root = Path(root)
    base = generate_dataset(root / "base", n_requests=1600, seed=20261211, shuffle_seed=7301)
    triple = generate_dataset(root / "triple", n_requests=4800, seed=20261211, shuffle_seed=9107)
    edge = generate_dataset(
        root / "edge", n_requests=48, seed=20261211, shuffle_seed=5501,
        duplicate_mod=11, duplicate_rem=5, duplicate_start=11,
    )
    manifest = {"base": base, "triple": triple, "edge": edge}
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest

