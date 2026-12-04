"""Deterministic synthetic braille sample generation and windowing.

All sequences are produced from fixed integer seeds and the rule functions in
:mod:`braille_distill.vocab`; there is no external corpus.  The same seed always
reproduces identical samples, windows and sample ordering.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .model import CONTEXT, pad_left
from .vocab import (
    DIGITS,
    DOMAINS,
    LETTERS,
    SYMBOLS,
    TOKEN_TO_ID,
    encode,
    transform,
)

SOURCE_POOL = LETTERS + DIGITS + SYMBOLS + ["SP", "LPAREN", "RPAREN"]


@dataclass(frozen=True)
class SplitSpec:
    """Size and seed of one deterministic data split for one domain."""

    domain: str
    split: str
    size: int
    seed: int
    min_len: int
    max_len: int


def _generate_sequence(rng: np.random.Generator, min_len: int, max_len: int) -> list[str]:
    """Generate one structured source sequence with words, numbers and groups."""
    length = int(rng.integers(min_len, max_len + 1))
    tokens: list[str] = []
    pos = 0
    while pos < length:
        choice = rng.integers(0, 6)
        if choice < 3:  # plain letter word, length 2..4
            word_len = int(min(rng.integers(2, 5), length - pos))
            word_len = max(1, word_len)
            tokens.extend(str(LETTERS[int(rng.integers(0, len(LETTERS)))]) for _ in range(word_len))
            pos += word_len
        elif choice < 5:  # digit run, length 1..3
            run_len = int(max(1, min(rng.integers(1, 4), length - pos)))
            tokens.extend(str(DIGITS[int(rng.integers(0, len(DIGITS)))]) for _ in range(run_len))
            pos += run_len
        else:  # operator / structural token
            token = SOURCE_POOL[int(rng.integers(len(LETTERS) + len(DIGITS), len(SOURCE_POOL)))]
            tokens.append(str(token))
            pos += 1
        if pos < length and rng.integers(0, 3) > 0:
            tokens.append("SP")
            pos += 1
    return tokens[:length]


def make_split(spec: SplitSpec) -> dict:
    """Build one split with source, per-domain targets and aligned windows.

    The returned dictionary contains raw token strings, vocabulary ids and, for
    every domain, fixed-shape context windows plus next-token hard labels.
    """
    if spec.domain not in DOMAINS:
        raise ValueError(f"unknown domain {spec.domain!r}")
    rng = np.random.default_rng(spec.seed)
    records = []
    for seq_index in range(spec.size):
        source = _generate_sequence(rng, spec.min_len, spec.max_len)
        source_ids = encode(source)
        targets = {domain: encode(transform(source, domain)) for domain in DOMAINS}
        records.append(
            {
                "seq_id": f"{spec.domain}-{spec.split}-{seq_index:04d}",
                "source": source,
                "source_ids": source_ids,
                "target_ids": targets,
            }
        )

    return {
        "domain": spec.domain,
        "split": spec.split,
        "spec": {
            "size": spec.size,
            "seed": spec.seed,
            "min_len": spec.min_len,
            "max_len": spec.max_len,
        },
        "records": records,
    }


def windows_for(
    records: list[dict], domain: str
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Flatten records into ``(context_ids, labels, record_index)`` arrays.

    Context windows are left padded with ``<PAD>`` so that even the first token
    of every sequence has a full :data:`CONTEXT` window.
    """
    contexts: list[list[int]] = []
    labels: list[int] = []
    record_index: list[int] = []
    domain_index = DOMAINS.index(domain)
    domain_ids: list[int] = []
    for index, record in enumerate(records):
        source_ids = record["source_ids"]
        target_ids = record["target_ids"][domain]
        for pos, label in enumerate(target_ids):
            window_source = source_ids[max(0, pos - CONTEXT + 1): pos + 1]
            contexts.append(pad_left(window_source, CONTEXT))
            labels.append(int(label))
            record_index.append(index)
            domain_ids.append(domain_index)
    return (
        np.asarray(contexts, dtype=np.int64),
        np.asarray(labels, dtype=np.int64),
        np.asarray(record_index, dtype=np.int64),
        np.asarray(domain_ids, dtype=np.int64),
    )


def build_all_splits(config: dict) -> dict:
    """Construct training and validation splits for all three domains.

    ``config`` follows the schema written by ``main.py setup``::

        {"data": {"train_per_domain": int, "val_per_domain": int,
                  "seed": int, "min_len": int, "max_len": int}}
    """
    data_cfg = config["data"]
    base_seed = int(data_cfg["seed"])
    min_len = int(data_cfg["min_len"])
    max_len = int(data_cfg["max_len"])
    train_size = int(data_cfg["train_per_domain"])
    val_size = int(data_cfg["val_per_domain"])

    splits: dict[str, dict[str, dict]] = {"train": {}, "val": {}}
    for domain_index, domain in enumerate(DOMAINS):
        train_spec = SplitSpec(
            domain=domain,
            split="train",
            size=train_size,
            seed=base_seed + 100 * domain_index + 1,
            min_len=min_len,
            max_len=max_len,
        )
        val_spec = SplitSpec(
            domain=domain,
            split="val",
            size=val_size,
            seed=base_seed + 100 * domain_index + 2,
            min_len=min_len,
            max_len=max_len,
        )
        splits["train"][domain] = make_split(train_spec)
        splits["val"][domain] = make_split(val_spec)
    return splits


def combined_training_arrays(splits: dict) -> dict:
    """Interleave the three domain training splits deterministically.

    Returns per-domain arrays and a single globally shuffled array set so that
    the student sees the same batch order for a fixed seed.
    """
    per_domain = {}
    all_contexts = []
    all_labels = []
    all_domains = []
    for domain_index, domain in enumerate(DOMAINS):
        contexts, labels, _, domain_ids = windows_for(
            splits["train"][domain]["records"], domain
        )
        per_domain[domain] = {"contexts": contexts, "labels": labels}
        all_contexts.append(contexts)
        all_labels.append(labels)
        all_domains.append(domain_ids)

    contexts = np.concatenate(all_contexts, axis=0)
    labels = np.concatenate(all_labels, axis=0)
    domain_idx = np.concatenate(all_domains, axis=0)
    return {
        "per_domain": per_domain,
        "contexts": contexts,
        "labels": labels,
        "domain_idx": domain_idx,
    }


def validation_arrays(splits: dict) -> dict:
    """Return deterministic validation window arrays for every domain."""
    result = {}
    for domain in DOMAINS:
        contexts, labels, record_index, domain_ids = windows_for(
            splits["val"][domain]["records"], domain
        )
        result[domain] = {
            "contexts": contexts,
            "labels": labels,
            "record_index": record_index,
            "domain_ids": domain_ids,
            "records": splits["val"][domain]["records"],
        }
    return result


def structural_mask(labels: np.ndarray, token_names: tuple[str, ...]) -> np.ndarray:
    """Boolean mask selecting labels belonging to a token-id collection."""
    mask = np.isin(labels, list(token_names))
    return mask


def source_boundary_mask(records: list[dict], record_index: np.ndarray) -> np.ndarray:
    """Mask of target positions whose aligned source token is ``SP``."""
    sp_id = TOKEN_TO_ID["SP"]
    mask = np.zeros(record_index.shape, dtype=bool)
    cursor = 0
    for index, record in enumerate(records):
        source_ids = record["source_ids"]
        for pos, source_id in enumerate(source_ids):
            if cursor >= mask.shape[0]:
                break
            if record_index[cursor] != index:
                raise AssertionError("record_index must follow flattened order")
            mask[cursor] = source_id == sp_id
            cursor += 1
    if cursor != mask.shape[0]:
        raise AssertionError("boundary mask does not cover all positions")
    return mask


def split_to_jsonable(split: dict) -> dict:
    """Convert an in-memory split to compact JSON-serializable metadata."""
    return {
        "domain": split["domain"],
        "split": split["split"],
        "spec": split["spec"],
        "records": [
            {
                "seq_id": record["seq_id"],
                "source": record["source"],
                "source_ids": record["source_ids"],
                "target_ids": record["target_ids"],
            }
            for record in split["records"]
        ],
    }


def split_from_jsonable(payload: dict) -> dict:
    """Rebuild an in-memory split from persisted JSON metadata."""
    return {
        "domain": payload["domain"],
        "split": payload["split"],
        "spec": payload["spec"],
        "records": payload["records"],
    }


# Re-exported for callers that only need the structural token vocabulary.
__all__ = [
    "SplitSpec",
    "make_split",
    "windows_for",
    "build_all_splits",
    "combined_training_arrays",
    "validation_arrays",
    "structural_mask",
    "source_boundary_mask",
    "split_to_jsonable",
    "split_from_jsonable",
]
