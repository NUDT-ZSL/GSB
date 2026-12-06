from __future__ import annotations

import json
import math
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import torch

from .config import CATEGORY_FILES, CATEGORY_KEYS, read_json, write_json
from .deterministic import value_hash
from .tokenizer import DomainTokenizer


@dataclass
class CorpusStore:
    records: dict[str, list[dict]]
    sample_by_id: dict[str, dict]

    @classmethod
    def load(cls, data_dir: str | Path) -> "CorpusStore":
        data_dir = Path(data_dir)
        records: dict[str, list[dict]] = {}
        sample_by_id: dict[str, dict] = {}
        for category in CATEGORY_KEYS:
            path = data_dir / "corpus" / CATEGORY_FILES[category]
            category_records = []
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    category_records.append(record)
                    sample_by_id[record["sample_id"]] = record
            records[category] = category_records
        validation_path = data_dir / "validation" / "domain_validation.jsonl"
        with validation_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    record = json.loads(line)
                    sample_by_id[record["sample_id"]] = record
        return cls(records=records, sample_by_id=sample_by_id)


def load_validation_records(data_dir: Path) -> list[dict]:
    records = []
    with (data_dir / "validation" / "domain_validation.jsonl").open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(json.loads(line))
    return records


def allocate_weighted_counts(total: int, weights: dict[str, float]) -> dict[str, int]:
    normalized = {category: float(weights[category]) for category in CATEGORY_KEYS}
    weight_sum = sum(normalized.values())
    if weight_sum <= 0:
        raise ValueError("curriculum weights must have a positive sum")
    normalized = {category: value / weight_sum for category, value in normalized.items()}
    exact = {category: total * normalized[category] for category in CATEGORY_KEYS}
    counts = {category: int(math.floor(value)) for category, value in exact.items()}
    remainder = total - sum(counts.values())
    ranking = sorted(
        CATEGORY_KEYS,
        key=lambda category: (-(exact[category] - counts[category]), CATEGORY_KEYS.index(category)),
    )
    for category in ranking[:remainder]:
        counts[category] += 1
    return counts


def _category_sequence(
    category_counts: dict[str, int],
    rng: random.Random,
) -> list[str]:
    sequence = [category for category, count in category_counts.items() for _ in range(count)]
    rng.shuffle(sequence)
    return sequence


def _record_pools(
    corpus: CorpusStore,
    rng: random.Random,
) -> dict[str, list[int]]:
    pools: dict[str, list[int]] = {}
    for category in CATEGORY_KEYS:
        indices = list(range(len(corpus.records[category])))
        rng.shuffle(indices)
        pools[category] = indices
    return pools


def build_training_schedule(
    data_dir: str | Path,
    artifact_dir: str | Path,
    tokenizer: DomainTokenizer,
    seed: int,
) -> dict:
    data_dir = Path(data_dir)
    artifact_dir = Path(artifact_dir)
    corpus = CorpusStore.load(data_dir)
    curriculum = read_json(data_dir / "configs" / "curriculum.json")
    batch_size = int(curriculum["effective_batch_size"])
    tolerance = float(curriculum["frequency_tolerance"])

    updates: list[dict] = []
    stage_rows: list[dict] = []
    sampler_rebuild_events: list[dict] = []
    global_step = 0

    for stage_index, stage in enumerate(curriculum["stages"]):
        # A fresh RNG and fresh record pools implement the required sampler reset.
        stage_seed = seed + 104729 * (stage_index + 1)
        rng = random.Random(stage_seed)
        pools = _record_pools(corpus, rng)
        cursor = {category: 0 for category in CATEGORY_KEYS}
        stage_total = int(stage["steps"]) * batch_size
        expected_counts = allocate_weighted_counts(stage_total, stage["weights"])
        category_stream = _category_sequence(expected_counts, rng)
        actual_counts: Counter[str] = Counter()
        sampler_rebuild_events.append(
            {
                "stage_index": stage_index,
                "stage": stage["name"],
                "action": "clear_and_rebuild_sampler",
                "seed": stage_seed,
            }
        )

        for local_step in range(int(stage["steps"])):
            sample_entries: list[dict] = []
            for position in range(batch_size):
                category = category_stream[local_step * batch_size + position]
                index = pools[category][cursor[category] % len(pools[category])]
                cursor[category] += 1
                record = corpus.records[category][index]
                actual_counts[category] += 1
                sample_entries.append(
                    {
                        "category": category,
                        "record_index": index,
                        "sample_id": record["sample_id"],
                        "mask_seed": stage_seed + global_step * batch_size + position + 17,
                    }
                )
            updates.append(
                {
                    "global_step": global_step,
                    "stage_index": stage_index,
                    "stage": stage["name"],
                    "local_step": local_step,
                    "samples": sample_entries,
                }
            )
            global_step += 1

        deviations = {
            category: abs(actual_counts[category] / stage_total - float(stage["weights"][category]) / sum(stage["weights"].values()))
            for category in CATEGORY_KEYS
        }
        within = all(value <= tolerance for value in deviations.values())
        stage_rows.append(
            {
                "stage_index": stage_index,
                "stage": stage["name"],
                "steps": int(stage["steps"]),
                "batch_size": batch_size,
                "total_samples": stage_total,
                "configured_weights": {
                    category: float(stage["weights"][category]) for category in CATEGORY_KEYS
                },
                "expected_counts": expected_counts,
                "actual_counts": {category: actual_counts[category] for category in CATEGORY_KEYS},
                "actual_frequencies": {
                    category: actual_counts[category] / stage_total for category in CATEGORY_KEYS
                },
                "max_absolute_frequency_deviation": max(deviations.values()),
                "tolerance": tolerance,
                "within_tolerance": within,
            }
        )

    schedule = {
        "format_version": 1,
        "seed": seed,
        "effective_batch_size": batch_size,
        "tokenizer_vocab_sha256": value_hash(tokenizer.vocab),
        "updates": updates,
        "curriculum": {
            "stages": stage_rows,
            "sampler_rebuild_events": sampler_rebuild_events,
            "all_within_tolerance": all(row["within_tolerance"] for row in stage_rows),
        },
    }
    schedule["sample_order_hash"] = value_hash(updates)
    write_json(data_dir / "snapshots" / "sample_order.json", schedule)
    write_json(
        artifact_dir / "curriculum_ratios.json",
        {
            "seed": seed,
            "sample_order_hash": schedule["sample_order_hash"],
            "effective_batch_size": batch_size,
            "stages": stage_rows,
            "sampler_rebuild_events": sampler_rebuild_events,
            "all_within_tolerance": schedule["curriculum"]["all_within_tolerance"],
        },
    )
    return schedule


def load_training_schedule(data_dir: str | Path) -> dict:
    return read_json(Path(data_dir) / "snapshots" / "sample_order.json")


def _random_mask_positions(
    token_ids: list[int],
    mask_probability: float,
    seed: int,
    tokenizer: DomainTokenizer,
) -> list[int]:
    candidates = [
        index
        for index, token_id in enumerate(token_ids)
        if token_id not in {tokenizer.pad_id, tokenizer.cls_id, tokenizer.sep_id}
    ]
    if not candidates:
        return []
    rng = random.Random(seed)
    selected = [index for index in candidates if rng.random() < mask_probability]
    if not selected:
        selected = [rng.choice(candidates)]
    return selected


def build_sample_tensors(
    record: dict,
    tokenizer: DomainTokenizer,
    mask_seed: int,
    mask_probability: float,
    *,
    mask_all_terms: bool = False,
) -> tuple[list[int], list[int]]:
    token_ids = tokenizer.encode(record["text"])
    labels = list(token_ids)
    if mask_all_terms:
        term_ids = {tokenizer.token_to_id[term] for term in record.get("vegetation_terms", []) if term in tokenizer.token_to_id}
        positions = [
            index
            for index, token_id in enumerate(token_ids)
            if token_id in term_ids and token_id not in {tokenizer.cls_id, tokenizer.sep_id}
        ]
    else:
        positions = _random_mask_positions(token_ids, mask_probability, mask_seed, tokenizer)

    prediction_labels = [-100] * len(token_ids)
    rng = random.Random(mask_seed + 991)
    for position in positions:
        prediction_labels[position] = labels[position]
        roll = rng.random()
        if mask_all_terms or roll < 0.8:
            token_ids[position] = tokenizer.mask_id
        elif roll < 0.9:
            token_ids[position] = rng.randrange(len(tokenizer.vocab))
        # The final 10% intentionally retain the original token.
    return token_ids, prediction_labels


def collate_entries(
    entries: list[dict],
    corpus: CorpusStore,
    tokenizer: DomainTokenizer,
    mask_probability: float,
    *,
    mask_all_terms: bool = False,
) -> dict:
    sequences: list[list[int]] = []
    label_sequences: list[list[int]] = []
    sample_ids: list[str] = []
    for entry in entries:
        record = corpus.sample_by_id[entry["sample_id"]]
        token_ids, labels = build_sample_tensors(
            record,
            tokenizer,
            int(entry["mask_seed"]),
            mask_probability,
            mask_all_terms=mask_all_terms,
        )
        sequences.append(token_ids)
        label_sequences.append(labels)
        sample_ids.append(entry["sample_id"])

    max_len = max(len(sequence) for sequence in sequences)
    input_ids = torch.full((len(sequences), max_len), tokenizer.pad_id, dtype=torch.long)
    labels = torch.full((len(sequences), max_len), -100, dtype=torch.long)
    attention_valid = torch.zeros((len(sequences), max_len), dtype=torch.bool)
    for row, (sequence, row_labels) in enumerate(zip(sequences, label_sequences)):
        length = len(sequence)
        input_ids[row, :length] = torch.tensor(sequence, dtype=torch.long)
        labels[row, :length] = torch.tensor(row_labels, dtype=torch.long)
        attention_valid[row, :length] = True
    return {
        "input_ids": input_ids,
        "labels": labels,
        "sample_ids": sample_ids,
        "valid_tokens": int(attention_valid.sum()),
        "active_mask_count": int(labels.ne(-100).sum()),
    }


def build_update_batches(
    update: dict,
    corpus: CorpusStore,
    tokenizer: DomainTokenizer,
    mask_probability: float,
) -> dict:
    return collate_entries(update["samples"], corpus, tokenizer, mask_probability)


def split_entries(entries: list[dict], parts: int) -> list[list[dict]]:
    if parts <= 0:
        raise ValueError("parts must be positive")
    if len(entries) % parts != 0:
        raise ValueError("update batch cannot be evenly split across requested parts")
    size = len(entries) // parts
    return [entries[index * size : (index + 1) * size] for index in range(parts)]


def build_validation_sets(
    data_dir: str | Path,
    tokenizer: DomainTokenizer,
    mask_probability: float,
    seed: int,
) -> tuple[list[dict], list[dict], list[dict]]:
    records = load_validation_records(Path(data_dir))
    general_entries = [
        {
            "sample_id": record["sample_id"],
            "mask_seed": seed + 500009 + index * 37,
        }
        for index, record in enumerate(records)
    ]
    term_entries = [
        {
            "sample_id": record["sample_id"],
            "mask_seed": seed + 700001 + index * 41,
        }
        for index, record in enumerate(records)
    ]
    corpus = CorpusStore.load(Path(data_dir))
    general_batches = batchize_entries(general_entries, corpus, tokenizer, mask_probability, 8)
    term_batches = batchize_entries(
        term_entries,
        corpus,
        tokenizer,
        mask_probability,
        8,
        mask_all_terms=True,
    )
    return general_batches, term_batches, records


def batchize_entries(
    entries: list[dict],
    corpus: CorpusStore,
    tokenizer: DomainTokenizer,
    mask_probability: float,
    batch_size: int,
    *,
    mask_all_terms: bool = False,
) -> list[dict]:
    batches = []
    for start in range(0, len(entries), batch_size):
        batches.append(
            collate_entries(
                entries[start : start + batch_size],
                corpus,
                tokenizer,
                mask_probability,
                mask_all_terms=mask_all_terms,
            )
        )
    return batches
