from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .config import (
    FAULTS_PATH,
    HOLDOUT_RATIO,
    PREFERENCES_PATH,
    RISK_RULES_PATH,
    SEED,
    SUGGESTIONS_PATH,
)
from .conflicts import ResolvedPair, resolve_preferences
from .domain import Fault, Suggestion
from .io_utils import read_jsonl, sha256_file


def load_samples(
    faults_path: Path = FAULTS_PATH,
    suggestions_path: Path = SUGGESTIONS_PATH,
) -> tuple[dict[str, Fault], dict[str, Suggestion]]:
    faults = [Fault.from_dict(item) for item in read_jsonl(faults_path)]
    suggestions = [Suggestion.from_dict(item) for item in read_jsonl(suggestions_path)]
    fault_map = {fault.fault_id: fault for fault in faults}
    suggestion_map = {suggestion.suggestion_id: suggestion for suggestion in suggestions}
    if len(fault_map) != len(faults):
        raise ValueError("fault_id 必须唯一")
    if len(suggestion_map) != len(suggestions):
        raise ValueError("suggestion_id 必须唯一")
    for suggestion in suggestions:
        if suggestion.fault_id not in fault_map:
            raise ValueError(
                f"建议 {suggestion.suggestion_id} 引用了不存在的故障 {suggestion.fault_id}"
            )
    return fault_map, suggestion_map


def load_resolved_pairs(
    preferences_path: Path = PREFERENCES_PATH,
) -> tuple[list[ResolvedPair], dict[str, Any]]:
    return resolve_preferences(read_jsonl(preferences_path))


def split_pairs(
    pairs: list[ResolvedPair],
    seed: int = SEED,
    holdout_ratio: float = HOLDOUT_RATIO,
) -> tuple[list[ResolvedPair], list[ResolvedPair], dict[str, Any]]:
    if not 0.0 < holdout_ratio < 1.0:
        raise ValueError("holdout_ratio 必须位于 (0, 1)")
    if len(pairs) < 2:
        raise ValueError("至少需要两个偏好对才能划分训练集和留出集")
    shuffled = sorted(pairs, key=lambda pair: pair.pair_id)
    rng = random.Random(seed)
    rng.shuffle(shuffled)
    holdout_count = max(1, min(len(shuffled) - 1, round(len(shuffled) * holdout_ratio)))
    holdout = sorted(shuffled[:holdout_count], key=lambda pair: pair.pair_id)
    train = sorted(shuffled[holdout_count:], key=lambda pair: pair.pair_id)
    manifest = {
        "seed": seed,
        "holdout_ratio": holdout_ratio,
        "pair_count": len(pairs),
        "train_pair_count": len(train),
        "holdout_pair_count": len(holdout),
        "train_pair_ids": [pair.pair_id for pair in train],
        "holdout_pair_ids": [pair.pair_id for pair in holdout],
        "train_fault_ids": sorted({pair.fault_id for pair in train}),
        "holdout_fault_ids": sorted({pair.fault_id for pair in holdout}),
        "source_files": {
            FAULTS_PATH.name: sha256_file(FAULTS_PATH),
            SUGGESTIONS_PATH.name: sha256_file(SUGGESTIONS_PATH),
            PREFERENCES_PATH.name: sha256_file(PREFERENCES_PATH),
            RISK_RULES_PATH.name: sha256_file(RISK_RULES_PATH),
        },
    }
    return train, holdout, manifest


def pairs_from_manifest(
    manifest: dict[str, Any],
    pairs: list[ResolvedPair],
    split_name: str,
) -> list[ResolvedPair]:
    pair_by_id = {pair.pair_id: pair for pair in pairs}
    selected_ids = manifest[f"{split_name}_pair_ids"]
    missing = [pair_id for pair_id in selected_ids if pair_id not in pair_by_id]
    if missing:
        raise ValueError(f"划分清单引用了不存在或已变化的偏好对: {missing[:5]}")
    return [pair_by_id[pair_id] for pair_id in selected_ids]
