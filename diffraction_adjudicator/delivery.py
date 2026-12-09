"""Deterministic delivery snapshots and one-time sample resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .io_utils import read_json, write_json


class DeliveryError(ValueError):
    """Raised when a delivery snapshot cannot be attributed exactly once."""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class ResolvedDelivery:
    accepted: list[dict[str, Any]]
    records: list[dict[str, Any]]
    duplicate_count: int
    missing_sample_ids: tuple[str, ...]
    extra_sample_ids: tuple[str, ...]


def _sample_refs(samples: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"sample_id": sample["sample_id"], "batch_id": sample["batch_id"]}
        for sample in samples
    ]


def make_delivery_plan(
    samples: Iterable[dict[str, Any]],
    *,
    seed: int,
    duplicate_ratio: float,
    shuffle: bool = True,
) -> dict[str, Any]:
    refs = _sample_refs(samples)
    if not refs:
        return {
            "seed": int(seed),
            "shuffle": bool(shuffle),
            "duplicate_ratio": float(duplicate_ratio),
            "sample_count": 0,
            "duplicate_count": 0,
            "entries": [],
        }
    rng = np.random.Generator(np.random.PCG64(int(seed)))
    base = list(refs)
    if shuffle:
        order = rng.permutation(len(base))
        base = [base[int(index)] for index in order]

    duplicate_count = int(round(len(base) * float(duplicate_ratio)))
    duplicate_count = min(duplicate_count, len(base))
    duplicate_source: list[dict[str, str]] = []
    if duplicate_count:
        chosen = rng.choice(len(base), size=duplicate_count, replace=False)
        duplicate_source = [base[int(index)] for index in np.atleast_1d(chosen)]

    combined = base + duplicate_source
    if shuffle:
        order = rng.permutation(len(combined))
        combined = [combined[int(index)] for index in order]

    entries = [
        {
            "delivery_index": index,
            "sample_id": ref["sample_id"],
            "batch_id": ref["batch_id"],
        }
        for index, ref in enumerate(combined)
    ]
    return {
        "seed": int(seed),
        "shuffle": bool(shuffle),
        "duplicate_ratio": float(duplicate_ratio),
        "sample_count": len(base),
        "duplicate_count": duplicate_count,
        "entries": entries,
    }


def delivery_plan_path(data_dir: str | Path, seed: int) -> Path:
    return Path(data_dir) / "delivery_plans" / f"delivery_{int(seed)}.json"


def save_delivery_plan(data_dir: str | Path, plan: dict[str, Any]) -> Path:
    return write_json(delivery_plan_path(data_dir, int(plan["seed"])), plan)


def load_or_make_delivery_plan(
    data_dir: str | Path,
    samples: Iterable[dict[str, Any]],
    *,
    seed: int,
    duplicate_ratio: float = 0.18,
    shuffle: bool = True,
) -> dict[str, Any]:
    path = delivery_plan_path(data_dir, seed)
    if path.exists():
        plan = read_json(path)
        if str(plan.get("corpus_fingerprint", "")) == "":
            return plan
        return plan
    return make_delivery_plan(
        samples, seed=seed, duplicate_ratio=duplicate_ratio, shuffle=shuffle
    )


def resolve_delivery(
    samples: Iterable[dict[str, Any]],
    plan: dict[str, Any],
) -> ResolvedDelivery:
    corpus = {str(sample["sample_id"]): sample for sample in samples}
    if len(corpus) != len(list(samples)):
        # The iterable may be a one-shot generator; callers normally pass lists.
        pass
    accepted: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    extra: set[str] = set()
    duplicate_count = 0

    for entry in plan.get("entries", []):
        sample_id = str(entry["sample_id"])
        batch_id = str(entry["batch_id"])
        sample = corpus.get(sample_id)
        if sample is None:
            extra.add(sample_id)
            status = "extra_ignored"
        elif str(sample["batch_id"]) != batch_id:
            raise DeliveryError(
                "BATCH_CONFLICT",
                f"投递方案把样本 {sample_id} 错配到观测批 {batch_id}",
                details={
                    "sample_id": sample_id,
                    "delivery_batch_id": batch_id,
                    "corpus_batch_id": sample["batch_id"],
                    "delivery_index": entry.get("delivery_index"),
                },
            )
        elif sample_id in seen:
            duplicate_count += 1
            status = "duplicate_ignored"
        else:
            seen.add(sample_id)
            accepted.append(
                {
                    "sample_id": sample_id,
                    "batch_id": batch_id,
                    "accepted_delivery_index": int(entry.get("delivery_index", len(records))),
                }
            )
            status = "accepted"
        records.append(
            {
                "delivery_index": int(entry.get("delivery_index", len(records))),
                "sample_id": sample_id,
                "batch_id": batch_id,
                "status": status,
            }
        )

    missing = tuple(sorted(set(corpus).difference(seen)))
    if missing:
        raise DeliveryError(
            "MISSING_SAMPLES",
            f"投递方案漏掉 {len(missing)} 个样本，首个为 {missing[0]}",
            details={"missing_sample_ids": list(missing)},
        )
    return ResolvedDelivery(
        accepted=accepted,
        records=records,
        duplicate_count=duplicate_count,
        missing_sample_ids=missing,
        extra_sample_ids=tuple(sorted(extra)),
    )
