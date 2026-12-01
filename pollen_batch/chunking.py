"""Peak-memory estimation and per-sample chunk selection."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .models import RunConfig, SampleRecord
from .segments import segment_count

FP64_BYTES = 8
BOOL_BYTES = 1


@dataclass(frozen=True)
class MemoryEstimate:
    fixed_overhead_bytes: int
    counts_bytes: int
    mask_bytes: int
    prefix_output_bytes: int
    segment_output_bytes: int
    chunk_workspace_bytes: int
    peak_bytes: int
    budget_bytes: int | None = None

    @property
    def within_budget(self) -> bool | None:
        if self.budget_bytes is None:
            return None
        return self.peak_bytes <= self.budget_bytes

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "fixed_overhead_bytes": self.fixed_overhead_bytes,
            "counts_bytes": self.counts_bytes,
            "mask_bytes": self.mask_bytes,
            "prefix_output_bytes": self.prefix_output_bytes,
            "segment_output_bytes": self.segment_output_bytes,
            "chunk_workspace_bytes": self.chunk_workspace_bytes,
            "peak_bytes": self.peak_bytes,
        }
        if self.budget_bytes is not None:
            result["budget_bytes"] = self.budget_bytes
            result["within_budget"] = self.within_budget
        return result


@dataclass(frozen=True)
class ChunkSelection:
    sample_id: str
    length: int
    budget_bytes: int
    status: str
    chunk_size: int | None
    candidate_chunk_size: int | None
    clamped_to_length: bool
    reason_code: str
    explanation: str
    memory_estimate: MemoryEstimate
    minimum_required_bytes: int | None
    considered_candidates: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "length": self.length,
            "budget_bytes": self.budget_bytes,
            "status": self.status,
            "chunk_size": self.chunk_size,
            "candidate_chunk_size": self.candidate_chunk_size,
            "clamped_to_length": self.clamped_to_length,
            "reason_code": self.reason_code,
            "explanation": self.explanation,
            "memory_estimate": self.memory_estimate.to_dict(),
            "minimum_required_bytes": self.minimum_required_bytes,
            "considered_candidates": list(self.considered_candidates),
        }


def estimate_peak_memory(
    length: int,
    chunk_size: int,
    segment_width: int,
    fixed_overhead_bytes: int,
    *,
    budget_bytes: int | None = None,
) -> MemoryEstimate:
    """Conservative per-sample peak-memory model.

    The model includes the FP64 counts, Boolean mask, full FP64 prefix output,
    fixed-width segment output, one FP64 chunk work buffer, and a fixed Python
    and metadata overhead. It intentionally does not assume that the global
    input arrays can be freed before processing.
    """

    if length < 0:
        raise ValueError("length must be non-negative")
    if chunk_size < 0:
        raise ValueError("chunk_size must be non-negative")
    if segment_width <= 0:
        raise ValueError("segment_width must be positive")
    if fixed_overhead_bytes < 0:
        raise ValueError("fixed_overhead_bytes must be non-negative")

    counts_bytes = length * FP64_BYTES
    mask_bytes = length * BOOL_BYTES
    prefix_output_bytes = length * FP64_BYTES
    segment_output_bytes = segment_count(length, segment_width) * FP64_BYTES
    chunk_workspace_bytes = chunk_size * FP64_BYTES
    peak = (
        fixed_overhead_bytes
        + counts_bytes
        + mask_bytes
        + prefix_output_bytes
        + segment_output_bytes
        + chunk_workspace_bytes
    )
    return MemoryEstimate(
        fixed_overhead_bytes=fixed_overhead_bytes,
        counts_bytes=counts_bytes,
        mask_bytes=mask_bytes,
        prefix_output_bytes=prefix_output_bytes,
        segment_output_bytes=segment_output_bytes,
        chunk_workspace_bytes=chunk_workspace_bytes,
        peak_bytes=peak,
        budget_bytes=budget_bytes,
    )


def effective_chunk_size(candidate_chunk_size: int, length: int) -> int:
    if length == 0:
        return 0
    if candidate_chunk_size <= 0:
        raise ValueError("candidate_chunk_size must be positive")
    return min(candidate_chunk_size, length)


def select_chunk_size(
    sample: SampleRecord,
    config: RunConfig,
    budget_bytes: int,
) -> ChunkSelection:
    """Choose the largest legal chunk that fits the per-sample memory budget.

    For positive-length samples, candidates larger than the sample are not
    considered. If the sample is shorter than every candidate, the smallest
    candidate is clamped to the sample length; this prevents a short sample
    from being assigned an oversized block while still allowing an unsplittable
    short sample to run.
    """

    n = sample.length
    candidates = tuple(sorted(set(config.chunk_sizes)))

    if n == 0:
        estimate = estimate_peak_memory(
            n,
            0,
            config.segment_width,
            config.fixed_overhead_bytes,
            budget_bytes=budget_bytes,
        )
        feasible = estimate.peak_bytes <= budget_bytes
        return ChunkSelection(
            sample_id=sample.sample_id,
            length=n,
            budget_bytes=budget_bytes,
            status="processed" if feasible else "infeasible",
            chunk_size=0 if feasible else None,
            candidate_chunk_size=None,
            clamped_to_length=False,
            reason_code=(
                "ZERO_LENGTH_NO_CHUNK"
                if feasible
                else "MEMORY_BUDGET_INFEASIBLE"
            ),
            explanation=(
                "Zero-length sample needs no processing blocks."
                if feasible
                else "Even the fixed per-sample overhead exceeds the budget."
            ),
            memory_estimate=estimate,
            minimum_required_bytes=estimate.peak_bytes,
            considered_candidates=(),
        )

    eligible = [candidate for candidate in candidates if candidate <= n]
    clamped = not eligible
    if eligible:
        ordered = list(reversed(eligible))
        minimum_chunk = eligible[0]
    else:
        ordered = [candidates[0]]
        minimum_chunk = n

    minimum_estimate = estimate_peak_memory(
        n,
        minimum_chunk,
        config.segment_width,
        config.fixed_overhead_bytes,
        budget_bytes=budget_bytes,
    )

    chosen: int | None = None
    chosen_estimate: MemoryEstimate | None = None
    for candidate in ordered:
        chunk_size = n if clamped else candidate
        estimate = estimate_peak_memory(
            n,
            chunk_size,
            config.segment_width,
            config.fixed_overhead_bytes,
            budget_bytes=budget_bytes,
        )
        if estimate.peak_bytes <= budget_bytes:
            chosen = chunk_size
            chosen_estimate = estimate
            break

    if chosen is None or chosen_estimate is None:
        return ChunkSelection(
            sample_id=sample.sample_id,
            length=n,
            budget_bytes=budget_bytes,
            status="infeasible",
            chunk_size=None,
            candidate_chunk_size=candidates[0],
            clamped_to_length=clamped,
            reason_code="MEMORY_BUDGET_INFEASIBLE",
            explanation=(
                "Even the smallest legal chunk exceeds the memory budget; "
                "the sample is not run with a silently degraded plan."
            ),
            memory_estimate=minimum_estimate,
            minimum_required_bytes=minimum_estimate.peak_bytes,
            considered_candidates=tuple(ordered),
        )

    if clamped:
        reason_code = "SMALLEST_CANDIDATE_CLAMPED_TO_LENGTH"
        explanation = (
            "The sample is shorter than every configured candidate; the "
            "smallest candidate was clamped to the actual sample length."
        )
        chosen_candidate = candidates[0]
    elif chosen == eligible[-1]:
        reason_code = "LARGEST_ELIGIBLE_CANDIDATE_WITHIN_BUDGET"
        explanation = (
            "The largest candidate not longer than the sample also fits the "
            "memory budget."
        )
        chosen_candidate = chosen
    else:
        reason_code = "LARGEST_FEASIBLE_CANDIDATE_WITHIN_BUDGET"
        explanation = (
            "Larger candidates exceeded the memory budget, so the largest "
            "feasible candidate was selected."
        )
        chosen_candidate = chosen

    return ChunkSelection(
        sample_id=sample.sample_id,
        length=n,
        budget_bytes=budget_bytes,
        status="processed",
        chunk_size=chosen,
        candidate_chunk_size=chosen_candidate,
        clamped_to_length=clamped,
        reason_code=reason_code,
        explanation=explanation,
        memory_estimate=chosen_estimate,
        minimum_required_bytes=minimum_estimate.peak_bytes,
        considered_candidates=tuple(ordered),
    )


def block_count_for(length: int, chunk_size: int) -> int:
    if length == 0:
        return 0
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive for a non-empty sample")
    return math.ceil(length / chunk_size)
