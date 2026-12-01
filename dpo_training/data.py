"""Preference-pair loading, vocabulary validation and deterministic splitting."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .model import BigramLanguageModel


@dataclass(frozen=True)
class PreferenceSample:
    sample_id: str
    context_id: str
    chosen_text: str
    rejected_text: str
    chosen_tokens: tuple[int, ...]
    rejected_tokens: tuple[int, ...]


def _extract_pair_text(item: dict[str, Any], side: str, errors: list[str], index: int) -> str:
    direct_key = f"{side}_text"
    if direct_key in item:
        value = item[direct_key]
    elif side in item and isinstance(item[side], str):
        value = item[side]
    elif side in item and isinstance(item[side], dict):
        value = item[side].get("text")
    else:
        value = None
    if not isinstance(value, str) or not value.strip():
        errors.append(f"sample {index}: missing non-empty {direct_key} (or {side}.text)")
        return ""
    return value


def _extract_tokens(item: dict[str, Any], side: str, errors: list[str], index: int) -> Any:
    candidates = (
        f"{side}_tokens",
        f"{side}_token_ids",
        f"{side}_tokens_list",
    )
    for key in candidates:
        if key in item:
            return item[key]
    if side in item and isinstance(item[side], dict):
        for key in ("tokens", "token_ids", "input_ids"):
            if key in item[side]:
                return item[side][key]
    errors.append(
        f"sample {index}: missing {side}_tokens (or {side}.tokens)"
    )
    return None


def _extract_context(item: dict[str, Any], index: int) -> str:
    for key in ("context_id", "situation_id", "scenario_id", "context", "prompt"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return f"context-{index:03d}"


def _extract_sample_id(item: dict[str, Any], index: int) -> str:
    for key in ("sample_id", "pair_id", "id"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return f"pair-{index:03d}"


def _load_json_root(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read preference file {path}: {exc}") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"preference JSON is malformed at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from None


def load_preferences(
    path: str | Path, model: BigramLanguageModel
) -> list[PreferenceSample]:
    """Load preferences and convert text/integer tokens to model token ids."""

    path = Path(path)
    root = _load_json_root(path)
    if isinstance(root, list):
        raw_pairs: Sequence[Any] = root
    elif isinstance(root, dict):
        raw_pairs = None
        for key in ("pairs", "samples", "preferences", "data"):
            value = root.get(key)
            if isinstance(value, list):
                raw_pairs = value
                break
        if raw_pairs is None:
            raise ValueError(
                "preference JSON object must contain a list under one of "
                "'pairs', 'samples', 'preferences' or 'data'"
            )
    else:
        raise ValueError("preference JSON root must be a list or an object")

    errors: list[str] = []
    samples: list[PreferenceSample] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_pairs):
        if not isinstance(item, dict):
            errors.append(f"sample {index}: entry must be a JSON object")
            continue
        sample_id = _extract_sample_id(item, index)
        if sample_id in seen_ids:
            errors.append(f"sample {index}: duplicate sample id {sample_id!r}")
        seen_ids.add(sample_id)
        context_id = _extract_context(item, index)
        chosen_text = _extract_pair_text(item, "chosen", errors, index)
        rejected_text = _extract_pair_text(item, "rejected", errors, index)
        chosen_raw = _extract_tokens(item, "chosen", errors, index)
        rejected_raw = _extract_tokens(item, "rejected", errors, index)
        if not isinstance(chosen_raw, list):
            errors.append(f"sample {index}: chosen_tokens must be a list")
            continue
        if not isinstance(rejected_raw, list):
            errors.append(f"sample {index}: rejected_tokens must be a list")
            continue
        try:
            chosen_tokens = model.token_ids(chosen_raw)
            rejected_tokens = model.token_ids(rejected_raw)
        except ValueError as exc:
            errors.append(f"sample {index}: {exc}")
            continue
        samples.append(
            PreferenceSample(
                sample_id=sample_id,
                context_id=context_id,
                chosen_text=chosen_text,
                rejected_text=rejected_text,
                chosen_tokens=chosen_tokens,
                rejected_tokens=rejected_tokens,
            )
        )

    if errors:
        raise ValueError("; ".join(errors[:8]))
    if len(samples) < 2:
        raise ValueError("at least two valid preference pairs are required")
    return samples


def split_preferences(
    samples: Iterable[PreferenceSample], seed: int, holdout_ratio: float
) -> tuple[list[PreferenceSample], list[PreferenceSample]]:
    """Split by a deterministic permutation; both partitions keep source order."""

    sample_list = list(samples)
    if len(sample_list) < 2:
        raise ValueError("at least two preference pairs are required to create a holdout split")
    if not (0.0 < holdout_ratio < 1.0):
        raise ValueError("holdout ratio must be between 0 and 1")

    rng = np.random.default_rng(seed)
    permutation = rng.permutation(len(sample_list))
    holdout_count = max(1, int(round(len(sample_list) * holdout_ratio)))
    holdout_count = min(holdout_count, len(sample_list) - 1)
    holdout_indexes = set(int(index) for index in permutation[:holdout_count])
    train = [sample for index, sample in enumerate(sample_list) if index not in holdout_indexes]
    holdout = [sample for index, sample in enumerate(sample_list) if index in holdout_indexes]
    return train, holdout
