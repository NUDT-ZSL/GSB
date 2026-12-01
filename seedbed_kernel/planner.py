"""Sampling, candidate estimation and partition compression planning."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import ceil, fsum
import time
from typing import Any, Iterable

from .compression import compress_bytes, decompress_bytes, resolve_codec
from .models import KernelConfig, MonitoringRecord, PartitionKey
from .serialization import serialize_records, split_ndjson_blocks


_DECISION_SCORE_BUCKET_MS = 0.5


@dataclass(frozen=True, slots=True)
class CandidateEstimate:
    algorithm: str
    block_size: int
    sample_rows: int
    sample_raw_bytes: int
    sample_compressed_bytes: int
    sample_block_count: int
    sample_encode_ms: float
    sample_decode_ms: float
    estimated_compressed_bytes: int
    estimated_encode_ms: float
    estimated_decode_ms: float
    estimated_cpu_ms: float
    compression_ratio: float
    transfer_ms: float
    score_ms: float
    decision_score_ms: float
    budgeted_cpu_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "block_size": self.block_size,
            "sample_rows": self.sample_rows,
            "sample_raw_bytes": self.sample_raw_bytes,
            "sample_compressed_bytes": self.sample_compressed_bytes,
            "sample_block_count": self.sample_block_count,
            "sample_encode_ms": self.sample_encode_ms,
            "sample_decode_ms": self.sample_decode_ms,
            "estimated_compressed_bytes": self.estimated_compressed_bytes,
            "estimated_encode_ms": self.estimated_encode_ms,
            "estimated_decode_ms": self.estimated_decode_ms,
            "estimated_cpu_ms": self.estimated_cpu_ms,
            "compression_ratio": self.compression_ratio,
            "transfer_ms": self.transfer_ms,
            "score_ms": self.score_ms,
            "decision_score_ms": self.decision_score_ms,
            "budgeted_cpu_ms": self.budgeted_cpu_ms,
        }


@dataclass(frozen=True, slots=True)
class PartitionDecision:
    partition_id: str
    algorithm: str
    block_size: int
    estimate: CandidateEstimate
    candidates: tuple[CandidateEstimate, ...]
    budget_mode: str
    cpu_budget_share_ms: float
    global_budget_before_ms: float
    global_budget_after_ms: float
    ratio_target_met: bool
    budget_plan_status: str
    selection_reason: str
    feature_basis: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "partition_id": self.partition_id,
            "algorithm": self.algorithm,
            "block_size": self.block_size,
            "selected_estimate": self.estimate.to_dict(),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "budget_mode": self.budget_mode,
            "cpu_budget_share_ms": self.cpu_budget_share_ms,
            "global_budget_before_ms": self.global_budget_before_ms,
            "global_budget_after_ms": self.global_budget_after_ms,
            "ratio_target_met": self.ratio_target_met,
            "budget_plan_status": self.budget_plan_status,
            "selection_reason": self.selection_reason,
            "feature_basis": self.feature_basis,
        }


def sample_records(
    records: list[MonitoringRecord], max_rows: int
) -> list[MonitoringRecord]:
    if len(records) <= max_rows:
        return list(records)
    if max_rows == 1:
        return [records[0]]
    indices = {
        round(index * (len(records) - 1) / (max_rows - 1))
        for index in range(max_rows)
    }
    return [records[index] for index in sorted(indices)]


def estimate_partition_candidates(
    records: list[MonitoringRecord],
    full_serialized_bytes: int,
    config: KernelConfig,
) -> list[CandidateEstimate]:
    if not records:
        return []
    sampled = sample_records(records, config.sample_max_rows)
    sample_raw = serialize_records(sampled)
    sample_raw_size = len(sample_raw)
    if sample_raw_size == 0:
        return []
    scale = max(1.0, full_serialized_bytes / sample_raw_size)

    estimates: list[CandidateEstimate] = []
    for algorithm in config.algorithms:
        resolve_codec(algorithm)
        for block_size in config.block_sizes:
            (
                compressed_size,
                encode_ns,
                decode_ns,
                block_count,
            ) = _measure_sample(algorithm, block_size, sample_raw)
            encode_ms = encode_ns / 1_000_000.0
            decode_ms = decode_ns / 1_000_000.0
            estimated_compressed = max(
                1, int(round(compressed_size * scale))
            )
            estimated_encode_ms = encode_ms * scale
            estimated_decode_ms = decode_ms * scale
            estimated_cpu_ms = estimated_encode_ms + estimated_decode_ms
            ratio = full_serialized_bytes / estimated_compressed
            transfer_ms = (
                estimated_compressed * 8.0 / config.bandwidth_bits_per_second
            ) * 1000.0
            score_ms = estimated_cpu_ms + transfer_ms
            estimates.append(
                CandidateEstimate(
                    algorithm=algorithm,
                    block_size=block_size,
                    sample_rows=len(sampled),
                    sample_raw_bytes=sample_raw_size,
                    sample_compressed_bytes=compressed_size,
                    sample_block_count=block_count,
                    sample_encode_ms=encode_ms,
                    sample_decode_ms=decode_ms,
                    estimated_compressed_bytes=estimated_compressed,
                    estimated_encode_ms=estimated_encode_ms,
                    estimated_decode_ms=estimated_decode_ms,
                    estimated_cpu_ms=estimated_cpu_ms,
                    compression_ratio=ratio,
                    transfer_ms=transfer_ms,
                    score_ms=score_ms,
                    decision_score_ms=round(
                        score_ms / _DECISION_SCORE_BUCKET_MS
                    )
                    * _DECISION_SCORE_BUCKET_MS,
                    budgeted_cpu_ms=ceil(estimated_cpu_ms * 10.0) / 10.0,
                )
            )
    return estimates


@lru_cache(maxsize=4096)
def _measure_sample(
    algorithm: str, block_size: int, sample_raw: bytes
) -> tuple[int, int, int, int]:
    """Measure once per exact sample.

    Caching keeps decisions repeatable when the same partition is re-evaluated
    for an incremental batch or a repeated run in the same process.
    """

    blocks = split_ndjson_blocks(sample_raw, block_size)
    compressed_size = 0
    encode_ns = 0
    decode_ns = 0
    for block in blocks:
        started = time.perf_counter_ns()
        compressed = compress_bytes(block, algorithm)
        encode_ns += time.perf_counter_ns() - started
        started = time.perf_counter_ns()
        restored = decompress_bytes(compressed, algorithm)
        decode_ns += time.perf_counter_ns() - started
        if restored != block:
            raise RuntimeError(
                f"codec {algorithm} failed lossless sample verification"
            )
        compressed_size += len(compressed)
    return compressed_size, encode_ns, decode_ns, len(blocks)


def _candidate_order(candidate: CandidateEstimate) -> tuple[float, float, str, int]:
    return (
        candidate.decision_score_ms,
        -candidate.compression_ratio,
        candidate.algorithm,
        candidate.block_size,
    )


def _best_candidate(
    candidates: Iterable[CandidateEstimate],
    *,
    min_ratio: float,
    cpu_cap_ms: float | None,
) -> tuple[CandidateEstimate | None, str]:
    all_candidates = list(candidates)
    if not all_candidates:
        return None, "no_candidates"
    within_cap = [
        candidate
        for candidate in all_candidates
        if cpu_cap_ms is None
        or candidate.budgeted_cpu_ms <= cpu_cap_ms + 1e-12
    ]
    if not within_cap:
        return None, "cpu_cap_infeasible"
    preferred = [
        candidate
        for candidate in within_cap
        if candidate.compression_ratio + 1e-12 >= min_ratio
    ]
    pool = preferred or within_cap
    reason = "ratio_target_met" if preferred else "ratio_target_unreachable"
    return min(pool, key=_candidate_order), reason


def plan_partitions(
    partitions: dict[PartitionKey, list[MonitoringRecord]],
    stats_by_key: dict[PartitionKey, dict[str, Any]],
    config: KernelConfig,
) -> dict[PartitionKey, PartitionDecision]:
    """Plan each partition, allocating the CPU budget proportionally by bytes."""

    estimates_by_key: dict[PartitionKey, list[CandidateEstimate]] = {}
    for key in sorted(partitions, key=lambda item: (item.pool_id, item.window_start)):
        records = partitions[key]
        full_bytes = int(stats_by_key[key]["serialized_bytes"])
        estimates_by_key[key] = estimate_partition_candidates(
            records, full_bytes, config
        )
    if not estimates_by_key:
        return {}

    ideal: dict[PartitionKey, CandidateEstimate] = {}
    ideal_reasons: dict[PartitionKey, str] = {}
    for key, candidates in estimates_by_key.items():
        best, reason = _best_candidate(
            candidates,
            min_ratio=config.min_compression_ratio,
            cpu_cap_ms=None,
        )
        if best is not None:
            ideal[key] = best
            ideal_reasons[key] = reason

    ideal_cpu = fsum(
        candidate.budgeted_cpu_ms for candidate in ideal.values()
    )
    constrained = ideal_cpu > config.cpu_budget_ms + 1e-9
    total_bytes = sum(
        max(0, int(stats_by_key[key]["serialized_bytes"]))
        for key in estimates_by_key
    )
    budget_mode = "proportional_share" if constrained else "global_budget"

    selected: dict[PartitionKey, tuple[CandidateEstimate, str, float, str]] = {}
    for key in sorted(estimates_by_key, key=lambda item: (item.pool_id, item.window_start)):
        candidates = estimates_by_key[key]
        share = (
            config.cpu_budget_ms
            * max(0, int(stats_by_key[key]["serialized_bytes"]))
            / max(1, total_bytes)
            if constrained
            else config.cpu_budget_ms
        )
        if constrained:
            candidate, reason = _best_candidate(
                candidates,
                min_ratio=config.min_compression_ratio,
                cpu_cap_ms=share,
            )
            if candidate is None:
                candidate = min(candidates, key=_candidate_order)
                reason = "forced_cpu_cap_fallback"
                plan_status = "cpu_budget_over_share"
            else:
                plan_status = "within_cpu_share"
        else:
            candidate = ideal[key]
            reason = ideal_reasons[key]
            plan_status = "within_global_budget"
        selected[key] = (candidate, reason, share, plan_status)

    decisions: dict[PartitionKey, PartitionDecision] = {}
    remaining = config.cpu_budget_ms
    for key in sorted(selected, key=lambda item: (item.pool_id, item.window_start)):
        candidate, reason, share, plan_status = selected[key]
        before = remaining
        remaining -= candidate.budgeted_cpu_ms
        sorted_candidates = sorted(
            estimates_by_key[key],
            key=_candidate_order,
        )[:5]
        ratio_ok = (
            candidate.compression_ratio + 1e-12 >= config.min_compression_ratio
        )
        if candidate.algorithm == "store":
            selection_text = (
                f"selected {candidate.algorithm}/{candidate.block_size}B because "
                "its estimated transfer plus codec CPU cost is lowest among feasible "
                "candidates"
            )
        else:
            selection_text = (
                f"selected {candidate.algorithm}/{candidate.block_size}B to balance "
                "estimated transfer time and codec CPU time"
            )
        if plan_status.startswith("cpu_budget"):
            selection_text += "; proportional CPU share was infeasible"
        decisions[key] = PartitionDecision(
            partition_id=key.partition_id,
            algorithm=candidate.algorithm,
            block_size=candidate.block_size,
            estimate=candidate,
            candidates=tuple(sorted_candidates),
            budget_mode=budget_mode,
            cpu_budget_share_ms=share,
            global_budget_before_ms=before,
            global_budget_after_ms=remaining,
            ratio_target_met=ratio_ok,
            budget_plan_status=plan_status,
            selection_reason=selection_text,
            feature_basis={
                "record_count": int(stats_by_key[key]["record_count"]),
                "serialized_bytes": int(
                    stats_by_key[key]["serialized_bytes"]
                ),
                "duplicate_key_ratio": stats_by_key[key][
                    "duplicate_key_ratio"
                ],
                "repeated_payload_ratio": stats_by_key[key][
                    "repeated_payload_ratio"
                ],
                "resend_count": stats_by_key[key]["resend_count"],
                "missing_counts": stats_by_key[key]["missing_counts"],
            },
        )
    return decisions
