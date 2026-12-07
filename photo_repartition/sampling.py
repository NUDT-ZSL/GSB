"""固定种子采样与倾斜预估（业务要求 3）。"""

from __future__ import annotations

import random

from .models import DirectoryEstimate, DirectoryStat, ReplicaRecord


def sample_records(
    records: tuple[ReplicaRecord, ...], sample_rate: float, seed: int
) -> tuple[ReplicaRecord, ...]:
    """按固定种子对完整副本集合做不放回简单随机抽样。"""

    if not 0.0 < sample_rate <= 1.0:
        raise ValueError("sample_rate 必须位于 (0, 1] 区间")
    target = max(1, round(len(records) * sample_rate)) if records else 0
    rng = random.Random(seed)
    indices = sorted(rng.sample(range(len(records)), target))
    return tuple(records[index] for index in indices)


def estimate_directory_bytes(
    records: tuple[ReplicaRecord, ...],
    directory_stats: dict[str, DirectoryStat],
    sample_rate: float,
    min_sample: int,
    seed: int,
) -> dict[str, object]:
    """采样估算各目录字节总量，并与全量真值对比。"""

    sample = sample_records(records, sample_rate=sample_rate, seed=seed)
    sample_counts: dict[str, int] = {}
    sampled_bytes: dict[str, int] = {}
    for record in sample:
        label = record.directory_label
        sample_counts[label] = sample_counts.get(label, 0) + 1
        sampled_bytes[label] = sampled_bytes.get(label, 0) + record.size_bytes

    estimates: dict[str, DirectoryEstimate] = {}
    low_confidence_labels: list[str] = []
    for label, stat in sorted(directory_stats.items()):
        sample_count = sample_counts.get(label, 0)
        observed_bytes = sampled_bytes.get(label, 0)
        estimated_bytes = round(observed_bytes / sample_rate) if sample_rate > 0 else 0
        true_bytes = stat.total_bytes
        relative_error = (
            abs(estimated_bytes - true_bytes) / true_bytes if true_bytes > 0 else 0.0
        )
        low_confidence = sample_count < min_sample
        if low_confidence:
            low_confidence_labels.append(label)
        effective_bytes = true_bytes if low_confidence else estimated_bytes
        estimates[label] = DirectoryEstimate(
            directory_label=label,
            sample_count=sample_count,
            sampled_bytes=observed_bytes,
            estimated_bytes=estimated_bytes,
            true_bytes=true_bytes,
            relative_error=relative_error,
            low_confidence=low_confidence,
            effective_bytes=effective_bytes,
        )

    global_error_bound = max(
        (item.relative_error for item in estimates.values()), default=0.0
    )
    return {
        "sample_rate": sample_rate,
        "seed": seed,
        "min_sample": min_sample,
        "sample_size": len(sample),
        "population_size": len(records),
        "estimates": estimates,
        "low_confidence_directories": tuple(low_confidence_labels),
        "global_error_bound": global_error_bound,
        "global_rmse": (
            sum(item.relative_error**2 for item in estimates.values()) / len(estimates)
        )
        ** 0.5
        if estimates
        else 0.0,
    }
