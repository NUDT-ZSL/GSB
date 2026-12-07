"""Pool-aware and class-stratified validation splits with reproducible manifests."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import (
    CATEGORIES,
    CATEGORY_LABELS,
    PAIR_KEYS,
    read_json,
    sha256_json,
    split_markdown_path,
    split_path,
    write_json,
)
from .generator import dataset_hash, load_records, summarize_records

SPLIT_VERSION = "1.0.0"


def _pool(record: dict[str, Any]) -> str:
    return "disagreement" if record["disagreement_label"] else "consistent"


def _pair_key(left: str, right: str) -> str:
    return f"{left}__{right}"


def _count_by(
    records: list[dict[str, Any]],
    split_name: str,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "pool": {"disagreement": 0, "consistent": 0},
        "pool_class": {
            "disagreement": {category: 0 for category in CATEGORIES},
            "consistent": {category: 0 for category in CATEGORIES},
        },
        "pair_disagreement": {pair: 0 for pair in PAIR_KEYS},
        "region_count": len({record["sky_region"] for record in records}),
    }
    for record in records:
        pool = _pool(record)
        result["pool"][pool] += 1
        result["pool_class"][pool][record["hidden_class"]] += 1
        if pool == "disagreement" and record["confusion_pair"] is not None:
            result["pair_disagreement"][record["confusion_pair"]] += 1
    result["split"] = split_name
    result["total"] = len(records)
    return result


def make_splits(
    seed: int,
    workspace: Path | None = None,
    val_fraction: float = 0.3,
    min_candidate_groups_per_pair: int = 3,
) -> dict[str, Any]:
    records = load_records(seed, workspace)
    if not records:
        raise ValueError(f"No records for seed {seed}")

    rng = random.Random(seed + 7919)
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if record["pair_group_id"] is not None:
            by_group[record["pair_group_id"]].append(record)

    validation_ids: set[str] = set()
    selected_groups: list[str] = []
    candidates_by_pair: dict[str, list[tuple[str, list[dict[str, Any]]]]] = defaultdict(list)
    for group_id, group_records in sorted(by_group.items()):
        pair = group_records[0]["confusion_pair"]
        if all(record["validation_group_candidate"] for record in group_records):
            candidates_by_pair[pair].append((group_id, group_records))

    for pair in PAIR_KEYS:
        candidates = candidates_by_pair.get(pair, [])
        if not candidates:
            raise ValueError(f"No validation candidate groups for pair {pair}")
        count = max(
            min_candidate_groups_per_pair,
            math.ceil(len(candidates) * val_fraction),
        )
        count = min(count, len(candidates))
        chosen = rng.sample(candidates, count)
        for group_id, group_records in chosen:
            selected_groups.append(group_id)
            validation_ids.update(record["photo_id"] for record in group_records)

    for pair in PAIR_KEYS:
        remaining = [
            (group_id, group_records)
            for group_id, group_records in sorted(by_group.items())
            if group_records[0]["confusion_pair"] == pair
            and group_id not in selected_groups
        ]
        if remaining:
            count = max(1, round(len(remaining) * 0.1))
            chosen = rng.sample(remaining, min(count, len(remaining)))
            for group_id, group_records in chosen:
                selected_groups.append(group_id)
                validation_ids.update(record["photo_id"] for record in group_records)

    singles = [record for record in records if record["pair_group_id"] is None]
    stratified: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in singles:
        stratified[(_pool(record), record["hidden_class"])].append(record)

    for stratum_key in sorted(stratified):
        items = sorted(stratified[stratum_key], key=lambda item: item["photo_id"])
        count = max(1, round(len(items) * val_fraction))
        count = min(count, len(items) - 1) if len(items) > 1 else 0
        if count:
            validation_ids.update(
                record["photo_id"] for record in rng.sample(items, count)
            )

    validation = [record for record in records if record["photo_id"] in validation_ids]
    training = [record for record in records if record["photo_id"] not in validation_ids]

    for pair in PAIR_KEYS:
        count = sum(
            1
            for record in validation
            if record["confusion_pair"] == pair
            and record["disagreement_label"]
        )
        if count == 0:
            raise ValueError(f"Validation disagreement missing for pair {pair}")

    for category in CATEGORIES:
        for pool in ("disagreement", "consistent"):
            if sum(
                1
                for record in validation
                if record["hidden_class"] == category and _pool(record) == pool
            ) == 0:
                raise ValueError(
                    f"Validation stratum missing for {pool}/{category}"
                )

    parameters = {
        "seed": seed,
        "val_fraction": val_fraction,
        "min_candidate_groups_per_pair": min_candidate_groups_per_pair,
        "stratify_by": ["pool", "hidden_class"],
        "pair_group_policy": "candidate groups and ten percent of remaining groups",
        "split_version": SPLIT_VERSION,
    }
    dataset_fingerprint = dataset_hash(records)
    manifest_core = {
        "parameters": parameters,
        "dataset_sha256": dataset_fingerprint,
        "dataset_summary": summarize_records(records),
        "selected_validation_groups": sorted(selected_groups),
        "train": {
            "photo_ids": sorted(record["photo_id"] for record in training),
            "counts": _count_by(training, "train"),
        },
        "validation": {
            "photo_ids": sorted(record["photo_id"] for record in validation),
            "counts": _count_by(validation, "validation"),
        },
    }
    split_id = sha256_json(manifest_core)
    manifest = {
        "split_id": split_id,
        **manifest_core,
    }
    write_json(split_path(seed, workspace), manifest)
    _write_markdown(manifest, split_markdown_path(seed, workspace))
    return manifest


def _format_pair_counts(counts: dict[str, int]) -> str:
    lines = []
    for pair in PAIR_KEYS:
        left, right = pair.split("__")
        lines.append(
            f"| {CATEGORY_LABELS[left]} / {CATEGORY_LABELS[right]} "
            f"| {counts.get(pair, 0)} |"
        )
    return "\n".join(lines)


def _write_markdown(manifest: dict[str, Any], path: Path) -> None:
    train_counts = manifest["train"]["counts"]
    val_counts = manifest["validation"]["counts"]
    lines = [
        "# 留出切分清单",
        "",
        f"- split_id: `{manifest['split_id']}`",
        f"- dataset_sha256: `{manifest['dataset_sha256']}`",
        f"- seed: `{manifest['parameters']['seed']}`",
        f"- validation fraction: `{manifest['parameters']['val_fraction']}`",
        f"- train total: `{train_counts['total']}`",
        f"- validation total: `{val_counts['total']}`",
        "",
        "## 池与类别计数",
        "",
        "| split | pool | galaxy | globular_cluster | planetary_nebula | total |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for split_name, counts in (("train", train_counts), ("validation", val_counts)):
        for pool in ("disagreement", "consistent"):
            class_counts = counts["pool_class"][pool]
            lines.append(
                f"| {split_name} | {pool} | {class_counts['galaxy']} "
                f"| {class_counts['globular_cluster']} "
                f"| {class_counts['planetary_nebula']} | {counts['pool'][pool]} |"
            )
    lines.extend(
        [
            "",
            "## 留出分歧样本的易混类别对覆盖",
            "",
            "| pair | validation disagreement count |",
            "|---|---:|",
            _format_pair_counts(val_counts["pair_disagreement"]),
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def load_split(seed: int, workspace: Path | None = None) -> dict[str, Any]:
    return read_json(split_path(seed, workspace))

